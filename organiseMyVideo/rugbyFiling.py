"""File downloaded rugby matches into the rugby store (REQ-041).

A match is filed only when exactly one fixture fits its name (ADR-012). Every
move goes through :class:`FilesystemOperations`, which copies and verifies
between drives, and is recorded in a journal with its checksum.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from organiseMyProjects.logUtils import getLogger  # type: ignore

from .constants import VIDEO_EXTENSIONS, applicationStateDirectory
from .filesystemOperations import FilesystemOperations
from .rugbyFixtures import (
    LIONS_COMPETITION,
    LIONS_TEAM_KEYS,
    RugbyCompetition,
    RugbyFixture,
    rugbySeasonFolderYear,
    rugbyTeamDisplay,
    rugbyTeamKey,
)
from .rugbyNames import RugbyNameParse, rugbyNameParse

logger = getLogger()

DEFAULT_RUGBY_STORE = "/mnt/raid/Rugby"
RUGBY_JOURNAL_NAME = "rugbyFiling.jsonl"

# Item outcomes, in the order the summary reports them.
MOVE = "move"
HELD = "held"
DAMAGED = "damaged"
NOT_RUGBY = "notRugby"
DUPLICATE = "duplicate"
CONFLICT = "conflict"
FAILED = "failed"


@dataclass
class RugbyFilingItem:
    """One video found in the source and what will happen to it."""

    source: Path
    status: str = HELD
    reason: str = ""
    parsed: Optional[RugbyNameParse] = None
    fixture: Optional[RugbyFixture] = None
    destination: Optional[Path] = None
    candidates: list[RugbyFixture] = field(default_factory=list)


@dataclass
class RugbyFilingStats:
    """Counts reported at the end of a run."""

    moved: int = 0
    held: int = 0
    damaged: int = 0
    notRugby: int = 0
    duplicates: int = 0
    conflicts: int = 0
    failed: int = 0
    items: list[RugbyFilingItem] = field(default_factory=list)


def rugbyJournalPath() -> Path:
    """Return the append-only journal of rugby moves."""
    return applicationStateDirectory() / RUGBY_JOURNAL_NAME


def _fileSha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


## source folder


def rugbySourceValidate(source: Path, store: Path) -> bool:
    """Refuse a source inside the store or containing it.

    Returns True when *source* is the store itself, whose loose top-level files
    are read; False for a download folder, which is read with its subfolders.
    """
    source = Path(source).expanduser().resolve()
    store = Path(store).expanduser().resolve()
    if source == store:
        return True
    if source.is_relative_to(store):
        raise ValueError(
            f"source is inside the rugby store, whose files are already filed: {source}"
        )
    if store.is_relative_to(source):
        raise ValueError(f"source contains the rugby store: {source}")
    return False


def rugbySourceVideos(source: Path, store: Path) -> list[Path]:
    """Return the videos to consider, in a stable order."""
    isStore = rugbySourceValidate(source, store)
    source = Path(source)
    if isStore:
        paths = [path for path in source.iterdir() if path.is_file()]
    else:
        paths = [
            path
            for path in source.rglob("*")
            if path.is_file()
            and not any(part.startswith(".") for part in path.relative_to(source).parts)
        ]
    return sorted(path for path in paths if path.suffix.lower() in VIDEO_EXTENSIONS)


## matching


def _sideKey(name: str) -> str:
    key = rugbyTeamKey(name)
    return "lions" if key in LIONS_TEAM_KEYS else key


def rugbyFixtureCandidates(
    parsed: RugbyNameParse,
    fixtures: Iterable[RugbyFixture],
    competitions: dict[str, RugbyCompetition],
) -> list[RugbyFixture]:
    """Return the fixtures that fit a parsed name.

    The teams, and any date or year, must agree. A competition or round named
    in the download only narrows the list, because downloads mislabel them.
    """
    teams = {_sideKey(parsed.home), _sideKey(parsed.away)}
    found = [
        fixture
        for fixture in fixtures
        if {_sideKey(fixture.home), _sideKey(fixture.away)} == teams
    ]
    if parsed.played is not None:
        found = [fixture for fixture in found if fixture.played == parsed.played]
    if parsed.year is not None:
        found = [
            fixture
            for fixture in found
            if parsed.year
            in {
                fixture.played.year,
                rugbySeasonFolderYear(
                    fixture.played, competitions[fixture.competition]
                ),
            }
        ]
    for hint, attribute in (
        (parsed.competition, "competition"),
        (parsed.round, "round"),
    ):
        if hint is None:
            continue
        narrowed = [fixture for fixture in found if getattr(fixture, attribute) == hint]
        if narrowed:
            found = narrowed
    unique: dict[tuple, RugbyFixture] = {}
    for fixture in found:
        unique.setdefault(
            (fixture.played, _sideKey(fixture.home), _sideKey(fixture.away)), fixture
        )
    return list(unique.values())


## naming


def rugbyFileName(
    fixture: RugbyFixture,
    competition: RugbyCompetition,
    parsed: Optional[RugbyNameParse],
    suffix: str,
    teamNames: Optional[dict[str, str]] = None,
) -> str:
    """Return ``<yymmdd> <Home> v <Away>-<Label> <Round>`` plus *suffix*.

    Every `` - `` in the name becomes ``-`` (REQ-052).
    """
    home = rugbyTeamDisplay(fixture.home, teamNames)
    away = rugbyTeamDisplay(fixture.away, teamNames)
    if competition.key == LIONS_COMPETITION:
        opponent = away if _sideKey(fixture.home) == "lions" else home
        teamsText = opponent
    else:
        teamsText = f"{home} v {away}"
    label = competition.label
    if fixture.round and competition.numbered:
        label = f"{label} {fixture.round}"
    name = f"{fixture.played.strftime('%y%m%d')} {teamsText}-{label}"
    if parsed is not None and parsed.part:
        name += f" Part {parsed.part}"
    if parsed is not None and parsed.highlights:
        name += " Highlights"
    return name.replace("/", "-").replace(" - ", "-") + suffix


def rugbyDestination(
    fixture: RugbyFixture,
    competitions: dict[str, RugbyCompetition],
    store: Path,
    parsed: Optional[RugbyNameParse],
    suffix: str,
    teamNames: Optional[dict[str, str]] = None,
) -> Path:
    """Return ``<store>/<folder>/<season year>/<file name>``."""
    competition = competitions[fixture.competition]
    year = rugbySeasonFolderYear(fixture.played, competition)
    return (
        Path(store)
        / competition.folder
        / str(year)
        / rugbyFileName(fixture, competition, parsed, suffix, teamNames)
    )


## planning


def _knownTeamKeys(fixtures: Iterable[RugbyFixture]) -> set[str]:
    return {
        _sideKey(name) for fixture in fixtures for name in (fixture.home, fixture.away)
    }


def _probeProblem(path: Path) -> Optional[str]:
    from .movieReplace import movieFileFacts

    return movieFileFacts(path).probeError


def rugbyFilingPlan(
    source: Path,
    store: Path,
    fixtures: list[RugbyFixture],
    competitions: dict[str, RugbyCompetition],
    *,
    teamNames: Optional[dict[str, str]] = None,
    probe: Optional[Callable[[Path], Optional[str]]] = None,
) -> list[RugbyFilingItem]:
    """Return one planned item per source video."""
    probe = probe or _probeProblem
    knownTeams = _knownTeamKeys(fixtures)
    planned: set[Path] = set()
    items = []
    for path in rugbySourceVideos(source, store):
        item = RugbyFilingItem(path)
        items.append(item)
        parsed = rugbyNameParse(path.stem, competitions)
        item.parsed = parsed
        if parsed is None:
            item.status, item.reason = NOT_RUGBY, "no teams in the name"
            continue
        teamsKnown = {_sideKey(parsed.home), _sideKey(parsed.away)} <= knownTeams
        if not (parsed.release or parsed.rugbyWords or teamsKnown):
            item.status = NOT_RUGBY
            item.reason = "the name does not look like a rugby match"
            continue
        item.candidates = rugbyFixtureCandidates(parsed, fixtures, competitions)
        if len(item.candidates) != 1:
            item.status = HELD
            item.reason = (
                "no fixture fits the name"
                if not item.candidates
                else f"{len(item.candidates)} fixtures fit the name"
            )
            continue
        item.fixture = item.candidates[0]
        problem = probe(path)
        if problem is not None:
            item.status, item.reason = DAMAGED, f"cannot be played: {problem}"
            continue
        item.destination = rugbyDestination(
            item.fixture, competitions, store, parsed, path.suffix, teamNames
        )
        _destinationCheck(item, planned)
    return items


def _destinationCheck(item: RugbyFilingItem, planned: set[Path]) -> None:
    """Mark a duplicate or conflict; otherwise reserve the destination."""
    destination = item.destination
    assert destination is not None
    if destination in planned:
        item.status = CONFLICT
        item.reason = f"another file in this run is filed as {destination.name}"
        return
    existing = _filedAlready(destination)
    if existing is not None and existing.suffix.lower() == destination.suffix.lower():
        same = existing.stat().st_size == item.source.stat().st_size and _fileSha256(
            existing
        ) == _fileSha256(item.source)
        item.status = DUPLICATE if same else CONFLICT
        item.reason = (
            f"an identical copy is already filed: {existing}"
            if same
            else f"a different file is already filed: {existing}"
        )
        return
    if existing is not None:
        item.status = CONFLICT
        item.reason = f"this match is already filed as {existing.name}"
        return
    item.status = MOVE
    planned.add(destination)


def _filedAlready(destination: Path) -> Optional[Path]:
    """Return a filed copy of *destination*'s match, under any extension."""
    if destination.exists():
        return destination
    folder = destination.parent
    if not folder.is_dir():
        return None
    for existing in sorted(folder.iterdir()):
        if not existing.is_file():
            continue
        if existing.stem == destination.stem:
            return existing
    return None


