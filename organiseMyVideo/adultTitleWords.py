"""Substitute configured words in adult titles as scenes are filed (REQ-047).

Name cleaning is pure so it can be tested without a filesystem.
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, Union

# The word list lives in the adult destination.
ADULT_TITLE_WORDS_FILE = "adultTitleWords.json"
_WORD_EDGE = r"A-Za-z0-9'"
_UNSAFE_SEPARATORS = re.compile(r"[\\/:|]")
_UNSAFE_REMOVED = re.compile(r'[?*<>"]')

# Either {"word": "replacement"} ("" removes the word) or a plain list of
# words to remove.
TitleWords = Union[Mapping[str, str], Iterable[str]]


## naming


def adultTitleClean(text: str, titleWords: TitleWords) -> str:
    """Substitute whole configured words and phrases, then tidy what is left."""
    for phrase, replacement in adultWordsNormalise(titleWords):
        # Words in a phrase may be joined by spaces, dots, hyphens or underscores.
        joined = r"[\s._-]+".join(re.escape(word) for word in phrase.split())
        pattern = rf"(?<![{_WORD_EDGE}]){joined}(?![{_WORD_EDGE}])"
        # A removed word leaves a space so the tidy step can close the gap; a
        # substituted word takes the case of the word it replaces.
        text = re.sub(
            pattern,
            lambda match: _adultCaseMatch(match.group(0), replacement) or " ",
            text,
            flags=re.IGNORECASE,
        )
    return _adultTidyText(text)


def adultWordsNormalise(titleWords: TitleWords) -> list[tuple[str, str]]:
    """Return distinct (phrase, replacement) pairs, longest phrase first.

    A mapping gives each phrase its replacement; a plain list removes every
    phrase. Replacements are made filesystem-safe.
    """
    pairs = (
        titleWords.items()
        if isinstance(titleWords, Mapping)
        else ((phrase, "") for phrase in titleWords)
    )
    seen: dict[str, tuple[str, str]] = {}
    for phrase, replacement in pairs:
        if not isinstance(phrase, str) or not phrase.split():
            continue
        replacement = replacement if isinstance(replacement, str) else ""
        replacement = _UNSAFE_REMOVED.sub("", _UNSAFE_SEPARATORS.sub(" ", replacement))
        replacement = " ".join(replacement.split())
        seen.setdefault(
            phrase.casefold().strip(), (" ".join(phrase.split()), replacement)
        )
    return sorted(seen.values(), key=lambda pair: len(pair[0]), reverse=True)


## utilities


def _adultCaseMatch(original: str, replacement: str) -> str:
    """Return *replacement* in the case style of *original*."""
    if len(original) > 1 and original.isupper():
        return replacement.upper()
    if original.islower():
        return replacement.lower()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _adultTidyText(text: str) -> str:
    """Collapse the gaps, stray hyphens and empty brackets removal leaves."""
    # A hyphen left touching a space was half of a compound word; " - " is not.
    text = re.sub(r"(^|\s)-+(?=[^\s-])", r"\1", text)
    text = re.sub(r"(?<=[^\s-])-+(?=\s|$)", "", text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", text)
    text = re.sub(r"\s*,(\s*,)+", ",", text)
    text = re.sub(r"\s+", " ", text)
    segments = [part.strip(" ,.") for part in text.split(" - ")]
    return " - ".join(part for part in segments if part)
