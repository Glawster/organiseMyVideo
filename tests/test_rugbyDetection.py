"""Tests for holding rugby matches out of movie and TV filing (REQ-050)."""

import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from organiseMyVideo import VideoOrganizer
from organiseMyVideo.rugbyDetection import rugbyMatchReason


@pytest.mark.parametrize(
    "name",
    [
        "RU.2026.Nations.Championship.R06.England.v.New.Zealand.1080p.STAN.WEB-DL.H.265-bill.mkv",
        "RU.2025.Autumn.Nations.Series.W01.England.v.Australia.1080p.H.264-bill.mkv",
        "ru 2024 Six Nations France v Wales.mkv",
    ],
)
def testRugbyReleaseNamesAreRecognised(tmp_path: Path, name: str):
    assert rugbyMatchReason(tmp_path / name, tmp_path) is not None


@pytest.mark.parametrize(
    "name",
    [
        "Guarding.Stars.2026.1080p.NF.WEB-DL.DDP5.1.Atmos.H.264-FHC.mkv",
        "The.Runner.2026.1080p.AMZN.WEB-DL.DDP5.1.ENG.Atmos.ITA.H264-TBK.mkv",
        "Rush.2013.1080p.BluRay.mkv",
        "Ru.Paul.2019.mkv",
        "Friends.S04E15.The One with All the Rugby.mkv",
        "Invictus.2009.1080p.BluRay.mkv",
    ],
)
def testOtherVideosAreNotRugby(tmp_path: Path, name: str):
    assert rugbyMatchReason(tmp_path / name, tmp_path) is None


def testRugbySeasonPackFolderMarksItsVideos(tmp_path: Path):
    """A plain-named video inside an RU release folder is recognised from the folder."""
    video = tmp_path / "RU.2026.Six.Nations.1080p-bill" / "France v Wales.mkv"

    assert rugbyMatchReason(video, tmp_path) == (
        "RU release name: RU.2026.Six.Nations.1080p-bill"
    )


def testFoldersAboveSourceAreIgnored(tmp_path: Path):
    """Only folders inside the source count, so a source path never marks everything."""
    sourceDir = tmp_path / "RU.2026.downloads" / "toFile"
    video = sourceDir / "Guarding.Stars.2026.mkv"

    assert rugbyMatchReason(video, sourceDir) is None


def testOrganiseHoldsRugbyMatchInPlace(tmp_path: Path, caplog):
    """A rugby match is reported and left in the source, never filed as a movie."""
    sourceDir = tmp_path / "toFile"
    sourceDir.mkdir()
    match = (
        sourceDir / "RU.2026.Nations.Championship.R06.England.v.New.Zealand.1080p.mkv"
    )
    match.write_bytes(b"x" * 100)
    movieStorage = tmp_path / "Movies"
    movieStorage.mkdir()
    organizer = VideoOrganizer(sourceDir=str(sourceDir), dryRun=False)

    with patch.object(
        organizer,
        "scanStorageLocations",
        return_value=([movieStorage], [tmp_path / "TV"]),
    ):
        with patch.object(organizer, "moveMovie") as moveMovie:
            with patch.object(organizer, "moveTvShow") as moveTvShow:
                with caplog.at_level(logging.WARNING):
                    organizer.processFiles(interactive=False)

    assert match.exists()
    assert list(movieStorage.iterdir()) == []
    moveMovie.assert_not_called()
    moveTvShow.assert_not_called()
    assert "held rugby match" in caplog.text
    assert "RU release name" in caplog.text
