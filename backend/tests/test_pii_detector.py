"""
Tests for PII detection (utils/pii_detector).

Focuses on the regex-based detection and merging of overlaps.
The LLM pass runs against a fake client that answers from what it is sent.
"""

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest

from utils.fold import find_mentions, fold
from utils.pii_detector import (
    _CHUNK_OVERLAP,
    _CHUNK_SIZE,
    _LLM_PROMPT,
    PIIEntity,
    _detect_regex,
    _split_chunks,
    detect_pii,
    merge_overlapping,
)
from utils.pii_redactor import RedactionStrategy, redact_text

# ── Helpers ───────────────────────────────────────────────────────────


def _entity(
    pii_type: str,
    value: str,
    start: int,
    end: int,
    confidence: float = 0.95,
    source: str = "regex",
) -> PIIEntity:
    return PIIEntity(
        type=pii_type,
        value=value,
        start=start,
        end=end,
        confidence=confidence,
        source=source,
    )


# ── Tests for _detect_regex ───────────────────────────────────────────


class TestDetectRegex:
    # ── Email ─────────────────────────────────────────────────────

    def test_detects_email(self):
        text = "Contact us at hello@example.com for more info."
        entities = _detect_regex(text)
        emails = [e for e in entities if e.type == "EMAIL"]
        assert len(emails) == 1
        assert emails[0].value == "hello@example.com"

    def test_detects_email_with_plus(self):
        text = "Send to user+tag@gmail.com please."
        entities = _detect_regex(text)
        emails = [e for e in entities if e.type == "EMAIL"]
        assert len(emails) == 1
        assert emails[0].value == "user+tag@gmail.com"

    def test_no_email_in_plain_text(self):
        text = "This sentence has no email at all."
        entities = _detect_regex(text)
        emails = [e for e in entities if e.type == "EMAIL"]
        assert len(emails) == 0

    # ── Phone ─────────────────────────────────────────────────────

    def test_detects_us_phone(self):
        text = "Call me at (555) 123-4567."
        entities = _detect_regex(text)
        phones = [e for e in entities if e.type == "PHONE"]
        assert len(phones) >= 1

    def test_detects_international_phone(self):
        text = "His number is +44 20 7946 0958."
        entities = _detect_regex(text)
        phones = [e for e in entities if e.type == "PHONE"]
        assert len(phones) >= 1

    # ── SSN ───────────────────────────────────────────────────────

    def test_detects_ssn(self):
        text = "Her SSN is 123-45-6789."
        entities = _detect_regex(text)
        ssns = [e for e in entities if e.type == "SSN"]
        assert len(ssns) == 1
        assert ssns[0].value == "123-45-6789"

    def test_no_ssn_without_dashes(self):
        text = "The number 123456789 is not formatted as an SSN."
        entities = _detect_regex(text)
        ssns = [e for e in entities if e.type == "SSN"]
        assert len(ssns) == 0

    # ── Credit Card ───────────────────────────────────────────────

    def test_detects_credit_card_with_spaces(self):
        text = "Card: 4111 1111 1111 1111"
        entities = _detect_regex(text)
        cards = [e for e in entities if e.type == "CREDIT_CARD"]
        assert len(cards) == 1

    def test_detects_credit_card_with_dashes(self):
        text = "Card: 4111-1111-1111-1111"
        entities = _detect_regex(text)
        cards = [e for e in entities if e.type == "CREDIT_CARD"]
        assert len(cards) == 1

    # ── IP Address ────────────────────────────────────────────────

    def test_detects_ip_address(self):
        text = "Server at 192.168.1.100 is down."
        entities = _detect_regex(text)
        ips = [e for e in entities if e.type == "IP_ADDRESS"]
        assert len(ips) == 1
        assert ips[0].value == "192.168.1.100"

    def test_no_ip_in_plain_text(self):
        text = "No addresses here."
        entities = _detect_regex(text)
        ips = [e for e in entities if e.type == "IP_ADDRESS"]
        assert len(ips) == 0

    # ── Offsets ───────────────────────────────────────────────────

    def test_offsets_correct(self):
        text = "Email: test@test.com"
        entities = _detect_regex(text)
        emails = [e for e in entities if e.type == "EMAIL"]
        assert len(emails) == 1
        e = emails[0]
        assert text[e.start : e.end] == "test@test.com"

    def test_confidence_is_0_95(self):
        text = "SSN: 111-22-3333"
        entities = _detect_regex(text)
        for e in entities:
            if e.type == "SSN":
                assert e.confidence == 0.95

    def test_source_is_regex(self):
        text = "hello@world.org"
        entities = _detect_regex(text)
        for e in entities:
            assert e.source == "regex"

    # ── Multiple entities ─────────────────────────────────────────

    def test_multiple_entities_in_one_text(self):
        text = "Email: a@b.com, SSN: 111-22-3333, IP: 10.0.0.1"
        entities = _detect_regex(text)
        types_found = {e.type for e in entities}
        assert "EMAIL" in types_found
        assert "SSN" in types_found
        assert "IP_ADDRESS" in types_found

    def test_empty_text(self):
        assert _detect_regex("") == []


