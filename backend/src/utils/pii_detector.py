"""
PII (Personally Identifiable Information) detection.

Hybrid approach:
  1. Regex patterns for structured PII (high confidence, fast)
  2. LLM (Ollama 12b) for contextual PII (names, addresses, organizations)

Both run in parallel, then overlapping findings are merged. Whatever is found
is looked up in the whole text, in every spelling that utils/fold.py knows.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import math
import re
from bisect import bisect_right
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import accumulate
from typing import Any

from openai import AsyncOpenAI

import config
from utils.fold import Folded, find_mentions, fold, has_content
from utils.llm import answer_text

logger = logging.getLogger("fluently")


@dataclass
class PIIEntity:
    type: str
    value: str
    start: int
    end: int
    confidence: float
    source: str  # "regex" or "llm"
    # Might be something else, like "Annual" for the name "Ann"
    uncertain: bool = False


@dataclass
class PIIScan:
    entities: list[PIIEntity]
    # True if the LLM pass missed part of the text or named something that
    # couldn't be used, so names, addresses and the like may be missing
    degraded: bool = False


# ── Types ───────────────────────────────────────────────────────────

PII_TYPES = frozenset(
    {
        "EMAIL",
        "PHONE",
        "SSN",
        "CREDIT_CARD",
        "IP_ADDRESS",
        "PERSON_NAME",
        "ADDRESS",
        "ORGANIZATION",
        "DATE_OF_BIRTH",
        "PASSPORT",
        "DRIVER_LICENSE",
        "BANK_ACCOUNT",
        "ID_NUMBER",
    }
)


def known_type(label: Any) -> str:
    """One of PII_TYPES, or UNKNOWN.

    A label ends up in the redacted text, and the model may put anything in it,
    the private text included.
    """
    if isinstance(label, str):
        name = re.sub(r"[\s\-]+", "_", label.strip()).upper()
        if name in PII_TYPES:
            return name
    return "UNKNOWN"


# ── Regex patterns ──────────────────────────────────────────────────

# These run on folded text: any dash is "-", any white space is one space
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "PHONE",
        re.compile(r"(?:\+?\d{1,3}[-. ]?)?\(?\d{2,4}\)?[-. ]?\d{3,4}[-. ]?\d{3,4}"),
    ),
    # Any grouping, if it starts the way phone numbers do: +370 612 34567
    (
        "PHONE",
        re.compile(r"(?:\+|\b00)\d(?:[ .\-()/]{0,3}\d){7,14}"),
    ),
    # 06 12 34 56 78. Longer than a date, which may start with 0 as well
    (
        "PHONE",
        re.compile(r"(?<!\d)\(?0\d(?:[ .\-()/]{0,3}\d){7,12}"),
    ),
    (
        "SSN",
        re.compile(r"\d{3}[-. ]\d{2}[-. ]\d{4}"),
    ),
    (
        "CREDIT_CARD",
        re.compile(r"(?:\d{4}[- ]?){3}\d{4}"),
    ),
    (
        "IP_ADDRESS",
        re.compile(r"(?:\d{1,3}\.){3}\d{1,3}"),
    ),
    (
        "BANK_ACCOUNT",  # IBAN
        re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
    ),
]
_EMAIL_DOMAIN = re.compile(r"@(?:[\w\-]+\.)+\w{2,}")
_CARD_DIGITS = re.compile(r"\d(?:[ \-]?\d){12,18}")
_COLONS = re.compile(r"(?<![\w:])[0-9A-Fa-f:.]{3,45}(?!\w)")


def _passes_luhn(number: str) -> bool:
    """The check digit that every payment card has."""
    digits = [int(c) for c in number if c.isdigit()]
    doubled = [d * 2 - 9 if d > 4 else d * 2 for d in digits[-2::-2]]
    return (sum(digits[-1::-2]) + sum(doubled)) % 10 == 0


def _structured_spans(f: str) -> Iterator[tuple[str, int, int]]:
    """Type, start and end of everything with a recognisable form."""
    for pii_type, pattern in _PATTERNS:
        for m in pattern.finditer(f):
            yield pii_type, m.start(), m.end()

    for m in _EMAIL_DOMAIN.finditer(f):
        start = m.start()
        while start > 0 and (f[start - 1].isalnum() or f[start - 1] in "._%+-'"):
            start -= 1
        if start < m.start():
            yield "EMAIL", start, m.end()

    # Cards that aren't in groups of four, like American Express
    for m in _CARD_DIGITS.finditer(f):
        if _passes_luhn(m.group()):
            yield "CREDIT_CARD", m.start(), m.end()

    for m in _COLONS.finditer(f):
        address = m.group().rstrip(".")
        with suppress(ValueError):
            ipaddress.IPv6Address(address)
            yield "IP_ADDRESS", m.start(), m.start() + len(address)


def _detect_regex(text: str, folded: Folded | None = None) -> list[PIIEntity]:
    """Run regex patterns against text, returning all matches."""
    folded = folded or fold(text)
    f = folded.text
    found: set[tuple[str, int, int]] = set()
    for pii_type, start, end in _structured_spans(f):
        # Part of a longer number would leave the rest of it readable
        while start > 0 and f[start].isdigit() and f[start - 1].isdigit():
            start -= 1
        while end < len(f) and f[end - 1].isdigit() and f[end].isdigit():
            end += 1
        found.add((pii_type, *folded.span(start, end)))

    return [
        PIIEntity(
            type=pii_type,
            value=text[start:end],
            start=start,
            end=end,
            confidence=0.95,
            source="regex",
        )
        for pii_type, start, end in sorted(found, key=lambda e: e[1])
    ]


# ── LLM-based detection ────────────────────────────────────────────

_LLM_PROMPT = """\
Analyze the following text and identify all personally identifiable information (PII).
Return ONLY a JSON array of objects. Each object must have:
- "type": one of PERSON_NAME, ADDRESS, ORGANIZATION, DATE_OF_BIRTH, PASSPORT, DRIVER_LICENSE, BANK_ACCOUNT, ID_NUMBER, PHONE, EMAIL
- "value": the exact text that constitutes PII, copied as it is written
- "confidence": a float between 0 and 1

