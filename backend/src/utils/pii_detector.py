"""
PII (Personally Identifiable Information) detection.

Hybrid approach:
  1. Regex patterns for structured PII (high confidence, fast)
  2. LLM (Ollama 12b) for contextual PII (names, addresses, organizations)

Both run in parallel, then results are merged and deduplicated.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI

import config

logger = logging.getLogger("fluently")


@dataclass
class PIIEntity:
    type: str
    value: str
    start: int
    end: int
    confidence: float
    source: str  # "regex" or "llm"


@dataclass
class PIIScan:
    entities: list[PIIEntity]
    # True if the LLM pass missed part of the text or named something that
    # couldn't be used, so names, addresses and the like may be missing
    degraded: bool = False


# ── Regex patterns ──────────────────────────────────────────────────

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "EMAIL",
        re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    ),
    (
        "PHONE",
        re.compile(r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}"),
    ),
    (
        "SSN",
        re.compile(r"\d{3}-\d{2}-\d{4}"),
    ),
    (
        "CREDIT_CARD",
        re.compile(r"(?:\d{4}[-\s]?){3}\d{4}"),
    ),
    (
        "IP_ADDRESS",
        re.compile(r"(?:\d{1,3}\.){3}\d{1,3}"),
    ),
]


def _detect_regex(text: str) -> list[PIIEntity]:
    """Run regex patterns against text, returning all matches."""
    entities: list[PIIEntity] = []
    for pii_type, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            entities.append(
                PIIEntity(
                    type=pii_type,
                    value=match.group(),
                    start=match.start(),
                    end=match.end(),
                    confidence=0.95,
                    source="regex",
                )
            )
    return entities


# ── LLM-based detection ────────────────────────────────────────────

_LLM_PROMPT = """\
Analyze the following text and identify all personally identifiable information (PII).
Return ONLY a JSON array of objects. Each object must have:
- "type": one of PERSON_NAME, ADDRESS, ORGANIZATION, DATE_OF_BIRTH, PASSPORT, DRIVER_LICENSE, BANK_ACCOUNT
- "value": the exact text that constitutes PII
- "confidence": a float between 0 and 1

If no PII is found, return an empty array: []