# ── Tests for merge_overlapping ────────────────────────────────────────────


class TestMergeOverlapping:
    def test_empty_list(self):
        assert merge_overlapping([]) == []

    def test_no_overlaps_passes_through(self):
        entities = [
            _entity("EMAIL", "a@b.com", 0, 7),
            _entity("SSN", "111-22-3333", 20, 31),
        ]
        result = merge_overlapping(entities)
        assert len(result) == 2

    def test_longer_match_beats_a_surer_part_of_it(self):
        whole = _entity("PHONE", "123-456-7890", 0, 12, confidence=0.7, source="llm")
        part = _entity("SSN", "123-45-6789", 0, 11, confidence=0.95, source="regex")
        assert merge_overlapping([part, whole]) == [whole]

    def test_identical_entities_deduped(self):
        e1 = _entity("EMAIL", "a@b.com", 5, 12, confidence=0.95)
        e2 = _entity("EMAIL", "a@b.com", 5, 12, confidence=0.90, source="llm")
        result = merge_overlapping([e1, e2])
        assert len(result) == 1
        assert result[0].confidence == 0.95

    def test_non_overlapping_same_type_preserved(self):
        e1 = _entity("EMAIL", "a@b.com", 0, 7)
        e2 = _entity("EMAIL", "c@d.com", 20, 27)
        result = merge_overlapping([e1, e2])
        assert len(result) == 2

    def test_result_sorted_by_position(self):
        e1 = _entity("SSN", "111-22-3333", 50, 61)
        e2 = _entity("EMAIL", "a@b.com", 10, 17)
        result = merge_overlapping([e1, e2])
        assert result[0].start < result[1].start

    def test_partial_overlaps_are_covered_from_end_to_end(self):
        text = "At Smith Lane Corp Ltd today"
        entities = [
            _entity("ORGANIZATION", "Lane Corp Ltd", 9, 22, confidence=0.6),
            _entity("PERSON_NAME", "Smith Lane", 3, 13, confidence=0.99),
        ]
        merged = merge_overlapping(entities)
        assert [(e.type, e.value, e.start, e.end) for e in merged] == [
            ("ORGANIZATION", "Smith Lane Corp Ltd", 3, 22)
        ]
        assert redact_text(text, merged) == "At [ORGANIZATION] today"

    def test_adjacent_entities_stay_apart(self):
        entities = [_entity("SSN", "111", 0, 3), _entity("PHONE", "222", 3, 6)]
        assert merge_overlapping(entities) == entities

    async def test_name_inside_an_email_does_not_uncover_the_rest(self):
        """The model is often surer of a name than the pattern is of the address."""
        reply = '[{"type": "PERSON_NAME", "value": "john.smith", "confidence": 0.99}]'
        text = "Write to john.smith@example.com or ask john.smith."
        scan = await detect_pii(text, _client(lambda _: reply))
        assert (
            redact_text(text, scan.entities) == "Write to [EMAIL] or ask [PERSON_NAME]."
        )

    def test_single_entity(self):
        result = merge_overlapping([_entity("EMAIL", "x@y.z", 0, 5)])
        assert len(result) == 1

    def test_card_number_beats_the_phone_match_inside_it(self):
        """The phone pattern covers 12 of the 16 digits; keeping it leaks 4."""
        text = "Card: 4111 1111 1111 1234"
        entities = merge_overlapping(_detect_regex(text))
        assert [(e.type, e.value) for e in entities] == [
            ("CREDIT_CARD", "4111 1111 1111 1234")
        ]
        assert redact_text(text, entities) == "Card: [CREDIT_CARD]"


