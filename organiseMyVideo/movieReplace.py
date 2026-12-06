"""Replace a library movie's feature file with a newly staged copy (REQ-044).

A replacement is offered only for a possible duplicate feature file in a movie
folder matched by title and year. An interactive run asks before each one; an
unattended (``--auto``) run replaces only when ``--replace`` was given.

The old file is never deleted. The new file is first moved into the movie folder
under a hidden name, the old file is quarantined on its own store, and the new
file is then renamed to the canonical name. Each step is journalled so that the
old file can be put back.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from organiseMyProjects.logUtils import getLogger  # type: ignore

from .constants import applicationStateDirectory

logger = getLogger()

REPLACEMENT_JOURNAL_NAME = "movieReplacements.jsonl"
SUBTITLE_EXTENSIONS = frozenset({".srt", ".sub", ".idx", ".ass", ".ssa", ".vtt"})


@dataclass(frozen=True)
class MovieFileFacts:
    """What a probe and the filesystem say about one feature file."""

    path: Path
    sizeBytes: int
    durationMinutes: Optional[float]
    width: Optional[int]
    height: Optional[int]
    probeError: Optional[str] = None

    def describe(self) -> str:
        """Return size, duration and resolution as one line."""
        parts = [f"{self.sizeBytes / 1_000_000_000:.2f} GB"]
        if self.durationMinutes is not None:
            parts.append(f"{self.durationMinutes:.0f} min")
        else:
            parts.append("duration unknown")
        if self.width and self.height:
            parts.append(f"{self.width}x{self.height}")
        else:
            parts.append("resolution unknown")
        return ", ".join(parts)


def movieFileFacts(path: Path) -> MovieFileFacts:
    """Probe *path* and return its size, duration and resolution."""
    from organiseMediaStudio.video.errors import VideoProcessingError
    from organiseMediaStudio.video.probe import videoProbe

    sizeBytes = path.stat().st_size
    try:
        probe = videoProbe(path)
    except (OSError, VideoProcessingError) as error:
        return MovieFileFacts(path, sizeBytes, None, None, None, str(error))
    durationMinutes = None
    if probe.durationSeconds is not None and probe.durationSeconds > 0:
        durationMinutes = probe.durationSeconds / 60.0
    probeError = None if durationMinutes is not None else "no usable duration"
    return MovieFileFacts(
        path, sizeBytes, durationMinutes, probe.width, probe.height, probeError
    )


def fileSha256(path: Path) -> str:
    """Return the SHA-256 of *path*, read in 1 MiB chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def replacementJournalPath() -> Path:
    """Return the append-only journal of movie replacements."""
    return applicationStateDirectory() / REPLACEMENT_JOURNAL_NAME


