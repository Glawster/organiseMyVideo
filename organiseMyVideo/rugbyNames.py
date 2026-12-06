"""Parse downloaded rugby match names (REQ-041).

Two forms are understood: ``RU.<year>.`` release names, and the free-form names
of saved web videos such as
``14 FULL MATCH Exeter Chiefs v Gloucester Hartpury 01 11 25 - You.mp4``.
Parsing is pure; the fixtures decide what a name means.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from .rugbyFixtures import (
    RugbyCompetition,
    rugbyCompetitionFind,
    rugbyCompetitionNames,
    rugbyRoundNormalise,
)

_RELEASE = re.compile(r"^RU[ ._-]+(?P<year>(?:19|20)\d\d)[ ._-]+(?P<rest>.+)$", re.I)
_VERSUS = re.compile(r"^(?:v|vs|versus)$", re.I)
_QUALITY = re.compile(
    r"^(?:\d{3,4}p(?:\d{2})?|4k|uhd|web|web-?dl|webrip|hdtv|hevc|aac\d*|"
    r"h|x26[45]|26[45]|h26[45]|265-\w+|264-\w+|stan|proper|repack|"
    r"dd5|ddp5|ac3|1-\w+)$",
    re.I,
)
_ROUND_TAG = re.compile(r"^(?:(?:r|w|rd|round)\d{1,2}|qf|sf|final)$", re.I)
_FREE_VERSUS = re.compile(r"\s+(?:v|vs|versus)\.?\s+", re.I)
_DATE_DMY = re.compile(r"(?<!\d)(\d{1,2})[ ./-](\d{1,2})[ ./-](\d{4}|\d{2})(?!\d)")
_DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_PART = re.compile(
    r"\b(?:part|pt)[ ._-]?(\d)\b|\b(1st|2nd|first|second)[ ._-]half\b", re.I
)
_HIGHLIGHTS = re.compile(r"\bhighlights?\b", re.I)
_FREE_NOISE = re.compile(
    r"\bfull[ ._-]*match(?:[ ._-]*replay)?\b|\breplay\b|\brugby[ ._-]*union\b|"
    r"\s-\s*you(?:tube)?\b.*$|\bmatch\s+highlights\b",
    re.I,
)
_FREE_ROUND = re.compile(
    r"\b(?:round[ ._-]?\d{1,2}|r\d{1,2}|quarter[ ._-]?finals?|semi[ ._-]?finals?|"
    r"qf|sf|final|test[ ._-]?\d)\b",
    re.I,
)
_RUGBY_WORDS = re.compile(r"\bfull[ ._-]*match\b|\brugby\b|\bhighlights?\b", re.I)


@dataclass(frozen=True)
class RugbyNameParse:
    """What a downloaded name says about a match."""

    home: str
    away: str
    played: Optional[date] = None
    year: Optional[int] = None
    competition: Optional[str] = None
    round: Optional[str] = None
    part: Optional[int] = None
    highlights: bool = False
    release: bool = False  # an RU.<year>. release name
    rugbyWords: bool = False  # the name itself mentions rugby or a competition


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("_", " ")).strip(" -.,")


def _partOf(text: str) -> Optional[int]:
    match = _PART.search(text)
    if not match:
        return None
    if match.group(1):
        return int(match.group(1))
    return 1 if match.group(2).casefold() in {"1st", "first"} else 2


def _competitionPrefix(
    words: list[str], competitions: dict[str, RugbyCompetition]
) -> tuple[Optional[RugbyCompetition], list[str]]:
    """Split leading competition words from *words*."""
    for size in range(len(words) - 1, 0, -1):
        competition = rugbyCompetitionFind(" ".join(words[:size]), competitions)
        if competition is not None:
            return competition, words[size:]
    return None, words


def _releaseParse(
    stem: str, competitions: dict[str, RugbyCompetition]
) -> Optional[RugbyNameParse]:
    match = _RELEASE.match(stem)
    if not match:
        return None
    words = [word for word in re.split(r"[ .]+", match.group("rest")) if word]
    versus = next((i for i, word in enumerate(words) if _VERSUS.match(word)), None)
    if versus is None or versus == 0:
        return None
    before, after = words[:versus], words[versus + 1 :]

    roundText = None
    tagIndex = next(
        (i for i in range(len(before) - 1, -1, -1) if _ROUND_TAG.match(before[i])),
        None,
    )
    if tagIndex is not None:
        roundText = before[tagIndex]
        competitionWords, homeWords = before[:tagIndex], before[tagIndex + 1 :]
        competition = rugbyCompetitionFind(" ".join(competitionWords), competitions)
    else:
        competition, homeWords = _competitionPrefix(before, competitions)

    awayWords: list[str] = []
    tail: list[str] = []
    for index, word in enumerate(after):
        if _QUALITY.match(word) or word.casefold() in {
            "test",
            "highlights",
            "part",
            "pt",
        }:
            tail = after[index:]
            break
        awayWords.append(word)
    tailText = " ".join(tail)
    if roundText is None:
        testMatch = re.search(r"\btest[ .]?(\d)\b", tailText, re.I)
        if testMatch:
            roundText = f"Test {testMatch.group(1)}"
    if not homeWords or not awayWords:
        return None
    return RugbyNameParse(
        home=" ".join(homeWords),
        away=" ".join(awayWords),
        year=int(match.group("year")),
        competition=competition.key if competition else None,
        round=rugbyRoundNormalise(roundText),
        part=_partOf(tailText),
        highlights=bool(_HIGHLIGHTS.search(tailText)),
        release=True,
        rugbyWords=True,
    )


def _freeDate(text: str) -> tuple[Optional[date], str]:
    for pattern, order in ((_DATE_ISO, "ymd"), (_DATE_DMY, "dmy")):
        match = pattern.search(text)
        if not match:
            continue
        first, second, third = (int(group) for group in match.groups())
        if order == "ymd":
            year, month, day = first, second, third
        else:
            day, month, year = first, second, third
            if year < 100:
                year += 2000
        try:
            played = date(year, month, day)
        except ValueError:
            continue
        return played, text[: match.start()] + " " + text[match.end() :]
    return None, text


def _freeParse(
    stem: str, competitions: dict[str, RugbyCompetition]
) -> Optional[RugbyNameParse]:
    text = stem.replace("_", " ")
    rugbyWords = bool(_RUGBY_WORDS.search(text))
    highlights = bool(_HIGHLIGHTS.search(text))
    part = _partOf(text)
    text = _PART.sub(" ", text)
    text = _FREE_NOISE.sub(" ", text)
    text = _HIGHLIGHTS.sub(" ", text)
    played, text = _freeDate(text)
    text = re.sub(r"^\s*\d+\s+", "", text)  # a leading download counter

    competition = None
    for name, candidate in rugbyCompetitionNames(competitions):
        pattern = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I)
        if pattern.search(text):
            competition = candidate
            rugbyWords = True
            remaining = pattern.sub(" ", text)
            # "British and Irish Lions" names a team as well as a tour, so keep
            # the words when removing them would leave a side empty.
            if all(_tidy(side) for side in _FREE_VERSUS.split(remaining, maxsplit=1)):
                text = remaining
            break

    roundText = None
    roundMatch = _FREE_ROUND.search(text)
    if roundMatch:
        roundText = roundMatch.group(0)
        text = text[: roundMatch.start()] + " " + text[roundMatch.end() :]

    sides = _FREE_VERSUS.split(text, maxsplit=1)
    if len(sides) != 2:
        return None
    home = _tidy(re.sub(r"(?:\s+\d+)+\s*$", "", sides[0]))
    away = _tidy(re.sub(r"(?:\s+\d+)+\s*$", "", _tidy(sides[1])))
    if not home or not away:
        return None
    return RugbyNameParse(
        home=home,
        away=away,
        played=played,
        competition=competition.key if competition else None,
        round=rugbyRoundNormalise(roundText),
        part=part,
        highlights=highlights,
        rugbyWords=rugbyWords,
    )


def rugbyNameParse(
    stem: str, competitions: dict[str, RugbyCompetition]
) -> Optional[RugbyNameParse]:
    """Parse a video's name without its extension, or return None."""
    return _releaseParse(stem, competitions) or _freeParse(stem, competitions)