# ── Tests for find_mentions ───────────────────────────────────────────────


class TestFindMentions:
    @pytest.mark.parametrize(
        "text, value, expected",
        [
            ("Ann met Bob. Ann left.", "Ann", [0, 13]),
            ("Annual review by Ann", "Ann", [0, 17]),
            ("NameAnnTitle", "Ann", [4]),
            ("田中さんと田中", "田中", [0, 5]),
            ("a.b (x) a.b", "a.b", [0, 8]),
            ("nobody here", "Ann", []),
        ],
    )
    def test_offsets(self, text, value, expected):
        assert [m.start for m in find_mentions(fold(text), value)] == expected

    async def test_every_mention_of_a_name_is_redacted(self):
        client = MagicMock()
        client.responses.create = AsyncMock(
            return_value=MagicMock(
                output_text='[{"type": "PERSON_NAME", "value": "John Smith"}]'
            )
        )
        text = "John Smith called. Please ring John Smith back."
        entities = (await detect_pii(text, client)).entities
        assert (
            redact_text(text, entities)
            == "[PERSON_NAME] called. Please ring [PERSON_NAME] back."
        )


# ── Tests for the LLM pass ────────────────────────────────────────────


def _client(reply) -> MagicMock:
    """A client whose answer is reply(chunk), given only the text it was sent."""

    async def create(*, input, **_):
        return SimpleNamespace(output_text=reply(input.removeprefix(_LLM_PROMPT)))

    client = MagicMock()
    client.responses.create = AsyncMock(side_effect=create)
    return client


def _finds(*names: str):
    """A model that reports each of these names it can see in full."""
    return lambda chunk: json.dumps(
        [
            {"type": "PERSON_NAME", "value": n, "confidence": 0.9}
            for n in names
            if n in chunk
        ]
    )


