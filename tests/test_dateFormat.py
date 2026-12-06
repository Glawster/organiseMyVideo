"""REQ-052: filed rugby and adult names are dated yymmdd and joined with '-'."""

import json
from datetime import date
from pathlib import Path

import pytest

from organiseMyVideo import mainLegacy
from organiseMyVideo.adultFiling import adultFilingPlan
from organiseMyVideo.rugbyFiling import rugbyFilingPlan
from organiseMyVideo.rugbyFixtures import RugbyFixture, rugbyCompetitionsLoad

COMPETITIONS = rugbyCompetitionsLoad()
ENGLAND_NZ = RugbyFixture(
    date(2025, 11, 15),
    "England",
    "New Zealand",
    "Autumn Internationals",
    "R3",
    "fixtures file",
)


def _file(folder: Path, name: str, content: bytes = b"match") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    return path


# --- rugby -------------------------------------------------------------------


def testRugbyFilingNamesUseYymmddAndHyphens(tmp_path: Path):
    downloads, store = tmp_path / "in", tmp_path / "Rugby"
    store.mkdir()
    _file(downloads, "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand.mkv")

    [item] = rugbyFilingPlan(
        downloads, store, [ENGLAND_NZ], COMPETITIONS, probe=lambda _p: None
    )

    assert item.destination.name == (
        "251115 England v New Zealand-Autumn International R3.mkv"
    )


def testAdultFilingNamesUseYymmddAndHyphens(tmp_path: Path):
    source, destination = tmp_path / "in", tmp_path / "out"
    destination.mkdir()
    _file(source, "pervmom.26.10.04.lexi.luna.mp4")

    [item] = adultFilingPlan(source, destination)

    assert item.destination.name == "Pervmom-261004-Lexi Luna.mp4"


@pytest.mark.parametrize("flags", [["--rugby"], ["--adult"], []])
def testTidyIsNoLongerAnOption(flags, capsys):
    with pytest.raises(SystemExit):
        mainLegacy.main(["media", "organise", *flags, "--tidy"])
    assert "unrecognized arguments: --tidy" in capsys.readouterr().err
