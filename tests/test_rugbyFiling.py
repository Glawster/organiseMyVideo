"""REQ-041: file downloaded rugby matches into the rugby store."""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from organiseMyVideo import mainLegacy
from organiseMyVideo.filesystemOperations import FilesystemOperations
from organiseMyVideo.rugbyFiling import (
    CONFLICT,
    DAMAGED,
    DUPLICATE,
    HELD,
    MOVE,
    NOT_RUGBY,
    rugbyFilingPlan,
    rugbyFilingRun,
    rugbySourceValidate,
)
from organiseMyVideo.rugbyFixtures import (
    RugbyFixture,
    RugbyResultsReader,
    gloucesterParse,
    rugbyCompetitionsLoad,
    rugbyFixtureFromText,
    rugbyFixturesFileLoad,
    rugbyFixturesMerge,
    rugbyPassParse,
    rugbyResultsRefresh,
    rugbyRoundNormalise,
    rugbySeasonFolderYear,
    rugbyTeamDisplay,
    rugbyTeamKey,
)
from organiseMyVideo.rugbyNames import rugbyNameParse

DATA = Path(__file__).parent / "data" / "rugby"
COMPETITIONS = rugbyCompetitionsLoad()

EXETER = RugbyFixture(
    date(2025, 11, 1),
    "Exeter Chiefs Women",
    "Gloucester-Hartpury Women RFC",
    "PWR",
    "R2",
    "RugbyPass",
)
ENGLAND_NZ = RugbyFixture(
    date(2025, 11, 15),
    "England",
    "New Zealand",
    "Autumn Internationals",
    "R3",
    "fixtures file",
)
BRISTOL_R8 = RugbyFixture(
    date(2024, 12, 21),
    "Bristol Bears Women",
    "Gloucester-Hartpury",
    "PWR",
    "R8",
    "fixtures file",
)
BRISTOL_SF = RugbyFixture(
    date(2025, 3, 2),
    "Gloucester-Hartpury",
    "Bristol Bears",
    "PWR",
    "SF",
    "fixtures file",
)
LIONS = RugbyFixture(
    date(2013, 6, 22),
    "Australia",
    "British & Irish Lions",
    "Lions Tour",
    "Test 1",
    "fixtures file",
)
FIXTURES = [EXETER, ENGLAND_NZ, BRISTOL_R8, BRISTOL_SF, LIONS]


def _noProblem(_path):
    return None


def _video(folder: Path, name: str, content: bytes = b"match") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    return path


@pytest.fixture()
def tree(tmp_path: Path):
    downloads = tmp_path / "downloads"
    store = tmp_path / "Rugby"
    downloads.mkdir()
    store.mkdir()
    return downloads, store


def _run(downloads, store, fixtures=FIXTURES, dryRun=True, **kwargs):
    kwargs.setdefault("probe", _noProblem)
    kwargs.setdefault("journalPath", downloads.parent / "journal.jsonl")
    return rugbyFilingRun(
        downloads, store, fixtures, COMPETITIONS, dryRun=dryRun, **kwargs
    )


# --- AC1, AC2, AC12: dry run, then confirmed filing with a journal ------------


def testDryRunPlansAndChangesNothing(tree):
    downloads, store = tree
    source = _video(
        downloads,
        "14 FULL MATCH Exeter Chiefs v Gloucester Hartpury 01 11 25 - You.mp4",
    )
    stats = _run(downloads, store)
    assert stats.moved == 1
    item = stats.items[0]
    assert item.status == MOVE
    assert item.fixture == EXETER
    assert source.exists()
    assert list(store.iterdir()) == []


def testConfirmedRunFilesWithConventionAndJournal(tree):
    downloads, store = tree
    source = _video(
        downloads,
        "14 FULL MATCH Exeter Chiefs v Gloucester Hartpury 01 11 25 - You.mp4",
    )
    journal = downloads.parent / "journal.jsonl"
    stats = _run(downloads, store, dryRun=False, journalPath=journal)
    expected = (
        store
        / "Gloucester Hartpury"
        / "2025"
        / "2025-11-01 Exeter Chiefs v Gloucester-Hartpury - PWR R2.mp4"
    )
    assert stats.moved == 1
    assert expected.read_bytes() == b"match"
    assert not source.exists()
    record = json.loads(journal.read_text().splitlines()[0])
    assert record["source"] == str(source)
    assert record["destination"] == str(expected)
    assert len(record["sha256"]) == 64