def _text_with(name: str, at: int, length: int) -> str:
    filler = "lorem ipsum " * (length // 12 + 1)
    return f"{filler[: at - 1]} {name} {filler}"[:length]


class TestLLMScan:
    @pytest.mark.parametrize("length", [1, 400, 8000, 8001, 15_600, 50_000])
    @pytest.mark.parametrize("separator", [" ", ""])
    def test_chunks_cover_the_text(self, length, separator):
        text = separator.join(f"{i:05}" for i in range(length))[:length]
        chunks = _split_chunks(text)
        assert all(len(c) <= _CHUNK_SIZE for c in chunks)
        # Each piece starts inside the one before it, by at least the overlap
        end = len(chunks[0])
        for chunk in chunks[1:]:
            start = text.index(chunk)
            assert start <= end - _CHUNK_OVERLAP
            end = start + len(chunk)
        assert end == length

    async def test_name_deep_in_a_long_text(self):
        text = _text_with("John Smith", at=20_000, length=50_000)
        scan = await detect_pii(text, _client(_finds("John Smith")))
        assert [(e.start, e.end) for e in scan.entities] == [(20_000, 20_010)]
        assert not scan.degraded

    @pytest.mark.parametrize("at", range(_CHUNK_SIZE - 12, _CHUNK_SIZE + 3))
    async def test_name_on_a_chunk_edge(self, at):
        """Whichever side of the edge it falls, it is found whole and once."""
        text = _text_with("John Smith", at=at, length=20_000)
        scan = await detect_pii(text, _client(_finds("John Smith")))
        assert [(e.start, e.value) for e in scan.entities] == [(at, "John Smith")]

    async def test_name_in_an_overlap_is_reported_once(self):
        at = _CHUNK_SIZE - _CHUNK_OVERLAP // 2
        text = _text_with("John Smith", at=at, length=12_000)
        client = _client(_finds("John Smith"))
        assert sum("John Smith" in c for c in _split_chunks(text)) == 2
        scan = await detect_pii(text, client)
        assert [e.start for e in scan.entities] == [at]

    async def test_whole_name_beats_a_surer_part_of_it(self):
        reply = json.dumps(
            [
                {"type": "PERSON_NAME", "value": "John", "confidence": 0.99},
                {"type": "PERSON_NAME", "value": "John Smith", "confidence": 0.8},
            ]
        )
        text = "John Smith called. John left."
        scan = await detect_pii(text, _client(lambda _: reply))
        assert (
            redact_text(text, scan.entities)
            == "[PERSON_NAME] called. [PERSON_NAME] left."
        )

    @pytest.mark.parametrize(
        "bad", ["Ann Lee", None, 7, {"type": "PERSON_NAME"}, {"value": ["Ann Lee"]}]
    )
    async def test_bad_item_does_not_drop_the_good_ones(self, bad):
        good = {"type": "PERSON_NAME", "value": "John Smith", "confidence": 0.9}
        scan = await detect_pii(
            "John Smith met Ann Lee.", _client(lambda _: json.dumps([bad, good]))
        )
        assert [e.value for e in scan.entities] == ["John Smith"]
        assert scan.degraded

    @pytest.mark.parametrize("confidence", ['"high"', "null", "NaN", "[]"])
    async def test_odd_confidence_or_type_keeps_the_name(self, confidence):
        reply = f'[{{"type": null, "value": "Ann", "confidence": {confidence}}}]'
        scan = await detect_pii("Ann left.", _client(lambda _: reply))
        assert [(e.type, e.value, e.confidence) for e in scan.entities] == [
            ("UNKNOWN", "Ann", 0.7)
        ]
        assert not scan.degraded

    async def test_name_that_is_not_in_the_text_degrades(self):
        """A name the model reworded can't be redacted, so say so."""
        reply = '[{"type": "PERSON_NAME", "value": "Jon Smyth"}]'
        scan = await detect_pii("John Smith called.", _client(lambda _: reply))
        assert scan.entities == []
        assert scan.degraded

    @pytest.mark.parametrize("reply", ["Sorry, I can't.", "", '{"value": "Ann"}'])
    async def test_unreadable_reply_degrades(self, reply):
        scan = await detect_pii("Ann: a@b.com", _client(lambda _: reply))
        assert [e.type for e in scan.entities] == ["EMAIL"]
        assert scan.degraded

    async def test_model_error_keeps_the_regex_findings(self):
        client = MagicMock()
        client.responses.create = AsyncMock(side_effect=RuntimeError("model down"))
        scan = await detect_pii("Ann: a@b.com", client)
        assert [e.type for e in scan.entities] == ["EMAIL"]
        assert scan.degraded

    async def test_one_failed_chunk_keeps_the_others(self):
        def reply(chunk: str) -> str:
            if "Ann Lee" in chunk:
                raise RuntimeError("timed out")
            return _finds("John Smith")(chunk)

        text = "Ann Lee " + _text_with("John Smith", at=20_000, length=30_000)
        scan = await detect_pii(text, _client(reply))
        assert [e.value for e in scan.entities] == ["John Smith"]
        assert scan.degraded

    async def test_clean_scan_is_not_degraded(self):
        scan = await detect_pii("Nothing here.", _client(lambda _: "```json\n[]\n```"))
        assert scan.entities == []
        assert not scan.degraded

    @pytest.mark.parametrize("value", ["", "  ", "\n", "\u200b", "\u00a0", "…"])
    async def test_blank_finding_is_not_a_clean_scan(self, value):
        """The model saw something and didn't say what, so names may be missing."""
        reply = json.dumps([{"type": "PERSON_NAME", "value": value}])
        scan = await detect_pii("Ann Lee called.", _client(lambda _: reply))
        assert scan.entities == []
        assert scan.degraded

    @pytest.mark.parametrize(
        "label", ["Ann Lee", "PERSON_NAME: Ann Lee", "ann lee", "[Ann Lee]"]
    )
    async def test_label_made_up_by_the_model_does_not_reach_the_mask(self, label):
        reply = json.dumps([{"type": label, "value": "Ann Lee"}])
        text = "Ann Lee called."
        scan = await detect_pii(text, _client(lambda _: reply))
        assert redact_text(text, scan.entities) == "[UNKNOWN] called."
        # The same label sent straight to the redactor
        raw = _entity(label, "Ann Lee", 0, 7)
        assert redact_text(text, [raw]) == "[UNKNOWN] called."
        assert (
            redact_text(text, [raw], RedactionStrategy.SYNTHETIC) == "[UNKNOWN] called."
        )

    async def test_name_inside_a_joined_word_is_found_too(self):
        """It used to be looked for only if the name never stood alone."""
        text = "Ann called. See Annsfile and scan_Ann2.pdf."
        scan = await detect_pii(text, _client(_finds("Ann")))
        assert "Ann" not in redact_text(text, scan.entities)

    async def test_every_code_block_in_a_reply_is_read(self):
        reply = """```json
[{"type": "PERSON_NAME", "value": "Ann Lee"}]
```
and
```json
[{"type": "PERSON_NAME", "value": "John Smith"}]
```"""
        scan = await detect_pii("Ann Lee met John Smith.", _client(lambda _: reply))
        assert [e.value for e in scan.entities] == ["Ann Lee", "John Smith"]

    async def test_answer_cut_off_by_a_limit_degrades(self):
        client = MagicMock()
        client.responses.create = AsyncMock(
            return_value=SimpleNamespace(output_text="[]", status="incomplete")
        )
        scan = await detect_pii("Ann Lee called.", client)
        assert scan.degraded

    @pytest.mark.parametrize("text", ["Привет, мир! " * 2000, "1234567890 " * 2000])
    async def test_pieces_are_shorter_where_the_model_needs_more_room(self, text):
        """Ollama drops what doesn't fit, and names in there would be missed."""
        chunks = _split_chunks(text)
        assert max(map(len, chunks)) < _CHUNK_SIZE / 2
        assert text.endswith(chunks[-1])


# ── The same name, spelled differently ────────────────────────────────


class TestSpellings:
    """The model lists a name once. Every spelling of it has to be redacted."""

    @pytest.mark.parametrize(
        "again",
        [
            "JOSÉ SMITH",
            "josé smith",
            "Jose Smith",
            "Jose\u0301 Smith",
            "José  Smith",
            "José\nSmith",
            "José\n\nSmith",
            "José\r\n   Smith",
            "José\u00a0Smith",
            "José\u200bSmith",
            "Jo\u200bsé Smith",
            "José Smi\u00adth",
            "José Smi-\nth",
            "José Smi\u00ad\nth",
            "Ｊｏｓé Ｓｍｉｔｈ",
            "𝐉𝐨𝐬é 𝐒𝐦𝐢𝐭𝐡",
            "Jоsé Smіth",  # Cyrillic о and і
            "José_Smith",
            "José.Smith",
            "JoséSmith",
            "josesmith",
        ],
    )
    @pytest.mark.parametrize("before, after", [(" ", " "), ("(", ")"), ("\n", "\n")])
    async def test_spelling(self, again, before, after):
        text = f"José Smith signed.{before}{again}{after}agreed."
        scan = await detect_pii(text, _client(_finds("José Smith")))
        assert (
            redact_text(text, scan.entities)
            == f"[PERSON_NAME] signed.{before}[PERSON_NAME]{after}agreed."
        )
        assert not scan.degraded

    @pytest.mark.parametrize(
        "name, again",
        [
            ("Ann O'Brien", "Ann O’Brien"),
            ("Anna-Lena Groß", "ANNA‑LENA GROSS"),
            ("Łukasz Żak", "Lukasz Zak"),
            ("Иван Петров", "ИВАН ПЕТРОВ"),
            ("田中 太郎", "田中太郎"),
            ("محمد علي", "مُحَمَّد علي"),
        ],
    )
    async def test_other_alphabets(self, name, again):
        text = f"{name}: {again}."
        scan = await detect_pii(text, _client(_finds(name)))
        assert redact_text(text, scan.entities) == "[PERSON_NAME]: [PERSON_NAME]."

    async def test_name_across_pages_and_across_pieces(self):
        """The name is whole once, far from where a page break splits it."""
        filler = "lorem ipsum " * 1500
        text = f"Ann Lee.\n\n{filler}\n\nsigned by Ann\n\nLee, {filler}"
        client = _client(_finds("Ann Lee"))
        scan = await detect_pii(text, client)
        assert client.responses.create.call_count > 3
        assert "Ann" not in redact_text(text, scan.entities)
        assert "Lee" not in redact_text(text, scan.entities)

    async def test_part_of_a_name_alone_is_listed(self):
        text = "Mr John Smith called. Smith was late, and so was JOHN."
        scan = await detect_pii(text, _client(_finds("Mr John Smith")))
        assert [(e.value, e.uncertain) for e in scan.entities] == [
            ("Mr John Smith", False),
            ("Smith", True),
            ("JOHN", True),
        ]

    async def test_longer_words_are_listed_whole_and_marked(self):
        text = "Mark sold Marks shop at the Market. Remark: mark it."
        scan = await detect_pii(text, _client(_finds("Mark")))
        assert [(e.value, e.uncertain) for e in scan.entities] == [
            ("Mark", False),
            ("Marks", True),
            ("Market", True),
            ("Remark", True),
            ("mark", True),
        ]

    async def test_short_names_are_not_seen_in_every_word(self):
        text = "Ann and Li planned an annual channel. Likely, he cannot."
        scan = await detect_pii(text, _client(_finds("Ann", "Li")))
        assert [e.value for e in scan.entities] == ["Ann", "Li"]


class TestForms:
    """Numbers and addresses that the patterns used to miss, whole or in part."""

    @pytest.mark.parametrize(
        "value",
        [
            "+370 612 34567",
            "+370 (612) 34 567",
            "00370 612 34567",
            "06 12 34 56 78",
            "(030) 1234 5678",
            "+49 30 12345678",
            "123 45 6789",
            "123‑45‑6789",  # Non-breaking hyphens
            "123\u00a045\u00a06789",
            "１２３-４５-６７８９",
            "3782 822463 10005",
            "DE89 3704 0044 0532 0130 00",
            "LT121000011101001000",
            "müller@example.com",
            "jonas@įmonė.lt",
            "ann\u200b@example.com",
            "аnn@example.com",  # Cyrillic а
            "o'brien@example.com",
            "2001:db8::ff00:42:8329",
            "41111111111111112222",
        ],
    )
    async def test_is_covered_whole(self, value):
        text = f"Use {value} please."
        scan = await detect_pii(text, _client(lambda _: "[]"))
        redacted = redact_text(text, scan.entities, RedactionStrategy.ASTERISK)
        assert redacted == f"Use {'*' * len(value)} please."

    @pytest.mark.parametrize(
        "text",
        [
            "On 2026-12-29 at 10:30:45.",
            "From 29.12.2026 to 01/02/2027.",
            "Std::vector costs $1,234,567.00 (see 12:30).",
            "Meet @ noon, @someone. Ratio 3:4:5.",
        ],
    )
    async def test_dates_and_prices_are_left_alone(self, text):
        scan = await detect_pii(text, _client(lambda _: "[]"))
        assert scan.entities == []

    async def test_long_input_is_quick(self):
        """Patterns that retry from every letter take minutes on a long word."""
        for text in ("a" * 200_000, "1 " * 100_000, "a." * 100_000, "-\n" * 100_000):
            started = time.monotonic()
            await detect_pii(text, _client(_finds("Ann Lee")))
            assert time.monotonic() - started < 10
