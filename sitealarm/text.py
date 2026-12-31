"""Text helpers. Everything that comes from a job site goes through clean() before
it is shown or logged, and through words() before it is matched."""

from __future__ import annotations

import re
import unicodedata

_APOSTROPHES = dict.fromkeys(map(ord, "'\u2018\u2019\u02bc\u0060\u00b4"), None)
_APOSTROPHES.update(dict.fromkeys(map(ord, "\u2122\u2120"), " "))    # trademark signs would become "tm"
_LEGAL_SUFFIXES = {"llp", "llc", "inc", "incorporated", "ltd", "limited", "corp",
                   "corporation", "plc", "lp", "pllc"}


def clean(value, limit: int = 300) -> str:
    """One safe line: no control, format, or private characters, no line breaks."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    kept = []
    for char in text:
        category = unicodedata.category(char)
        if char.isspace():
            kept.append(" ")
        elif category[0] != "C":
            kept.append(char)
    text = " ".join("".join(kept).split())
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + "\u2026"
    return text


def tokens(value) -> list[str]:
    """Words without accents or punctuation, case kept, "&" read as "and"."""
    text = str(value or "").replace("&", " and ").translate(_APOSTROPHES)
    kept = []
    for char in unicodedata.normalize("NFKD", text):
        if not unicodedata.combining(char):
            kept.append(char if char.isalnum() else " ")
    return "".join(kept).split()


def words(value) -> str:
    """Whole words for matching, in lowercase. Padded with spaces, so has_phrase()
    can match whole words only."""
    return " " + " ".join(tokens(value)).casefold() + " "


def has_phrase(padded: str, phrase: str) -> bool:
    wanted = words(phrase)
    return bool(wanted.strip()) and wanted in padded


def first_phrase(padded: str, phrases) -> str:
    """The first listed phrase found, or ''."""
    for phrase in phrases:
        if has_phrase(padded, phrase):
            return phrase
    return ""


def company_key(value) -> str:
    parts = words(value).split()
    while len(parts) > 1 and parts[-1] in _LEGAL_SUFFIXES:
        parts.pop()
    return " ".join(parts)


def unslug(value: str) -> str:
    """'Lead-Garden-Designer' -> 'Lead Garden Designer'."""
    return clean(re.sub(r"[-_+\s]+", " ", value))
