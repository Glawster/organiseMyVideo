"""Tests for replacing an existing movie file (REQ-044)."""

import hashlib
import json
import logging
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import organiseMyVideo.__main__ as applicationMain
from organiseMyVideo import VideoOrganizer
from organiseMyVideo import movieReplace
from organiseMyVideo.movieReplace import (
    MovieFileFacts,
    readReplacementJournal,
    replacementJournalPath,
)

QUARANTINE = ".organiseMyVideo-quarantine"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def library(tmp_path: Path) -> dict:
    """A staging folder and two movie stores, the second holding 28 Days Later."""
    sourceDir = tmp_path / "toFile"
    storeA = tmp_path / "movies"
    storeB = tmp_path / "raid"
    for folder in (sourceDir, storeA, storeB):
        folder.mkdir()
    movieDir = storeB / "28 Days Later (2002)"
    movieDir.mkdir()
    existing = movieDir / "28 Days Later (2002).mkv"
    existing.write_bytes(b"old" * 100)
    (movieDir / "movie.xml").write_text(
        "<Title><LocalTitle>28 Days Later</LocalTitle>"
        "<ProductionYear>2002</ProductionYear></Title>",
        encoding="utf-8",
    )
    (movieDir / "folder.jpg").write_bytes(b"art")
    staged = sourceDir / "28.Days.Later.2002.2160p.UHD.BluRay.x265.mkv"
    staged.write_bytes(b"new4k" * 400)
    return {
        "source": sourceDir,
        "stores": [storeA, storeB],
        "movieDir": movieDir,
        "existing": existing,
        "staged": staged,
    }


