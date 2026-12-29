"""
Finding a value in a text that spells it a little differently.

A name reaches the scan as the model writes it: "José Smith". The document may
have "JOSE  SMITH", "José\\nSmith", "José Smi-\\nth", or a Cyrillic letter that
looks like a Latin one. Each of those has to be found, or it stays readable.

fold() reduces a text to plain letters and remembers where each one came from.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import groupby

# Letters that NFKD leaves alone but people, and models, write without the mark
_PLAIN = {
    "ß": "ss", "ẞ": "SS", "ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d",
    "Đ": "D", "ð": "d", "Ð": "D", "þ": "th", "Þ": "Th", "æ": "ae", "Æ": "AE",
    "œ": "oe", "Œ": "OE", "ı": "i", "ħ": "h", "Ħ": "H",
}  # fmt: skip

# Cyrillic and Greek letters that look like Latin ones. Only used in words that
# mix alphabets, which no real word does.
_LOOKALIKES = str.maketrans(
    "аеорсухіјѕһԁԛԝӏАВЕКМНОРСТУХІЈЅαινορυχΑΒΕΖΗΙΚΜΝΟΡΤΥΧ",
    "aeopcyxijshdqwlABEKMHOPCTYXIJSaivopuxABEZHIKMNOPTYX",
)
_WORD = re.compile(r"[^\W\d_]+")
_LATIN = re.compile(r"[A-Za-z]")
_LOOKALIKE = re.compile(r"[\u0370-\u03ff\u0400-\u052f]")

_APOSTROPHES = "’‘ʼʹ`´′＇"
# A word broken by the end of a line. The last one is the invisible soft hyphen.
_HYPHENS = "-\u2010\u00ad"
_LINE_END = re.compile(rf"[{_HYPHENS}]\s*\n\s*(?=[^\W\d_])")

# Accents, and the optional vowel marks of Arabic and Hebrew. Not every mark:
# in Hindi or Thai they are letters like any other.
_ACCENTS = re.compile(
    r"[\u0300-\u036f\u0483-\u0487\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670"
    r"\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe00-\ufe0f\ufe20-\ufe2f]"
)


@dataclass
class Folded:
    """Plain letters, and the stretch of the original each stands for."""

    text: str = ""
    starts: list[int] = field(default_factory=list[int])
    ends: list[int] = field(default_factory=list[int])

    def span(self, start: int, end: int) -> tuple[int, int]:
        return self.starts[start], self.ends[end - 1]


def _is_invisible(ch: str) -> bool:
    return unicodedata.category(ch) in ("Cf", "Cc") or bool(_ACCENTS.match(ch))


def _plain(ch: str) -> str:
    if ch in _APOSTROPHES:
        return "'"
    if ch == "\u2212" or unicodedata.category(ch) == "Pd":
        return "-"
    if ch in _PLAIN:
        return _PLAIN[ch]
    return "".join(
        "-" if unicodedata.category(c) == "Pd" else c
        for c in unicodedata.normalize("NFKD", ch)
        if not _is_invisible(c)
    )


def fold(text: str) -> Folded:
    """Drop accents, invisible characters, look-alikes and line-end hyphens.

    Runs of white space become one space. Case is kept: use folded_case().
    """
    mixed = [
        m.span()
        for m in _WORD.finditer(text)
        if _LOOKALIKE.search(m.group()) and _LATIN.search(m.group())
    ]
    mixed_starts = [start for start, _ in mixed]

    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i = 0
    while i < len(text):
        ch = text[i]

        if ch in _HYPHENS and out and out[-1].isalpha():
            if broken := _LINE_END.match(text, i):
                i = broken.end()
                continue

        if ch.isspace():
            if out and out[-1] == " ":
                ends[-1] = i + 1
            else:
                out.append(" ")
                starts.append(i)
                ends.append(i + 1)
            i += 1
            continue

        if _is_invisible(ch):
            ch = ""
        elif ch > "\x7f":
            at = bisect_right(mixed_starts, i) - 1
            if at >= 0 and i < mixed[at][1]:
                ch = ch.translate(_LOOKALIKES)
            ch = _plain(ch)

        if not ch and ends:
            # Belongs to the character before it, so it is redacted with it
            ends[-1] = i + 1
        for c in ch:
            out.append(" " if c.isspace() else c)
            starts.append(i)
            ends.append(i + 1)
        i += 1
    return Folded("".join(out), starts, ends)


def folded_case(text: str) -> str:
    """Lower case, one letter for one letter, so that offsets still fit."""
    return "".join(low if len(low := c.lower()) == 1 else c for c in text)


# ── Looking a value up ──────────────────────────────────────────────


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    # Part of a longer word, or written like an ordinary word ("mark" for
    # "Mark"). It may be something else, so a person should look at it.
    uncertain: bool = False


def _is_cased(ch: str) -> bool:
    return ch.lower() != ch.upper()


def _one_word(a: str, b: str) -> bool:
    """Whether two neighbouring characters read as the same word or number.

    "nA" in "NameAnn" doesn't. Neither do scripts without capitals: many of
    them write no spaces, or attach short words to a name.
    """
    if a.isdigit() and b.isdigit():
        return True
    return _is_cased(a) and _is_cased(b) and not (a.islower() and b.isupper())


def _is_word_character(ch: str) -> bool:
    return ch.isalnum() or unicodedata.category(ch).startswith("M")


def _tokens(value: str) -> list[str]:
    return ["".join(run) for word, run in groupby(value, _is_word_character) if word]


def has_content(value: str) -> bool:
    """Whether a value has any letter or digit to look for."""
    return bool(_tokens(fold(value).text))


def find_mentions(text: Folded, value: str) -> Iterator[Match]:
    """Every place in the original text that holds value, however it is spelled."""
    folded_value = fold(value).text
    tokens = _tokens(folded_value)
    if not tokens:
        return
    size = sum(map(len, tokens))
    cased = any(map(_is_cased, folded_value))

    # "Ann Lee" may be run together as "annlee" or "Ann_Lee". A short value
    # needs something in between, or "A. B." would be in "about".
    gap = r"[\W_]{0,3}" if size >= 5 or not cased else r"[\W_]{1,3}"
    pattern = re.compile(gap.join(re.escape(folded_case(t)) for t in tokens))
    f = text.text
    lowered = folded_case(f)

    pos = 0
    while m := pattern.search(lowered, pos):
        start, pos = m.span()
        end = pos
        found = f[start:end]
        joined_left = start > 0 and _one_word(f[start - 1], f[start])
        joined_right = end < len(f) and _one_word(f[end - 1], f[end])

        if joined_left or joined_right:
            # "ann" is in "channel" and "planned". Names this short count only
            # when they are spelled as in the value.
            if size < 3 or (size < 4 and found != folded_value):
                continue
            # Take the whole word, so that no ending is left of a name
            while start > 0 and _one_word(f[start - 1], f[start]):
                start -= 1
            while end < len(f) and _one_word(f[end - 1], f[end]):
                end += 1
            pos = end
            yield Match(*text.span(start, end), uncertain=True)
            continue

        ordinary = len(tokens) == 1 and found.islower() and not folded_value.islower()
        yield Match(*text.span(start, end), uncertain=ordinary)
