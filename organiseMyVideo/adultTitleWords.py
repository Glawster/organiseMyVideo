"""Substitute configured words in adult titles and tidy the destination (REQ-047).

Name cleaning is pure so it can be tested without a filesystem. The tidy pass
renames existing destination entries through :class:`FilesystemOperations`.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Optional, Union

from organiseMyProjects.logUtils import getLogger  # type: ignore

from .constants import VIDEO_EXTENSIONS
from .filesystemOperations import FilesystemOperations

logger = getLogger()

# Extensions peeled off before cleaning, so "Name.mp4.jpg" keeps both.
_NAME_SUFFIXES = VIDEO_EXTENSIONS | {
    ".jpg",
    ".jpeg",
    ".png",
    ".nfo",
    ".srt",
    ".xml",
    ".txt",
}
# The word list lives in the destination; tidy must never rename it.
ADULT_TITLE_WORDS_FILE = "adultTitleWords.json"
_CONVENTION_DATE = re.compile(r"^\d{6}$")
_WORD_EDGE = r"A-Za-z0-9'"
_UNSAFE_SEPARATORS = re.compile(r"[\\/:|]")
_UNSAFE_REMOVED = re.compile(r'[?*<>"]')

# Either {"word": "replacement"} ("" removes the word) or a plain list of
# words to remove.
TitleWords = Union[Mapping[str, str], Iterable[str]]


@dataclass
class AdultTidyItem:
    """One destination entry whose name changes, or cannot."""

    source: Path
    destination: Optional[Path]
    status: str = "rename"
    reason: str = ""


@dataclass
class AdultTidyStats:
    """Counts reported at the end of a tidy run."""

    renamed: int = 0
    conflicts: int = 0
    emptied: int = 0
    errors: int = 0
    items: list[AdultTidyItem] = field(default_factory=list)


## workflow


def adultTidyRun(
    root: Path,
    titleWords: TitleWords,
    *,
    dryRun: bool = True,
    filesystem: Optional[FilesystemOperations] = None,
) -> AdultTidyStats:
    """Plan and, unless *dryRun*, rename every destination entry that changes."""
    filesystem = filesystem or FilesystemOperations(dryRun=dryRun)
    items = adultTidyPlan(Path(root), titleWords)
    stats = AdultTidyStats(items=items)
    # The plan is deepest-first, so a folder is renamed after its contents and
    # every planned path is still valid when its turn comes.
    for item in items:
        if item.status == "emptied":
            stats.emptied += 1
            logger.warning("name would be empty, left as is: %s", item.source)
        elif item.status == "conflict":
            stats.conflicts += 1
            logger.warning("conflict, left as is: %s (%s)", item.source, item.reason)
        else:
            _adultTidyRename(item, filesystem, stats)
    return stats


def adultTidyPlan(root: Path, titleWords: TitleWords) -> list[AdultTidyItem]:
    """Return renames for entries below *root*, deepest first."""
    # Normalise once; the plan reuses the result as a {phrase: replacement} map.
    words = dict(adultWordsNormalise(titleWords))
    if not words:
        return []
    items: list[AdultTidyItem] = []
    planned: set[Path] = set()
    for folder, dirNames, fileNames in os.walk(root, topdown=False):
        current = Path(folder)
        if _adultHidden(current, root):
            continue
        for name in sorted(fileNames) + sorted(dirNames):
            if name.startswith(".") or (
                current == Path(root) and name == ADULT_TITLE_WORDS_FILE
            ):
                continue
            item = _adultTidyItem(current / name, words, planned)
            if item is not None:
                items.append(item)
    return items


## naming


def adultNameClean(name: str, titleWords: TitleWords) -> Optional[str]:
    """Return *name* with configured words substituted, or ``None`` if empty.

    Extensions such as ``.mp4.jpg`` are kept. In a ``Studio - yymmdd -
    Performers - Title`` name only the title is cleaned.
    """
    base, suffix = _adultSplitSuffix(name)
    parts = base.split(" - ")
    if len(parts) >= 3 and _CONVENTION_DATE.match(parts[1]):
        title = adultTitleClean(" - ".join(parts[3:]), titleWords)
        cleaned = " - ".join([*parts[:3], title] if title else parts[:3])
    else:
        cleaned = adultTitleClean(base, titleWords)
    return cleaned + suffix if cleaned else None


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


def _adultHidden(path: Path, root: Path) -> bool:
    """Return True when *path* lies in a hidden folder below *root*."""
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def _adultSplitSuffix(name: str) -> tuple[str, str]:
    """Split known media and companion extensions from the end of *name*."""
    base, suffix = name, ""
    while True:
        extension = os.path.splitext(base)[1]
        if not extension or extension.lower() not in _NAME_SUFFIXES:
            return base, suffix
        base, suffix = base[: -len(extension)], extension + suffix


def _adultTidyItem(
    path: Path, words: Mapping[str, str], planned: set[Path]
) -> Optional[AdultTidyItem]:
    """Return the planned rename for *path*, or ``None`` when it is unchanged."""
    cleaned = adultNameClean(path.name, words)
    if cleaned is None:
        return AdultTidyItem(path, None, "emptied")
    if cleaned == path.name:
        return None
    target = path.with_name(cleaned)
    if target.exists():
        return AdultTidyItem(path, target, "conflict", "name already exists")
    if target in planned:
        return AdultTidyItem(path, target, "conflict", "another entry takes it")
    planned.add(target)
    return AdultTidyItem(path, target)


def _adultTidyRename(
    item: AdultTidyItem, filesystem: FilesystemOperations, stats: AdultTidyStats
) -> None:
    """Rename one entry and record any failure."""
    assert item.destination is not None
    logger.action(f"renaming {item.source} → {item.destination.name}")
    try:
        filesystem.rename(item.source, item.destination)
    except Exception as error:  # noqa: BLE001 - reported and counted
        item.status, item.reason = "error", str(error)
        stats.errors += 1
        logger.error("rename failed for %s: %s", item.source, error)
        return
    stats.renamed += 1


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