@pytest.fixture
def facts(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Stub the probe: durations and resolutions keyed by file-name fragment."""
    table: dict[str, tuple] = {
        "2160p": (113.0, 3840, 2160, None),
        "28 Days Later (2002)": (113.0, 1920, 1080, None),
    }

    def stub(path: Path) -> MovieFileFacts:
        for fragment, (minutes, width, height, error) in table.items():
            if fragment in path.name:
                return MovieFileFacts(
                    path, path.stat().st_size, minutes, width, height, error
                )
        return MovieFileFacts(path, path.stat().st_size, None, None, None, "no stub")

    monkeypatch.setattr(movieReplace, "movieFileFacts", stub)
    return table


def _organizer(library: dict, *, dryRun: bool, replace: bool) -> VideoOrganizer:
    organizer = VideoOrganizer(sourceDir=str(library["source"]), dryRun=dryRun)
    organizer.replaceMode = replace
    return organizer


def _file(
    organizer: VideoOrganizer, library: dict, *, interactive: bool = False
) -> bool:
    movieInfo = {
        "title": "28 Days Later",
        "year": "2002",
        "extension": ".mkv",
        "type": "movie",
    }
    with (
        patch.object(organizer, "_enrichMovieMetadata", return_value=None),
        patch.object(
            organizer,
            "promptUserConfirmation",
            return_value={"name": "28 Days Later (2002)", "type": "movie"},
        ),
    ):
        return organizer.moveMovie(
            library["staged"], movieInfo, library["stores"], interactive=interactive
        )


# --- AC1 and AC2: existing folder matching ----------------------------------


@pytest.mark.parametrize(
    ("folderName", "title", "year"),
    [
        ("Insidious - The Last Key (2018)", "Insidious The Last Key", "2018"),
        ("Runner, The (2026)", "The Runner", "2026"),
        ("28 Days Later (2002) (2160p UHD BluRay)", "28 Days Later", "2002"),
    ],
)
def testExistingFolderMatchesByTitleIdentity(
    tmp_path: Path, folderName: str, title: str, year: str
):
    store = tmp_path / "store"
    (store / folderName).mkdir(parents=True)
    organizer = VideoOrganizer(sourceDir=str(tmp_path), dryRun=True)

    matches = organizer.findExistingMovieDirs(title, year, [store])

    assert matches == [store / folderName]


def testExistingFolderNeedsSameYearAndIgnoresHiddenFolders(tmp_path: Path):
    store = tmp_path / "store"
    (store / "Halloween (1978)").mkdir(parents=True)
    (store / QUARANTINE / "Halloween (2018)").mkdir(parents=True)
    (store / ".Halloween (2018)").mkdir()
    organizer = VideoOrganizer(sourceDir=str(tmp_path), dryRun=True)

    assert organizer.findExistingMovieDirs("Halloween", "2018", [store]) == []


def testRedownloadFilesIntoPunctuatedFolderInAnotherStore(tmp_path: Path):
    """AC1: the existing folder is used and no new folder is created."""
    sourceDir = tmp_path / "toFile"
    storeA = tmp_path / "movies"
    storeB = tmp_path / "raid"
    existingDir = storeA / "Insidious - The Last Key (2018)"
    for folder in (sourceDir, existingDir, storeB):
        folder.mkdir(parents=True)
    staged = sourceDir / "Insidious.The.Last.Key.2018.1080p.mkv"
    staged.write_bytes(b"x" * 100)
    organizer = VideoOrganizer(sourceDir=str(sourceDir), dryRun=False)

    with (
        patch.object(organizer, "_enrichMovieMetadata", return_value=None),
        patch.object(organizer, "getStorageWithMostSpace", return_value=storeB),
    ):
        moved = organizer.moveMovie(
            staged,
            {"title": "Insidious The Last Key", "year": "2018", "type": "movie"},
            [storeA, storeB],
            interactive=False,
        )

    assert moved
    assert list(storeB.iterdir()) == []
    assert [path.name for path in existingDir.iterdir() if path.suffix == ".mkv"]


def testTwoMatchingFoldersFileNothing(tmp_path: Path, caplog):
    """AC2: nothing is moved and both folders are reported."""
    sourceDir = tmp_path / "toFile"
    first = tmp_path / "movies" / "Insidious - The Last Key (2018)"
    second = tmp_path / "raid" / "Insidious The Last Key (2018)"
    for folder in (sourceDir, first, second):
        folder.mkdir(parents=True)
    staged = sourceDir / "Insidious.The.Last.Key.2018.mkv"
    staged.write_bytes(b"x")
    organizer = VideoOrganizer(sourceDir=str(sourceDir), dryRun=False)

    with patch.object(organizer, "_enrichMovieMetadata", return_value=None):
        with caplog.at_level(logging.WARNING):
            moved = organizer.moveMovie(
                staged,
                {"title": "Insidious The Last Key", "year": "2018", "type": "movie"},
                [first.parent, second.parent],
                interactive=False,
            )

    assert not moved
    assert staged.exists()
    assert list(first.iterdir()) == [] and list(second.iterdir()) == []
    assert "several movie folders match" in caplog.text
    assert str(first) in caplog.text and str(second) in caplog.text


# --- AC3 and AC4: no flag, and the dry-run plan --------------------------------


def testAutoWithoutReplaceLeavesBothFiles(library: dict, facts: dict, caplog):
    """AC3: without --replace an unattended run reports the collision as before."""
    organizer = _organizer(library, dryRun=False, replace=False)
    before = _sha(library["existing"])

    with caplog.at_level(logging.WARNING):
        assert not _file(organizer, library)

    assert library["staged"].exists()
    assert _sha(library["existing"]) == before
    assert "possible duplicate feature file" in caplog.text
    assert not replacementJournalPath().exists()


def testDryRunListsReplacementWithBothFilesFacts(library: dict, facts: dict, caplog):
    """AC4: paths, sizes, durations and resolutions are listed; nothing changes."""
    organizer = _organizer(library, dryRun=True, replace=True)
    before = _sha(library["existing"])

    with caplog.at_level(logging.INFO):
        assert _file(organizer, library)

    assert "planned movie replacement" in caplog.text
    assert str(library["staged"]) in caplog.text
    assert str(library["existing"]) in caplog.text
    assert "3840x2160" in caplog.text and "1920x1080" in caplog.text
    assert "113 min" in caplog.text and " GB" in caplog.text
    assert library["staged"].exists()
    assert _sha(library["existing"]) == before
    assert not (library["stores"][1] / QUARANTINE).exists()
    assert not replacementJournalPath().exists()
    assert organizer.replaceStats["replaced"] == 1


# --- AC5 and AC9: a confirmed replacement and its journal ---------------------


def testConfirmedReplacementPublishesNewAndQuarantinesOld(library: dict, facts: dict):
    """AC5: new file at the canonical path, old one quarantined, sidecars kept."""
    organizer = _organizer(library, dryRun=False, replace=True)
    newDigest = _sha(library["staged"])
    oldDigest = _sha(library["existing"])
    xmlBefore = (library["movieDir"] / "movie.xml").read_bytes()

    assert _file(organizer, library)

    canonical = library["existing"]
    quarantined = library["stores"][1] / QUARANTINE / canonical.name
    assert _sha(canonical) == newDigest
    assert _sha(quarantined) == oldDigest
    assert not library["staged"].exists()
    assert (library["movieDir"] / "movie.xml").read_bytes() == xmlBefore
    assert (library["movieDir"] / "folder.jpg").read_bytes() == b"art"
    assert [
        p.name for p in library["movieDir"].iterdir() if p.name.startswith(".")
    ] == []
    assert organizer.replaceStats["replaced"] == 1

    records = readReplacementJournal()
    assert [record["state"] for record in records] == ["started", "completed"]
    completed = records[-1]
    assert completed["destination"] == str(canonical)
    assert completed["quarantined"] == str(quarantined)
    assert completed["newSha256"] == newDigest
    assert completed["existingSha256"] == oldDigest


def testJournalIsEnoughToRestoreTheOldFile(library: dict, facts: dict):
    """AC9: the journal says where the old file went and how to check it."""
    organizer = _organizer(library, dryRun=False, replace=True)
    oldDigest = _sha(library["existing"])
    assert _file(organizer, library)

    record = readReplacementJournal()[-1]
    restoreTo = Path(record["existing"])
    Path(record["destination"]).unlink()
    shutil.move(record["quarantined"], restoreTo)

    assert _sha(restoreTo) == record["existingSha256"] == oldDigest


def testDifferentExtensionReplacesTheOldContainer(library: dict, facts: dict):
    """An existing .mp4 is the same feature as a new .mkv, not a second copy."""
    oldMp4 = library["existing"].with_suffix(".mp4")
    library["existing"].rename(oldMp4)
    organizer = _organizer(library, dryRun=False, replace=True)

    assert _file(organizer, library)

    assert library["existing"].exists()  # the new .mkv
    assert not oldMp4.exists()
    assert (library["stores"][1] / QUARANTINE / oldMp4.name).exists()


# --- Asking before each replacement -----------------------------------------


@pytest.mark.parametrize(
    ("answer", "replaced"), [("y", True), ("n", False), ("", False)]
)
def testInteractiveRunAsksBeforeReplacing(
    library: dict, facts: dict, answer: str, replaced: bool
):
    organizer = _organizer(library, dryRun=False, replace=False)
    oldDigest = _sha(library["existing"])

    with patch.object(organizer, "_readMenuChoice", return_value=answer) as ask:
        result = _file(organizer, library, interactive=True)

    ask.assert_called_once()
    assert "Replace existing? [y/N]" in ask.call_args.args[0]
    assert result is replaced
    assert (_sha(library["existing"]) != oldDigest) is replaced
    assert library["staged"].exists() is not replaced


def testInteractiveDryRunDoesNotAsk(library: dict, facts: dict):
    organizer = _organizer(library, dryRun=True, replace=False)

    with patch.object(organizer, "_readMenuChoice") as ask:
        assert _file(organizer, library, interactive=True)

    ask.assert_not_called()


# --- AC6 and AC7: refusals ----------------------------------------------------


@pytest.mark.parametrize(
    ("newStub", "reason"),
    [
        ((None, None, None, "moov atom not found"), "cannot be probed"),
        ((60.0, 3840, 2160, None), "materially shorter"),
    ],
)
def testUnprobeableOrShortNewFileIsRefused(
    library: dict, facts: dict, newStub: tuple, reason: str, caplog
):
    """AC6: both files stay where they were and the refusal is reported."""
    facts["2160p"] = newStub
    organizer = _organizer(library, dryRun=False, replace=True)
    oldDigest = _sha(library["existing"])

    with caplog.at_level(logging.WARNING):
        assert not _file(organizer, library)

    assert library["staged"].exists()
    assert _sha(library["existing"]) == oldDigest
    assert "movie replacement refused" in caplog.text and reason in caplog.text
    assert organizer.replaceStats["refused"] == 1


def testIdentityConflictInFolderIsRefused(library: dict, facts: dict, caplog):
    """AC7: a folder whose movie.xml names another film is never replaced into."""
    (library["movieDir"] / "movie.xml").write_text(
        "<Title><LocalTitle>28 Weeks Later</LocalTitle>"
        "<ProductionYear>2007</ProductionYear></Title>",
        encoding="utf-8",
    )
    organizer = _organizer(library, dryRun=False, replace=True)

    with caplog.at_level(logging.WARNING):
        assert not _file(organizer, library)

    assert library["staged"].exists()
    assert "identity conflict" in caplog.text


def testAncillaryAndUnresolvedCollisionsAreNotReplaced(library: dict, facts: dict):
    """AC7: a sample, or a folder in the way of the file name, is never replaced."""
    organizer = _organizer(library, dryRun=False, replace=True)
    sample = library["source"] / "28.Days.Later.2002.sample.mkv"
    sample.write_bytes(b"s")
    library["existing"].unlink()
    library["existing"].mkdir()  # unresolved: a folder holds the file's name

    with patch.object(organizer, "_offerMovieReplacement") as offer:
        assert not _file(organizer, library)
        with patch.object(organizer, "_enrichMovieMetadata", return_value=None):
            assert not organizer.moveMovie(
                sample,
                {"title": "28 Days Later", "year": "2002", "type": "movie"},
                library["stores"],
                interactive=False,
            )

    offer.assert_not_called()
    assert sample.exists() and library["staged"].exists()


# --- AC8: failures leave the library as it was ----------------------------------


def testQuarantineFailureRestoresBothFiles(library: dict, facts: dict):
    organizer = _organizer(library, dryRun=False, replace=True)
    oldDigest = _sha(library["existing"])
    newDigest = _sha(library["staged"])

    with patch.object(
        organizer.filesystem, "quarantine", side_effect=OSError("disk full")
    ):
        assert not _file(organizer, library)

    assert _sha(library["existing"]) == oldDigest
    assert _sha(library["staged"]) == newDigest
    assert [
        p.name for p in library["movieDir"].iterdir() if p.name.startswith(".")
    ] == []
    assert organizer.replaceStats["failed"] == 1


def testPublishFailureRestoresOldFileAndJournalsUndo(library: dict, facts: dict):
    organizer = _organizer(library, dryRun=False, replace=True)
    oldDigest = _sha(library["existing"])

    with patch.object(organizer.filesystem, "rename", side_effect=OSError("io")):
        assert not _file(organizer, library)

    assert _sha(library["existing"]) == oldDigest
    assert library["staged"].exists()
    assert not any((library["stores"][1] / QUARANTINE).iterdir())
    assert [record["state"] for record in readReplacementJournal()] == [
        "started",
        "undone",
    ]


def testCopyFailureLeavesExistingFileAndNoTemporary(library: dict, facts: dict):
    organizer = _organizer(library, dryRun=False, replace=True)
    oldDigest = _sha(library["existing"])

    with patch.object(
        organizer.filesystem,
        "_verifyFiles",
        side_effect=ValueError("checksum mismatch"),
    ):
        with patch.object(Path, "rename", side_effect=OSError(18, "cross-device")):
            assert not _file(organizer, library)

    assert _sha(library["existing"]) == oldDigest
    assert library["staged"].exists()
    assert [
        p.name for p in library["movieDir"].iterdir() if p.name.startswith(".")
    ] == []


# --- AC10: subtitles ------------------------------------------------------------


def testOldSubtitlesAreKeptAndReported(library: dict, facts: dict, caplog):
    subtitle = library["movieDir"] / "28 Days Later (2002).en.srt"
    subtitle.write_text("1\n", encoding="utf-8")
    organizer = _organizer(library, dryRun=False, replace=True)

    with caplog.at_level(logging.WARNING):
        assert _file(organizer, library)

    assert subtitle.read_text(encoding="utf-8") == "1\n"
    assert "may be out of sync" in caplog.text and subtitle.name in caplog.text


# --- Library scans and the CLI ----------------------------------------------------


def testMovieScanIgnoresStoreQuarantine(tmp_path: Path):
    store = tmp_path / "store"
    (store / QUARANTINE).mkdir(parents=True)
    (store / QUARANTINE / "Old (2002).mkv").write_bytes(b"x")
    organizer = VideoOrganizer(sourceDir=str(tmp_path), dryRun=True)

    assert list(organizer._iterResetMovieFiles(store)) == []


def testReplaceCannotBeCombinedWithAdult(tmp_path: Path, capsys):
    with pytest.raises(SystemExit) as error:
        applicationMain.main(
            ["media", "organise", str(tmp_path), "--adult", "--replace"]
        )

    assert error.value.code == 2
    assert "--adult cannot be combined with --replace" in capsys.readouterr().err


@pytest.mark.parametrize(("flags", "replaceMode"), [([], False), (["--replace"], True)])
def testOrganiseSetsReplaceMode(tmp_path: Path, flags: list, replaceMode: bool):
    organizer = MagicMock()

    with patch("organiseMyVideo.VideoOrganizer", return_value=organizer):
        status = applicationMain.main(
            ["media", "organise", str(tmp_path), "--auto", *flags]
        )

    assert status == 0
    assert organizer.replaceMode is replaceMode


def testFailedReplacementExitsNonZero(tmp_path: Path):
    """AC8: a confirmed replacement that failed makes the command exit non-zero."""
    organizer = MagicMock()
    organizer.replaceStats = {"replaced": 0, "declined": 0, "refused": 0, "failed": 1}

    with patch("organiseMyVideo.VideoOrganizer", return_value=organizer):
        status = applicationMain.main(
            ["media", "organise", str(tmp_path), "--auto", "--replace", "--confirm"]
        )

    assert status == 1


def testJournalLinesAreJson(library: dict, facts: dict):
    organizer = _organizer(library, dryRun=False, replace=True)
    assert _file(organizer, library)

    for line in replacementJournalPath().read_text(encoding="utf-8").splitlines():
        assert isinstance(json.loads(line), dict)