# --- AC3: home and away follow the results source -----------------------------


def testHomeAwayFollowTheResultsSource(tree):
    downloads, store = tree
    _video(downloads, "Gloucester Hartpury v Exeter Chiefs 01.11.2025 Full Match.mp4")
    item = _run(downloads, store).items[0]
    assert item.destination.name.startswith(
        "2025-11-01 Exeter Chiefs v Gloucester-Hartpury"
    )


# --- AC4: RU release name -----------------------------------------------------


def testReleaseNameFilesAsAutumnInternational(tree):
    downloads, store = tree
    _video(
        downloads,
        "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand.1080p.H.264-bill.mkv",
    )
    item = _run(downloads, store).items[0]
    assert item.destination == (
        store
        / "Autumn Internationals"
        / "2025"
        / "2025-11-15 England v New Zealand - Autumn International R3.mkv"
    )


# --- AC5: season start year ---------------------------------------------------


def testSpringMatchFilesUnderSeasonStartYear(tree):
    downloads, store = tree
    _video(downloads, "Gloucester-Hartpury v Bristol Bears 02 03 25 semi final.mp4")
    item = _run(downloads, store).items[0]
    assert item.destination.parent == store / "Gloucester Hartpury" / "2024"
    assert item.destination.name == (
        "2025-03-02 Gloucester-Hartpury v Bristol Bears - PWR SF.mp4"
    )


def testCalendarCompetitionsUseThePlayedYear():
    sixNations = COMPETITIONS["Six Nations"]
    premiership = COMPETITIONS["Premiership"]
    assert rugbySeasonFolderYear(date(2017, 2, 11), sixNations) == 2017
    assert rugbySeasonFolderYear(date(2013, 3, 29), premiership) == 2012
    assert rugbySeasonFolderYear(date(2013, 9, 21), premiership) == 2013


# --- AC6, AC7: ambiguous names are held; a confirmed fixture resolves them ---


def testUndatedNameWithSeveralFixturesIsHeld(tree):
    downloads, store = tree
    source = _video(
        downloads,
        "835 Gloucester-Hartpury vs Bristol Bears Full Match Premiership _1.mp4",
    )
    item = _run(downloads, store).items[0]
    assert item.status == HELD
    assert item.destination is None
    assert len(item.candidates) == 2
    assert source.exists()


def testHeldFileIsFiledFromAConfirmedFixture(tree):
    downloads, store = tree
    _video(
        downloads,
        "835 Gloucester-Hartpury vs Bristol Bears Full Match Premiership _1.mp4",
    )
    confirmed = rugbyFixtureFromText(
        "2025-03-02 Gloucester-Hartpury v Bristol Bears - PWR SF", COMPETITIONS
    )
    fixtures = rugbyFixturesMerge([confirmed], [EXETER, ENGLAND_NZ])
    item = _run(downloads, store, fixtures=fixtures).items[0]
    assert item.status == MOVE
    assert item.destination.name == (
        "2025-03-02 Gloucester-Hartpury v Bristol Bears - PWR SF.mp4"
    )


# --- AC8, AC9: damaged and non-rugby files stay ------------------------------


def testUnplayableFileIsDamaged(tree):
    downloads, store = tree
    source = _video(
        downloads, "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand.mkv"
    )
    stats = _run(downloads, store, dryRun=False, probe=lambda _p: "moov atom not found")
    assert stats.items[0].status == DAMAGED
    assert stats.damaged == 1
    assert source.exists()


@pytest.mark.parametrize(
    "name",
    [
        "Rush.2013.1080p.BluRay.x264.mkv",
        "Friends.S04E15.The One with All the Rugby.mkv",
        "Holiday v Work.mp4",
    ],
)
def testNonRugbyVideoIsReportedAndLeft(tree, name):
    downloads, store = tree
    source = _video(downloads, name)
    stats = _run(downloads, store, dryRun=False)
    assert stats.items[0].status == NOT_RUGBY
    assert stats.notRugby == 1
    assert source.exists()


# --- AC10: duplicates and conflicts ------------------------------------------


def _existing(store: Path, content: bytes, suffix=".mp4") -> Path:
    return _video(
        store / "Gloucester Hartpury" / "2025",
        f"2025-11-01 Exeter Chiefs v Gloucester-Hartpury - PWR R2{suffix}",
        content,
    )


