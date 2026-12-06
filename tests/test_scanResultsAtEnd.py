"""REQ-051: library scan results are shown after the progress line finishes."""

import io
import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from organiseMyVideo import VideoOrganizer
from organiseMyVideo import movieIdentityReview, videoRescan


class _TerminalBuffer(io.StringIO):
    def isatty(self):
        return True


def _storedMovie(root: Path, folderName: str, title: str, year: str) -> None:
    folder = root / folderName
    folder.mkdir(parents=True)
    (folder / f"{folderName}.mkv").write_bytes(b"movie")
    (folder / "movie.xml").write_text(
        "\n".join(
            [
                '<?xml version="1.0" encoding="utf-8"?>',
                "<Title>",
                f"  <LocalTitle>{title}</LocalTitle>",
                f"  <ProductionYear>{year}</ProductionYear>",
                "</Title>",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]


def testMovieScanHoldsWarningsUntilProgressFinishes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    storage = tmp_path / "movie1"
    _storedMovie(storage, "Boss Level (2021)", "Boss Level", "2020")
    _storedMovie(storage, "Chernobyl - Abyss (2021)", "Chernobyl - Abyss", "2022")
    terminal = _TerminalBuffer()
    warningsSeenAtRender: list[int] = []

    class _RecordingProgress(videoRescan._ResetScanProgress):
        def __init__(self, total, label, stream=None):
            super().__init__(total, label, stream=terminal)

        def render(self, completed, name=""):
            warningsSeenAtRender.append(len(_warnings(caplog)))
            super().render(completed, name)

    monkeypatch.setattr(videoRescan, "_ResetScanProgress", _RecordingProgress)
    organizer = VideoOrganizer(sourceDir=str(source), dryRun=True)

    with (
        caplog.at_level(logging.INFO),
        patch.object(organizer, "_enrichMovieMetadata"),
    ):
        organizer.resetMovieMetadata([storage])

    assert len(warningsSeenAtRender) == 4
    assert set(warningsSeenAtRender) == {0}
    conflicts = [text for text in _warnings(caplog) if "identity conflict" in text]
    assert len(conflicts) == 2
    messages = [record.getMessage() for record in caplog.records]
    heading = next(
        index
        for index, text in enumerate(messages)
        if text.endswith("Movie library scan results:")
    )
    assert all(messages.index(text) > heading for text in conflicts)
    assert terminal.getvalue().endswith("\n")


def testScanWithoutResultsPrintsNoHeading(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    source = tmp_path / "source"
    source.mkdir()
    organizer = VideoOrganizer(sourceDir=str(source), dryRun=True)
    progress = videoRescan._ResetScanProgress(1, "Scanning", stream=_TerminalBuffer())

    with caplog.at_level(logging.INFO):
        with organizer._deferScanLogs(progress, "Movie library scan results"):
            progress.render(0, "Quiet (2020)")
            with organizer._bufferResetItemLogs() as itemLogs:
                pass
            organizer._flushResetItemLogs(progress, itemLogs)

    assert "scan results" not in caplog.text
    assert progress.displayWidth == 0


def testPromptDuringScanShowsHeldResultsFirst(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    organizer = VideoOrganizer(sourceDir=str(source), dryRun=True)
    stream = _TerminalBuffer()
    progress = videoRescan._ResetScanProgress(2, "Scanning", stream=stream)
    seenAtPrompt: list[str] = []

    def _input():
        seenAtPrompt.append(caplog.text)
        return "n"

    monkeypatch.setattr("builtins.input", _input)

    with caplog.at_level(logging.INFO):
        with organizer._deferScanLogs(progress, "Movie library scan results"):
            progress.render(0, "Example (2020)")
            with organizer._bufferResetItemLogs() as itemLogs:
                movieIdentityReview.logger.warning("held example warning")
            organizer._flushResetItemLogs(progress, itemLogs)
            assert "held example warning" not in caplog.text
            organizer._readTextResponse("continue? ")
            progress.render(1, "Next (2021)")

    assert "held example warning" in seenAtPrompt[0]
    assert caplog.text.count("held example warning") == 1
    assert caplog.text.count("Movie library scan results:") == 1


def testResultsAreShownWhenTheScanFails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    source = tmp_path / "source"
    source.mkdir()
    organizer = VideoOrganizer(sourceDir=str(source), dryRun=True)
    progress = videoRescan._ResetScanProgress(2, "Scanning", stream=_TerminalBuffer())

    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError):
        with organizer._deferScanLogs(progress, "Movie library scan results"):
            with organizer._bufferResetItemLogs() as itemLogs:
                movieIdentityReview.logger.warning("before failure")
            organizer._flushResetItemLogs(progress, itemLogs)
            raise RuntimeError("scan failed")

    assert "before failure" in caplog.text


def testEveryModuleLoggerIsBuffered():
    targets = videoRescan._scanLogTargets()
    assert any(target is movieIdentityReview.logger for target in targets)
    assert any(target is videoRescan.logger for target in targets)
    assert len({id(target) for target in targets}) == len(targets)