If no PII is found, return an empty array: []

Text to analyze:
"""


# The model reads this much at a time, so longer texts are scanned in pieces
_CHUNK_SIZE = 8000
# Longer than any name or address, so one cut by an edge is whole in the next piece
_CHUNK_OVERLAP = 400

_DEFAULT_CONFIDENCE = 0.7


def _cost(ch: str) -> int:
    """How much of a piece a character takes up.

    English has about four characters to a token. Digits, and letters of other
    alphabets, can take one each. Ollama drops, without a word, what doesn't
    fit in the model's context, and names in there would be missed.
    """
    return 1 if ch.isascii() and not ch.isdigit() else 3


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
    costs = [0, *accumulate(map(_cost, text))]
    chunks: list[str] = []
    start = 0
    while costs[-1] - costs[start] > _CHUNK_SIZE:
        end = bisect_right(costs, costs[start] + _CHUNK_SIZE) - 1
        end = _word_start(text, end)
        chunks.append(text[start:end])
        start = _word_start(text, end - _CHUNK_OVERLAP)
    chunks.append(text[start:])
    return chunks


def _parse_reply(raw: str) -> list[Any]:
    """Read the JSON array out of a model reply. Raises ValueError if there is none."""
    # Inside a markdown code block, or several
    blocks = raw.split("```")[1::2] if "```" in raw else [raw]

    items: list[Any] = []
    for block in blocks:
        found = json.loads(block.strip().removeprefix("json"))
        if not isinstance(found, list):
            raise ValueError("reply is not a JSON array")
        items.extend(found)
    return items


def _parse_confidence(raw: Any) -> float:
    with suppress(TypeError, ValueError, OverflowError):
        confidence = float(raw)
        if math.isfinite(confidence):
            return min(max(confidence, 0.0), 1.0)
    return _DEFAULT_CONFIDENCE


# Words that come with a name but don't tell who it is
_NOT_NAMES = frozenset(
    "mr mrs ms miss dr prof sir madam herr frau monsieur madame senor senora "
    "signor signora the and von van der den del della dos jr sr".split()
)


def _name_parts(name: str) -> list[str]:
    """The words of a full name that may turn up alone: "Smith" for "Ann Smith"."""
    words = [w.strip(".,'’\"()") for w in name.split()]
    if len(words) < 2:
        return []
    return [
        w
        for w in words
        if w.lower() not in _NOT_NAMES and not w.islower()
        # Two Chinese characters are a name, two Latin letters are an initial
        and len(w) >= (2 if w[:1] >= "\u2e80" else 3)
    ]


def _locate_item(item: Any, text: str, folded: Folded) -> list[PIIEntity] | None:
    """Every mention in text of one finding, or None if the finding is unusable."""
    if not isinstance(item, dict) or not isinstance(item.get("value"), str):
        return None
    value = item["value"].strip()
    # The model saw something and didn't say what
    if not has_content(value):
        return None

    pii_type = known_type(item.get("type"))

    def entity(start: int, end: int, uncertain: bool) -> PIIEntity:
        return PIIEntity(
            type=pii_type,
            value=text[start:end],
            start=start,
            end=end,
            confidence=_parse_confidence(item.get("confidence")),
            source="llm",
            uncertain=uncertain,
        )

    # The model lists a value once; every mention has to be redacted
    entities = [
        entity(m.start, m.end, m.uncertain) for m in find_mentions(folded, value)
    ]
    if not entities:
        return None  # The model reworded it, so there is nothing to redact

    if pii_type == "PERSON_NAME":
        for part in _name_parts(value):
            entities.extend(
                entity(m.start, m.end, True)
                for m in find_mentions(folded, part)
                if not m.uncertain
            )
    return entities


async def _ask_llm(chunk: str, client: AsyncOpenAI) -> list[Any]:
    response = await client.responses.create(
        model=config.LLM_MODEL,
        input=_LLM_PROMPT + chunk,
        temperature=0.1,
    )
    return _parse_reply(answer_text(response))


def _locate_items(items: list[Any], text: str, folded: Folded) -> PIIScan:
    """Turn what the model listed into places in the text."""
    entities: list[PIIEntity] = []
    degraded = False
    # Pieces overlap, and most name the same people
    unique = {json.dumps(item, sort_keys=True): item for item in items}
    for item in unique.values():
        found = _locate_item(item, text, folded)
        if found is None:
            degraded = True
        else:
            entities.extend(found)
    return PIIScan(entities, degraded)


async def _detect_llm(text: str, client: AsyncOpenAI, folded: Folded) -> PIIScan:
    """Use the LLM to detect contextual PII (names, addresses, etc.).

    Best effort: a failed piece or an unusable item is skipped and marks the
    scan as degraded. The regex pass still provides a baseline.
    """
    replies = await asyncio.gather(
        *(_ask_llm(chunk, client) for chunk in _split_chunks(text)),
        return_exceptions=True,
    )

    items: list[Any] = []
    failed = False
    for reply in replies:
        if isinstance(reply, Exception):
            # The type alone: a message could quote the text being scanned
            logger.warning("PII scan: LLM pass failed (%s)", type(reply).__name__)
            failed = True
            continue
        if isinstance(reply, BaseException):
            raise reply
        items.extend(reply)

    scan = await asyncio.to_thread(_locate_items, items, text, folded)
    return replace(scan, degraded=scan.degraded or failed)


# ── Public API ──────────────────────────────────────────────────────


def merge_overlapping(entities: list[PIIEntity]) -> list[PIIEntity]:
    """Combine findings that share characters, so nothing any of them saw is left out.

    Picking one of two overlapping findings would leave the rest of the other
    visible: "@example.com" next to a redacted name, or "Smith" when another
    piece of the text only showed "John". The longest one gives the type.
    """
    merged: list[PIIEntity] = []
    longest = 0
    # At the same start the longer one comes first, then the surer one
    for entity in sorted(
        entities, key=lambda e: (e.start, -e.end, e.uncertain, -e.confidence)
    ):
        length = entity.end - entity.start
        if not merged or entity.start >= merged[-1].end:
            merged.append(entity)
            longest = length
            continue

        last = merged[-1]
        if entity.end <= last.end:
            continue
        merged[-1] = replace(
            entity if length > longest else last,
            start=last.start,
            end=entity.end,
            value=last.value + entity.value[last.end - entity.start :],
            uncertain=last.uncertain and entity.uncertain,
        )
        longest = max(longest, length)
    return merged


async def detect_pii(text: str, client: AsyncOpenAI) -> PIIScan:
    """Detect PII using both regex and LLM in parallel, then merge."""
    folded = await asyncio.to_thread(fold, text)
    regex_results, llm_scan = await asyncio.gather(
        asyncio.to_thread(_detect_regex, text, folded),
        _detect_llm(text, client, folded),
    )
    return PIIScan(
        entities=merge_overlapping(regex_results + llm_scan.entities),
        degraded=llm_scan.degraded,
    )