Text to analyze:
"""


def _find_all(text: str, value: str) -> list[int]:
    """Start offsets of every mention of value in text.

    Prefers whole-word matches, so "Ann" doesn't hit "Annual", but falls back
    to any match rather than drop a value the text runs into another word.
    """
    escaped = re.escape(value)
    whole_word = rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])"
    matches = [m.start() for m in re.finditer(whole_word, text)]
    return matches or [m.start() for m in re.finditer(escaped, text)]


# The model reads this much at a time, so longer texts are scanned in pieces
_CHUNK_SIZE = 8000
# Longer than any name or address, so one cut by an edge is whole in the next piece
_CHUNK_OVERLAP = 400

_DEFAULT_CONFIDENCE = 0.7


def _word_start(text: str, pos: int) -> int:
    """Step back from pos to the start of its word, if there is one nearby."""
    for i in range(pos, pos - 50, -1):
        if text[i - 1].isspace():
            return i
    return pos


def _split_chunks(text: str) -> list[str]:
    """Split text into overlapping pieces the model can read whole.

    Pieces begin and end between words. Half a name would otherwise be looked
    up, and redacted, everywhere in the text.
    """
    chunks: list[str] = []
    start = 0
    while start + _CHUNK_SIZE < len(text):
        end = _word_start(text, start + _CHUNK_SIZE)
        chunks.append(text[start:end])
        start = _word_start(text, end - _CHUNK_OVERLAP)
    chunks.append(text[start:])
    return chunks


def _parse_reply(raw: str) -> list[Any]:
    """Read the JSON array out of a model reply. Raises ValueError if there is none."""
    raw = raw.strip()
    # Handle markdown code blocks
    if "```" in raw:
        raw = raw.split("```")[1].removeprefix("json").strip()

    items = json.loads(raw)
    if not isinstance(items, list):
        raise ValueError("reply is not a JSON array")
    return items


def _parse_confidence(raw: Any) -> float:
    with suppress(TypeError, ValueError, OverflowError):
        confidence = float(raw)
        if math.isfinite(confidence):
            return min(max(confidence, 0.0), 1.0)
    return _DEFAULT_CONFIDENCE


def _locate_item(item: Any, text: str) -> list[PIIEntity] | None:
    """Every mention in text of one finding, or None if the finding is unusable."""
    if not isinstance(item, dict) or not isinstance(item.get("value"), str):
        return None
    value = item["value"].strip()
    if not value:
        return []

    pii_type = item.get("type")
    # The model lists a value once; every mention has to be redacted
    return [
        PIIEntity(
            type=pii_type if isinstance(pii_type, str) else "UNKNOWN",
            value=value,
            start=start,
            end=start + len(value),
            confidence=_parse_confidence(item.get("confidence")),
            source="llm",
        )
        for start in _find_all(text, value)
    ] or None  # The model reworded it, so there is nothing to redact


async def _ask_llm(chunk: str, client: AsyncOpenAI) -> list[Any]:
    response = await client.responses.create(
        model=config.LLM_MODEL,
        input=_LLM_PROMPT + chunk,
        temperature=0.1,
    )
    return _parse_reply(response.output_text)


def _drop_nested(entities: list[PIIEntity]) -> list[PIIEntity]:
    """Drop findings that repeat, or lie inside, another one.

    Two pieces can report the same mention, and one may see only "John" where
    the other sees "John Smith". Keeping "John" would leave "Smith" visible.
    """
    result: list[PIIEntity] = []
    for entity in sorted(entities, key=lambda e: (e.start, -e.end, -e.confidence)):
        if not result or entity.end > result[-1].end:
            result.append(entity)
    return result


async def _detect_llm(text: str, client: AsyncOpenAI) -> PIIScan:
    """Use the LLM to detect contextual PII (names, addresses, etc.).

    Best effort: a failed piece or an unusable item is skipped and marks the
    scan as degraded. The regex pass still provides a baseline.
    """
    replies = await asyncio.gather(
        *(_ask_llm(chunk, client) for chunk in _split_chunks(text)),
        return_exceptions=True,
    )

    entities: list[PIIEntity] = []
    degraded = False
    for reply in replies:
        if isinstance(reply, Exception):
            # The type alone: a message could quote the text being scanned
            logger.warning("PII scan: LLM pass failed (%s)", type(reply).__name__)
            degraded = True
            continue
        if isinstance(reply, BaseException):
            raise reply
        for item in reply:
            found = _locate_item(item, text)
            if found is None:
                degraded = True
            else:
                entities.extend(found)
    return PIIScan(_drop_nested(entities), degraded)


# ── Public API ──────────────────────────────────────────────────────


def _deduplicate(entities: list[PIIEntity]) -> list[PIIEntity]:
    """Remove overlapping entities, preferring higher confidence, then length."""
    if not entities:
        return []

    # On equal confidence the longer match wins: the phone pattern also matches
    # the first 12 digits of a card number, which would leave the last 4 visible
    sorted_entities = sorted(
        entities, key=lambda e: (-e.confidence, e.start - e.end, e.start)
    )
    result: list[PIIEntity] = []
    occupied: list[tuple[int, int]] = []

    for entity in sorted_entities:
        # Check if this entity overlaps with any already-accepted entity
        overlaps = any(
            entity.start < occ_end and entity.end > occ_start
            for occ_start, occ_end in occupied
        )
        if not overlaps:
            result.append(entity)
            occupied.append((entity.start, entity.end))

    # Return sorted by position for consistent ordering
    return sorted(result, key=lambda e: e.start)


async def detect_pii(text: str, client: AsyncOpenAI) -> PIIScan:
    """Detect PII using both regex and LLM in parallel, then deduplicate."""
    regex_results, llm_scan = await asyncio.gather(
        asyncio.to_thread(_detect_regex, text),
        _detect_llm(text, client),
    )
    return PIIScan(
        entities=_deduplicate(regex_results + llm_scan.entities),
        degraded=llm_scan.degraded,
    )
