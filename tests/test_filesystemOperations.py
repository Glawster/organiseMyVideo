"""Tests for the central filesystem mutation boundary."""

import errno
from pathlib import Path
from unittest.mock import patch

import pytest

from organiseMyVideo.filesystemOperations import FilesystemOperations


def testDryRunRecordsMoveWithoutMutation(tmp_path: Path):
    source = tmp_path / "source.mp4"
    destination = tmp_path / "archive" / "source.mp4"
    source.write_bytes(b"video")
    filesystem = FilesystemOperations(dryRun=True)

    filesystem.move(source, destination)

    assert source.exists()
    assert not destination.exists()
    assert filesystem.operations[0].action == "move"
    assert filesystem.operations[0].destination == destination


def testMoveRejectsMissingSourceAndDestinationCollision(tmp_path: Path):
    filesystem = FilesystemOperations(dryRun=True)
    source = tmp_path / "source.mp4"
    destination = tmp_path / "destination.mp4"

    with pytest.raises(FileNotFoundError):
        filesystem.move(source, destination)

    source.write_bytes(b"source")
    destination.write_bytes(b"destination")
    with pytest.raises(FileExistsError):
        filesystem.move(source, destination)


def testWriteBytesAtomicallyReplacesContent(tmp_path: Path):
    destination = tmp_path / "state" / "catalog.json"
    destination.parent.mkdir()
    destination.write_bytes(b"old")

    FilesystemOperations(dryRun=False).writeBytes(
        destination, b"new", stateKind="application-state"
    )

    assert destination.read_bytes() == b"new"
    assert list(destination.parent.glob(".*.tmp")) == []


def testCopyFileVerifiesAndPreservesSource(tmp_path: Path):
    source = tmp_path / "source.mp4"
    destination = tmp_path / "archive" / "source.mp4"
    source.write_bytes(b"video")

    FilesystemOperations(dryRun=False).copyFile(source, destination)

    assert source.read_bytes() == b"video"
    assert destination.read_bytes() == b"video"


def testCrossFilesystemMoveVerifiesBeforeRemovingSource(tmp_path: Path):
    source = tmp_path / "source.mp4"
    destination = tmp_path / "archive" / "source.mp4"
    source.write_bytes(b"video")
    filesystem = FilesystemOperations(dryRun=False)
    originalRename = Path.rename

    def raiseExdevForSource(path: Path, target: Path):
        if path == source:
            raise OSError(errno.EXDEV, "cross-device link")
        return originalRename(path, target)

    with patch.object(Path, "rename", autospec=True, side_effect=raiseExdevForSource):
        filesystem.move(source, destination)

    assert not source.exists()
    assert destination.read_bytes() == b"video"


def testCrossFilesystemMoveReportsByteProgress(tmp_path: Path):
    source = tmp_path / "source.mp4"
    destination = tmp_path / "archive" / "source.mp4"
    source.write_bytes(b"x" * (2 * 1024 * 1024 + 123))
    filesystem = FilesystemOperations(dryRun=False)
    originalRename = Path.rename
    progress = []

    def raiseExdevForSource(path: Path, target: Path):
        if path == source:
            raise OSError(errno.EXDEV, "cross-device link")
        return originalRename(path, target)

    with patch.object(Path, "rename", autospec=True, side_effect=raiseExdevForSource):
        filesystem.move(
            source,
            destination,
            progressCallback=lambda copied, total: progress.append((copied, total)),
        )

    assert progress
    assert progress[-1] == (destination.stat().st_size, destination.stat().st_size)
    assert len(progress) >= 3
    assert not source.exists()
    assert destination.exists()


def testCrossFilesystemVerificationFailureKeepsSource(tmp_path: Path):
    source = tmp_path / "source.mp4"
    destination = tmp_path / "archive" / "source.mp4"
    source.write_bytes(b"video")
    filesystem = FilesystemOperations(dryRun=False)
    originalRename = Path.rename

    def raiseExdevForSource(path: Path, target: Path):
        if path == source:
            raise OSError(errno.EXDEV, "cross-device link")
        return originalRename(path, target)

    with patch.object(Path, "rename", autospec=True, side_effect=raiseExdevForSource):
        with patch.object(
            filesystem, "_verifyFiles", side_effect=OSError("verification failed")
        ):
            with pytest.raises(OSError, match="verification failed"):
                filesystem.move(source, destination)

    assert source.exists()
    assert not destination.exists()


def testQuarantineMovesContentToRecoverableLocation(tmp_path: Path):
    source = tmp_path / "downloads" / "obsolete.torrent"
    source.parent.mkdir()
    source.write_bytes(b"torrent")
    filesystem = FilesystemOperations(dryRun=False)

    quarantinePath = filesystem.quarantine(source, sourceRoot=source.parent)

    assert not source.exists()
    assert quarantinePath.read_bytes() == b"torrent"
    assert quarantinePath == (
        source.parent / ".organiseMyVideo-quarantine" / "obsolete.torrent"
    )
    assert filesystem.operations[0].action == "quarantine"


def testQuarantineNumbersClashesWithoutDatedFolders(tmp_path: Path):
    filesystem = FilesystemOperations(dryRun=False)
    paths = []
    for index in range(3):
        folder = tmp_path / f"release{index}"
        folder.mkdir()
        tracker = folder / "Torrent Downloaded From XXXClub.to .nfo"
        tracker.write_text(str(index))
        paths.append(filesystem.quarantine(tracker, sourceRoot=tmp_path))

    quarantine = tmp_path / ".organiseMyVideo-quarantine"
    assert [path.name for path in paths] == [
        "Torrent Downloaded From XXXClub.to .nfo",
        "Torrent Downloaded From XXXClub.to  (2).nfo",
        "Torrent Downloaded From XXXClub.to  (3).nfo",
    ]
    assert all(path.parent == quarantine for path in paths)
    assert [path.read_text() for path in paths] == ["0", "1", "2"]


def testQuarantineNumbersWholeFolderName(tmp_path: Path):
    filesystem = FilesystemOperations(dryRun=False)
    (tmp_path / ".organiseMyVideo-quarantine" / "Show.2020").mkdir(parents=True)
    folder = tmp_path / "Show.2020"
    folder.mkdir()

    result = filesystem.quarantine(folder, sourceRoot=tmp_path)

    assert result.name == "Show.2020 (2)"


def testDryRunQuarantinePlansDistinctNames(tmp_path: Path):
    filesystem = FilesystemOperations(dryRun=True)
    planned = []
    for index in range(2):
        folder = tmp_path / f"release{index}"
        folder.mkdir()
        (folder / "a.nfo").write_text("x")
        planned.append(filesystem.quarantine(folder / "a.nfo", sourceRoot=tmp_path))

    assert [path.name for path in planned] == ["a.nfo", "a (2).nfo"]
    assert not (tmp_path / ".organiseMyVideo-quarantine").exists()


def testRemoveFileHonoursDryRun(tmp_path: Path):
    source = tmp_path / "series.xml"
    source.write_text("<Series />", encoding="utf-8")
    filesystem = FilesystemOperations(dryRun=True)

    filesystem.removeFile(source, stateKind="metadata")

    assert source.exists()
    assert filesystem.operations[0].action == "remove-file"
    assert filesystem.operations[0].source == source
    assert filesystem.operations[0].stateKind == "metadata"


def testRemoveFileDeletesConfirmedFile(tmp_path: Path):
    source = tmp_path / "series.xml"
    source.write_text("<Series />", encoding="utf-8")

    FilesystemOperations(dryRun=False).removeFile(source, stateKind="metadata")

    assert not source.exists()