## running


def _evidenceLines(item: RugbyFilingItem) -> list[str]:
    lines = [f"source: {item.source}"]
    if item.destination is not None:
        lines.append(f"destination: {item.destination}")
    if item.fixture is not None:
        lines.append(f"evidence: {item.fixture.describe()}")
    for candidate in item.candidates if item.fixture is None else ():
        lines.append(f"candidate: {candidate.describe()}")
    if item.reason:
        lines.append(f"reason: {item.reason}")
    return lines


def _appendJournal(
    journal: Path, record: dict, writeText: Callable[[Path, str], None]
) -> None:
    existing = journal.read_text(encoding="utf-8") if journal.exists() else ""
    entry = {
        "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **record,
    }
    writeText(journal, existing + json.dumps(entry, sort_keys=True) + "\n")


def rugbyFilingRun(
    source: Path,
    store: Path,
    fixtures: list[RugbyFixture],
    competitions: dict[str, RugbyCompetition],
    *,
    dryRun: bool = True,
    teamNames: Optional[dict[str, str]] = None,
    filesystem: Optional[FilesystemOperations] = None,
    probe: Optional[Callable[[Path], Optional[str]]] = None,
    journalPath: Optional[Path] = None,
) -> RugbyFilingStats:
    """Plan and, unless *dryRun*, move every source video that fits one fixture."""
    filesystem = filesystem or FilesystemOperations(dryRun=dryRun)
    stateFilesystem = FilesystemOperations(dryRun=False)
    journal = Path(journalPath) if journalPath is not None else rugbyJournalPath()
    items = rugbyFilingPlan(
        source, store, fixtures, competitions, teamNames=teamNames, probe=probe
    )
    stats = RugbyFilingStats(items=items)
    for item in items:
        lines = _evidenceLines(item)
        if item.status == NOT_RUGBY:
            stats.notRugby += 1
            logger.info(f"not rugby, left in place: {item.source.name}")
        elif item.status == HELD:
            stats.held += 1
            logger.warning("\n".join(["rugby match held for review", *lines]))
        elif item.status == DAMAGED:
            stats.damaged += 1
            logger.warning("\n".join(["damaged rugby download left in place", *lines]))
        elif item.status == DUPLICATE:
            stats.duplicates += 1
            logger.warning("\n".join(["rugby match already filed", *lines]))
        elif item.status == CONFLICT:
            stats.conflicts += 1
            logger.warning("\n".join(["rugby filing conflict", *lines]))
        else:
            _itemMove(item, lines, filesystem, stateFilesystem, journal, stats)
    return stats


def _itemMove(
    item: RugbyFilingItem,
    lines: list[str],
    filesystem: FilesystemOperations,
    stateFilesystem: FilesystemOperations,
    journal: Path,
    stats: RugbyFilingStats,
) -> None:
    assert item.destination is not None
    heading = "planned rugby filing" if filesystem.dryRun else "filing rugby match"
    logger.action("\n".join([heading, *lines]))
    if filesystem.dryRun:
        stats.moved += 1
        return
    try:
        checksum = _fileSha256(item.source)
        filesystem.move(item.source, item.destination)
    except Exception as error:  # noqa: BLE001 - reported and counted
        item.status, item.reason = FAILED, str(error)
        stats.failed += 1
        logger.error(f"rugby move failed for {item.source}: {error}")
        return
    stateFilesystem.createDirectory(journal.parent, stateKind="application-state")
    _appendJournal(
        journal,
        {
            "source": str(item.source),
            "destination": str(item.destination),
            "sha256": checksum,
            "fixture": item.fixture.describe() if item.fixture else "",
        },
        lambda path, text: stateFilesystem.writeText(path, text),
    )
    item.status = "moved"
    stats.moved += 1
    logger.done(f"filed {item.destination.name}")