@pytest.mark.parametrize(
    ("content", "suffix", "status"),
    [
        (b"match", ".mp4", DUPLICATE),
        (b"other", ".mp4", CONFLICT),
        (b"other", ".mkv", CONFLICT),
    ],
)
def testExistingDestinationIsNeverOverwritten(tree, content, suffix, status):
    downloads, store = tree
    source = _video(downloads, "Exeter Chiefs v Gloucester Hartpury 01 11 25 rugby.mp4")
    existing = _existing(store, content, suffix)
    stats = _run(downloads, store, dryRun=False)
    assert stats.items[0].status == status
    assert source.read_bytes() == b"match"
    assert existing.read_bytes() == content


# --- AC11: a failed move leaves the source ------------------------------------


def testFailedMoveKeepsSourceAndCounts(tree, monkeypatch):
    downloads, store = tree
    source = _video(downloads, "Exeter Chiefs v Gloucester Hartpury 01 11 25 rugby.mp4")
    filesystem = FilesystemOperations(dryRun=False)

    def _fail(*_args, **_kwargs):
        raise OSError("checksum mismatch")

    monkeypatch.setattr(filesystem, "move", _fail)
    journal = downloads.parent / "journal.jsonl"
    stats = _run(
        downloads, store, dryRun=False, filesystem=filesystem, journalPath=journal
    )
    assert stats.failed == 1
    assert source.exists()
    assert not journal.exists()
    assert not any(path.is_file() for path in store.rglob("*"))


# --- AC14: Lions tours, parts and highlights ---------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "Australia v British and Irish Lions 22 06 2013 full match.mp4",
            "British Lions/2013/2013-06-22 Australia - Lions Tour Test 1.mp4",
        ),
        (
            "England v New Zealand 15.11.2025 Part 2.mkv",
            "Autumn Internationals/2025/"
            "2025-11-15 England v New Zealand - Autumn International R3 Part 2.mkv",
        ),
        (
            "England v New Zealand 15.11.2025 Highlights.mkv",
            "Autumn Internationals/2025/"
            "2025-11-15 England v New Zealand - Autumn International R3 Highlights.mkv",
        ),
    ],
)
def testNamingExceptions(tree, name, expected):
    downloads, store = tree
    _video(downloads, name)
    item = _run(downloads, store).items[0]
    assert item.destination == store / expected


def testUnnumberedCompetitionOmitsTheRound(tree):
    downloads, store = tree
    competitions = rugbyCompetitionsLoad(
        {"rugbyCompetitions": {"Autumn Internationals": {"numbered": False}}}
    )
    _video(downloads, "England v New Zealand 15.11.2025 rugby.mkv")
    item = rugbyFilingPlan(downloads, store, FIXTURES, competitions, probe=_noProblem)[
        0
    ]
    assert item.destination.name == (
        "2025-11-15 England v New Zealand - Autumn International.mkv"
    )


# --- AC15, AC16, AC17: what is read from the source -------------------------


def testStoreAsSourceReadsOnlyLooseFiles(tree):
    _downloads, store = tree
    _video(store, "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand.mkv")
    _video(store / "Six Nations" / "2017", "2017-02-11 Wales v England - 6N R2.mp4")
    items = rugbyFilingPlan(store, store, FIXTURES, COMPETITIONS, probe=_noProblem)
    assert [item.source.name for item in items] == [
        "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand.mkv"
    ]


def testSourceInsideOrContainingStoreIsRefused(tree):
    downloads, store = tree
    (store / "Six Nations").mkdir()
    with pytest.raises(ValueError, match="inside the rugby store"):
        rugbySourceValidate(store / "Six Nations", store)
    with pytest.raises(ValueError, match="contains the rugby store"):
        rugbySourceValidate(store.parent, store)
    assert rugbySourceValidate(store, store) is True
    assert rugbySourceValidate(downloads, store) is False


def testDownloadSubfoldersAreRead(tree):
    downloads, store = tree
    _video(
        downloads / "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand",
        "match.mkv",
    )
    _video(
        downloads / "nested" / "deeper",
        "Exeter Chiefs v Gloucester Hartpury 01 11 25 rugby.mp4",
    )
    items = rugbyFilingPlan(downloads, store, FIXTURES, COMPETITIONS, probe=_noProblem)
    assert {item.source.name for item in items} == {
        "match.mkv",
        "Exeter Chiefs v Gloucester Hartpury 01 11 25 rugby.mp4",
    }