def readReplacementJournal(path: Optional[Path] = None) -> list[dict]:
    """Return every journal record, oldest first."""
    journal = Path(path) if path is not None else replacementJournalPath()
    if not journal.exists():
        return []
    return [
        json.loads(line)
        for line in journal.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class MovieReplaceMixin:
    """Offer and perform movie feature-file replacements."""

    #: Set from ``media organise --replace``: replace without asking in --auto runs.
    replaceMode: bool = False

    def _replaceStatsGet(self) -> dict[str, int]:
        """Return this run's replacement counts, creating them on first use."""
        return self.__dict__.setdefault(
            "replaceStats",
            {"replaced": 0, "declined": 0, "refused": 0, "failed": 0},
        )

    def _movieOldSubtitles(self, existingFile: Path) -> list[Path]:
        """Return subtitles named after *existingFile*, which stay in place."""
        prefix = existingFile.stem + "."
        try:
            siblings = sorted(existingFile.parent.iterdir())
        except OSError:
            return []
        return [
            sibling
            for sibling in siblings
            if sibling.is_file()
            and sibling.suffix.casefold() in SUBTITLE_EXTENSIONS
            and (sibling.stem == existingFile.stem or sibling.name.startswith(prefix))
        ]

    def _movieReplacementRefusal(
        self,
        existingFile: Path,
        movieInfo: dict,
        newFacts: MovieFileFacts,
        oldFacts: MovieFileFacts,
    ) -> Optional[str]:
        """Return why the replacement must not happen, or None."""
        from .movieIdentity import (
            MOVIE_IDENTITY_CONFLICT,
            movieFeatureLengthShort,
            movieIdentityClassify,
        )

        hints = self._readMovieMcmHints(existingFile)
        if hints and hints.get("title"):
            decision = movieIdentityClassify(
                hints.get("title"),
                hints.get("year"),
                movieInfo.get("title"),
                movieInfo.get("year"),
            )
            if decision.kind == MOVIE_IDENTITY_CONFLICT:
                return (
                    "identity conflict: movie.xml names "
                    f"{hints.get('title')} ({hints.get('year')})"
                )
        if newFacts.probeError is not None:
            return f"new file cannot be probed: {newFacts.probeError}"
        if oldFacts.durationMinutes is not None and movieFeatureLengthShort(
            oldFacts.durationMinutes, newFacts.durationMinutes
        ):
            return (
                "new file is materially shorter than the existing file "
                f"({newFacts.durationMinutes:.0f} min against "
                f"{oldFacts.durationMinutes:.0f} min)"
            )
        return None

    def _offerMovieReplacement(
        self,
        sourceFile: Path,
        existingFile: Path,
        destFile: Path,
        movieInfo: dict,
        *,
        interactive: bool,
    ) -> bool:
        """Offer to replace *existingFile* with *sourceFile*; True when replaced.

        *destFile* is the canonical path for the new file. It differs from
        *existingFile* only when the two copies have different extensions.
        """
        if not interactive and not self.replaceMode:
            return False
        stats = self._replaceStatsGet()
        newFacts = movieFileFacts(sourceFile)
        oldFacts = movieFileFacts(existingFile)
        plan = [
            f"new:      {sourceFile}",
            f"          {newFacts.describe()}",
            f"existing: {existingFile}",
            f"          {oldFacts.describe()}",
        ]
        if destFile != existingFile:
            plan.append(f"new name: {destFile}")
        subtitles = self._movieOldSubtitles(existingFile)
        for subtitle in subtitles:
            plan.append(f"subtitle kept, may be out of sync: {subtitle.name}")

        refusal = self._movieReplacementRefusal(
            existingFile, movieInfo, newFacts, oldFacts
        )
        if refusal is not None:
            logger.warning(
                "%s", "\n".join(["movie replacement refused", *plan, refusal])
            )
            self._recordSummaryInvestigation(
                "movie replacement refused", *plan, refusal
            )
            stats["refused"] += 1
            return False

        if self.dryRun:
            question = "asks before replacing" if interactive else "replaces"
            heading = f"planned movie replacement ({question} with --confirm)"
            logger.action("\n".join([heading, *plan]))
            self._recordSummaryTransfer(sourceFile, destFile)
            # A dry run counts planned work, as "Movies moved" does.
            stats["replaced"] += 1
            return True

        logger.action("\n".join(["movie replacement", *plan]))
        if interactive:
            answer = self._readMenuChoice(
                "  Replace existing? [y/N] ",
                validChoices={"y", "n"},
                defaultChoice="n",
            )
            if answer.strip().casefold() not in {"y", "yes"}:
                logger.info(f"keeping existing file: {existingFile}")
                stats["declined"] += 1
                return False

        try:
            self._replaceMovieFile(sourceFile, existingFile, destFile)
        except Exception as error:
            logger.error(f"movie replacement failed: {error}")
            self._recordSummaryInvestigation(
                "movie replacement failed", *plan, str(error)
            )
            stats["failed"] += 1
            return False
        for subtitle in subtitles:
            logger.warning(
                "subtitle kept, may be out of sync with the new file: %s", subtitle
            )
        self._recordSummaryTransfer(sourceFile, destFile)
        stats["replaced"] += 1
        logger.done("movie replaced")
        return True

    def _replaceMovieFile(
        self, sourceFile: Path, existingFile: Path, destFile: Path
    ) -> None:
        """Move *sourceFile* in, quarantine *existingFile*, publish at *destFile*.

        On failure, completed steps are undone so the existing file is back at
        its path and the new file is back in the source.
        """
        movieDir = existingFile.parent
        storeRoot = movieDir.parent
        staged = movieDir / f".{destFile.name}.omv-replacing"
        record = {
            "source": str(sourceFile),
            "destination": str(destFile),
            "existing": str(existingFile),
        }

        self._moveFileWithProgress(sourceFile, staged)
        quarantined: Optional[Path] = None
        try:
            record["newSha256"] = fileSha256(staged)
            record["existingSha256"] = fileSha256(existingFile)
            quarantined = self.filesystem.quarantine(existingFile, sourceRoot=storeRoot)
            record["quarantined"] = str(quarantined)
            self._appendReplacementJournal({**record, "state": "started"})
            self.filesystem.rename(staged, destFile)
        except BaseException:
            if quarantined is not None and quarantined.exists():
                self.filesystem.move(quarantined, existingFile)
            if staged.exists():
                self.filesystem.move(staged, sourceFile)
            if quarantined is not None:
                self._appendReplacementJournal({**record, "state": "undone"})
            raise
        self._appendReplacementJournal({**record, "state": "completed"})

    def _appendReplacementJournal(self, record: dict) -> None:
        """Append one record to the replacement journal."""
        journal = replacementJournalPath()
        existing = journal.read_text(encoding="utf-8") if journal.exists() else ""
        entry = {
            "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            **record,
        }
        self.stateFilesystem.createDirectory(
            journal.parent, stateKind="application-state"
        )
        self.stateFilesystem.writeText(
            journal, existing + json.dumps(entry, sort_keys=True) + "\n"
        )