# --- parsing and fixtures ----------------------------------------------------


def testNameParserForms():
    release = rugbyNameParse(
        "RU.2024.Mid-Year.International.Japan.v.England.Test.1.1080p.H.264-bill",
        COMPETITIONS,
    )
    assert (release.home, release.away, release.round, release.competition) == (
        "Japan",
        "England",
        "Test 1",
        "Summer Tour",
    )
    free = rugbyNameParse(
        "835 Gloucester-Hartpury vs Bristol Bears Full Match Premiership _1",
        COMPETITIONS,
    )
    assert (free.home, free.away, free.competition, free.played) == (
        "Gloucester-Hartpury",
        "Bristol Bears",
        "Premiership",
        None,
    )


def testTeamNamesAndRounds():
    assert rugbyTeamKey("Gloucester-Hartpury Women RFC") == rugbyTeamKey(
        "Gloucester Hartpury"
    )
    assert rugbyTeamDisplay("Gloucester Hartpury") == "Gloucester-Hartpury"
    assert rugbyTeamDisplay("Saracens Women") == "Saracens"
    assert rugbyTeamDisplay("Bath Rugby", {"Bath Rugby": "Bath"}) == "Bath"
    assert [rugbyRoundNormalise(t) for t in ("Round 1", "W03", "Semi-Final", "9")] == [
        "R1",
        "R3",
        "SF",
        "R9",
    ]


def testRugbyPassPageIsParsed():
    fixtures = rugbyPassParse((DATA / "rugbypassPwr.html").read_text(), "PWR")
    assert fixtures
    assert (
        RugbyFixture(
            date(2026, 11, 21),
            "Sale Sharks Women",
            "Gloucester-Hartpury Women RFC",
            "PWR",
            "R1",
            "RugbyPass",
        )
        in fixtures
    )


def testGloucesterPageIsParsedInUkTime():
    fixtures = gloucesterParse(
        (DATA / "gloucesterFixtures.html").read_text(), COMPETITIONS
    )
    assert all(fixture.competition == "PWR" for fixture in fixtures)
    assert (
        RugbyFixture(
            date(2026, 11, 28),
            "Gloucester Hartpury",
            "Loughborough Lightning",
            "PWR",
            "R2",
            "gloucesterrugby.co.uk",
        )
        in fixtures
    )


def testFixturesFileAndMergePrecedence(tmp_path):
    path = tmp_path / "rugbyFixtures.json"
    path.write_text(
        json.dumps(
            [
                {
                    "date": "2025-11-01",
                    "home": "Exeter Chiefs",
                    "away": "Gloucester-Hartpury",
                    "competition": "PWR",
                    "round": "R3",
                },
                {"date": "bad"},
            ]
        )
    )
    owner = rugbyFixturesFileLoad(path, COMPETITIONS)
    assert len(owner) == 1
    merged = rugbyFixturesMerge(owner, [EXETER])
    assert merged == owner


def testFixtureTextNeedsAKnownCompetition():
    assert rugbyFixtureFromText(
        "2026-11-07 England v Australia - Nations Championship R4", COMPETITIONS
    ) == RugbyFixture(
        date(2026, 11, 7),
        "England",
        "Australia",
        "Nations Championship",
        "R4",
        "command line",
    )
    assert rugbyFixtureFromText("England v Australia", COMPETITIONS) is None
    assert rugbyFixtureFromText("2026-11-07 A v B - Darts R1", COMPETITIONS) is None


def testResultsRefreshUsesCacheAndSurvivesFailures(tmp_path):
    cache = tmp_path / "cache.json"
    calls = []

    def _fetch(url):
        calls.append(url)
        if "broken" in url:
            raise OSError("site down")
        return (DATA / "rugbypassPwr.html").read_text()

    readers = [
        RugbyResultsReader(
            "good", "https://good", lambda page, _c: rugbyPassParse(page, "PWR")
        ),
        RugbyResultsReader("broken", "https://broken", lambda page, _c: []),
    ]
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    first = rugbyResultsRefresh(
        COMPETITIONS, cachePath=cache, readers=readers, fetch=_fetch, now=now
    )
    assert first and calls == ["https://good", "https://broken"]

    calls.clear()
    again = rugbyResultsRefresh(
        COMPETITIONS,
        cachePath=cache,
        readers=readers,
        fetch=_fetch,
        now=now + timedelta(hours=1),
    )
    assert again == first
    assert calls == ["https://broken"]

    calls.clear()
    rugbyResultsRefresh(
        COMPETITIONS,
        cachePath=cache,
        readers=readers,
        fetch=_fetch,
        now=now,
        force=True,
    )
    assert "https://good" in calls


# --- AC13 and the CLI ---------------------------------------------------------


def _cli(argv, monkeypatch, tmp_path, config=None):
    configPath = tmp_path / "config.json"
    configPath.write_text(json.dumps(config or {}))
    monkeypatch.setattr(mainLegacy, "_getAppConfigPath", lambda: configPath)
    return mainLegacy.main(argv)


def testRugbyWithMergeIsRejected(monkeypatch, tmp_path, capsys):
    store = tmp_path / "Rugby"
    store.mkdir()
    with pytest.raises(SystemExit) as raised:
        _cli(
            [
                "media",
                "organise",
                "--rugby",
                "--merge",
                "--destination",
                str(store),
                str(tmp_path),
            ],
            monkeypatch,
            tmp_path,
        )
    assert raised.value.code == 2
    assert "--rugby cannot be combined with --merge" in capsys.readouterr().err


def testCliDryRunThenConfirm(monkeypatch, tmp_path):
    from organiseMyVideo import rugbyFiling, rugbyFixtures

    downloads = tmp_path / "downloads"
    store = tmp_path / "Rugby"
    store.mkdir()
    source = _video(
        downloads, "RU.2025.Autumn.Nations.Series.W03.England.v.New.Zealand.1080p.mkv"
    )
    fixturesFile = tmp_path / "rugbyFixtures.json"
    fixturesFile.write_text(
        json.dumps(
            [
                {
                    "date": "2025-11-15",
                    "home": "England",
                    "away": "New Zealand",
                    "competition": "Autumn Internationals",
                    "round": "R3",
                }
            ]
        )
    )
    monkeypatch.setattr(rugbyFixtures, "rugbyResultsRefresh", lambda *_a, **_k: [])
    monkeypatch.setattr(rugbyFiling, "_probeProblem", _noProblem)
    config = {
        "rugbyFixturesFile": str(fixturesFile),
        "storage_locations": {"rugbyStore": str(store)},
    }
    argv = ["media", "organise", "--rugby", str(downloads)]
    assert _cli(argv, monkeypatch, tmp_path, config) == 0
    assert source.exists()
    assert _cli([*argv, "--confirm"], monkeypatch, tmp_path, config) == 0
    assert not source.exists()
    assert (
        store
        / "Autumn Internationals"
        / "2025"
        / "2025-11-15 England v New Zealand - Autumn International R3.mkv"
    ).exists()


def testInternationalsPageSeparatesNationsChampionshipFromTests():
    from organiseMyVideo.rugbyFixtures import rugbyPassInternationalsParse

    fixtures = rugbyPassInternationalsParse(
        (DATA / "rugbypassInternationals.html").read_text()
    )
    byMatch = {(f.played, f.home, f.away): f for f in fixtures}
    nationsChampionship = byMatch[(date(2026, 11, 8), "England", "Australia")]
    assert nationsChampionship.competition == "Nations Championship"
    assert nationsChampionship.round == "R4"
    autumn = byMatch[(date(2026, 11, 28), "England", "New Zealand")]
    assert autumn.competition == "Autumn Internationals"
    assert autumn.round is None


def testNationsChampionshipReleaseFilesInItsOwnFolder(tree):
    from organiseMyVideo.rugbyFixtures import rugbyPassInternationalsParse

    downloads, store = tree
    _video(
        downloads,
        "RU.2026.Nations.Championship.R04.England.v.Australia.720p50.STAN.WEB-DL.H.265-bill.mkv",
    )
    fixtures = rugbyPassInternationalsParse(
        (DATA / "rugbypassInternationals.html").read_text()
    )
    item = _run(downloads, store, fixtures=fixtures).items[0]
    assert item.destination == (
        store
        / "Nations Championship"
        / "2026"
        / "2026-11-08 England v Australia - Nations Championship R4.mkv"
    )
