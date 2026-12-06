"""Rugby fixtures: competitions, team names and the results sources (REQ-041).

Results come from the owner's fixtures file and from cached website results, as
decided in ADR-012. Parsing is pure so it can be tested against saved pages;
only :func:`rugbyResultsRefresh` reaches the network.
"""

from __future__ import annotations

import html as htmlLib
import json
import re
import urllib.request
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional
from zoneinfo import ZoneInfo

from organiseMyProjects.logUtils import getLogger  # type: ignore

from .constants import APP_CONFIG_FILE, applicationStateDirectory

logger = getLogger()

RUGBY_FIXTURES_FILE = APP_CONFIG_FILE.parent / "rugbyFixtures.json"
RUGBY_RESULTS_CACHE_NAME = "rugbyResultsCache.json"
RUGBY_CACHE_MAX_AGE = timedelta(days=1)
_UK = ZoneInfo("Europe/London")


@dataclass(frozen=True)
class RugbyCompetition:
    """How one competition is filed: folder, label and season-year rule."""

    key: str
    folder: str
    label: str
    seasonYear: str = "calendar"  # "season" files by the season's start year
    aliases: tuple[str, ...] = ()
    numbered: bool = True  # False omits the round, as for one-off internationals


# Built from the store as it was on 2026-12-06. Config "rugbyCompetitions" can
# add or override entries by key.
BUILT_IN_COMPETITIONS: tuple[RugbyCompetition, ...] = (
    RugbyCompetition(
        "PWR",
        "Gloucester Hartpury",
        "PWR",
        "season",
        ("Premiership Womens Rugby", "Premiership Women's Rugby", "JAECOO PWR"),
    ),
    RugbyCompetition(
        "Premiership",
        "Premiership",
        "Premiership",
        "season",
        ("Gallagher Premiership", "Gallagher PREM", "Premiership Rugby", "PREM"),
    ),
    RugbyCompetition(
        "ECC",
        "ECC",
        "ECC",
        "season",
        ("European Champions Cup", "Champions Cup", "Investec Champions Cup"),
    ),
    RugbyCompetition("Six Nations", "Six Nations", "6N", aliases=("6N",)),
    RugbyCompetition(
        "Womens Six Nations",
        "Red Roses",
        "W6N",
        aliases=("W6N", "Women's Six Nations", "Guinness Women's Six Nations"),
    ),
    RugbyCompetition(
        "U20 Six Nations", "U20", "U20", aliases=("U20", "Six Nations U20")
    ),
    RugbyCompetition(
        "Autumn Internationals",
        "Autumn Internationals",
        "Autumn International",
        aliases=(
            "Autumn International",
            "Autumn Nations Series",
            "Autumn Nations Cup",
        ),
    ),
    RugbyCompetition(
        "Nations Championship",
        "Nations Championship",
        "Nations Championship",
    ),
    RugbyCompetition(
        "Summer Tour",
        "Summer Tours",
        "Summer Tour",
        aliases=("Summer Tours", "Mid-Year International", "Mid Year International"),
    ),
    RugbyCompetition(
        "Lions Tour",
        "British Lions",
        "Lions Tour",
        aliases=("British and Irish Lions", "British & Irish Lions", "Lions"),
    ),
    RugbyCompetition(
        "World Cup", "World Cup", "RWC", aliases=("RWC", "Rugby World Cup")
    ),
    RugbyCompetition(
        "Rugby Championship",
        "Other",
        "TRC",
        aliases=("TRC", "The Rugby Championship"),
    ),
)

LIONS_COMPETITION = "Lions Tour"
LIONS_TEAM_KEYS = frozenset({"lions", "britishandirishlions", "britishirishlions"})

# Display names where a source's spelling differs from the store's.
BUILT_IN_TEAM_NAMES = {"Gloucester Hartpury": "Gloucester-Hartpury"}

_TEAM_NOISE_WORDS = {"women", "womens", "rfc", "rugby", "fc", "rfu"}


@dataclass(frozen=True)
class RugbyFixture:
    """One played or scheduled match from a results source."""

    played: date
    home: str
    away: str
    competition: str
    round: Optional[str] = None
    source: str = ""

    def describe(self) -> str:
        """Return the fixture as one line of evidence."""
        roundText = f" {self.round}" if self.round else ""
        return (
            f"{self.played.isoformat()} {self.home} v {self.away}, "
            f"{self.competition}{roundText} ({self.source})"
        )


def rugbyTeamKey(name: str) -> str:
    """Return a comparison key that ignores case, punctuation and suffixes."""
    words = re.sub(r"[^a-z0-9& ]+", " ", name.casefold().replace("'", "")).split()
    kept = [
        "and" if word == "&" else word
        for word in words
        if word not in _TEAM_NOISE_WORDS
    ]
    return "".join(kept)


def rugbyTeamDisplay(name: str, teamNames: Optional[dict[str, str]] = None) -> str:
    """Return the store's spelling of a team name."""
    mapping = {**BUILT_IN_TEAM_NAMES, **(teamNames or {})}
    byKey = {rugbyTeamKey(source): target for source, target in mapping.items()}
    key = rugbyTeamKey(name)
    if key in byKey:
        return byKey[key]
    words = [
        word
        for word in re.split(r"\s+", name.strip())
        if word.casefold().strip("'") not in _TEAM_NOISE_WORDS
    ]
    return " ".join(words) or name.strip()


_ROUND_WORDS = {
    "quarterfinal": "QF",
    "quarterfinals": "QF",
    "qf": "QF",
    "semifinal": "SF",
    "semifinals": "SF",
    "sf": "SF",
    "final": "Final",
    "grandfinal": "Final",
}


def rugbyRoundNormalise(text: Optional[str]) -> Optional[str]:
    """Return a round as ``R<n>``, ``QF``, ``SF``, ``Final`` or ``Test <n>``."""
    if text is None:
        return None
    value = str(text).strip()
    if not value:
        return None
    compact = re.sub(r"[^a-z0-9]", "", value.casefold())
    if compact in _ROUND_WORDS:
        return _ROUND_WORDS[compact]
    match = re.fullmatch(r"(?:round|rd|r|week|wk|w)?0*(\d{1,2})", compact)
    if match:
        return f"R{int(match.group(1))}"
    match = re.fullmatch(r"(?:test|t)0*(\d)", compact)
    if match:
        return f"Test {int(match.group(1))}"
    return None


def rugbyCompetitionsLoad(config: Optional[dict] = None) -> dict[str, RugbyCompetition]:
    """Return competitions by key, with config overrides applied."""
    competitions = {item.key: item for item in BUILT_IN_COMPETITIONS}
    for key, value in ((config or {}).get("rugbyCompetitions") or {}).items():
        if not isinstance(value, dict):
            continue
        base = competitions.get(key)
        competitions[key] = RugbyCompetition(
            key,
            value.get("folder", base.folder if base else key),
            value.get("label", base.label if base else key),
            value.get("seasonYear", base.seasonYear if base else "calendar"),
            tuple(value.get("aliases", base.aliases if base else ())),
            bool(value.get("numbered", base.numbered if base else True)),
        )
    return competitions


def _competitionKeyText(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold().replace("&", "and"))


def rugbyCompetitionFind(
    text: str, competitions: dict[str, RugbyCompetition]
) -> Optional[RugbyCompetition]:
    """Return the competition named by *text* exactly, or None."""
    wanted = _competitionKeyText(text)
    if not wanted:
        return None
    for competition in competitions.values():
        names = (competition.key, competition.label, *competition.aliases)
        if any(_competitionKeyText(name) == wanted for name in names):
            return competition
    return None


def rugbyCompetitionNames(
    competitions: dict[str, RugbyCompetition],
) -> list[tuple[str, RugbyCompetition]]:
    """Return every competition name, longest first, for prefix matching."""
    names = [
        (name, competition)
        for competition in competitions.values()
        for name in (competition.key, competition.label, *competition.aliases)
    ]
    return sorted(names, key=lambda item: len(item[0]), reverse=True)


def rugbySeasonFolderYear(played: date, competition: RugbyCompetition) -> int:
    """Return the folder year: the season start year, or the calendar year."""
    if competition.seasonYear == "season" and played.month < 8:
        return played.year - 1
    return played.year


# --- fixtures file and cache -------------------------------------------------


def _fixtureFromRecord(
    record: dict, competitions: dict[str, RugbyCompetition], source: str
) -> Optional[RugbyFixture]:
    try:
        played = date.fromisoformat(str(record["date"])[:10])
        home = str(record["home"]).strip()
        away = str(record["away"]).strip()
    except (KeyError, ValueError):
        return None
    competition = rugbyCompetitionFind(str(record.get("competition", "")), competitions)
    if not home or not away or competition is None:
        return None
    return RugbyFixture(
        played,
        home,
        away,
        competition.key,
        rugbyRoundNormalise(record.get("round")),
        str(record.get("source") or source),
    )


def rugbyFixturesFileLoad(
    path: Path, competitions: dict[str, RugbyCompetition]
) -> list[RugbyFixture]:
    """Return fixtures from the owner's file; an absent file has none.

    The file is a JSON list of objects with ``date``, ``home``, ``away``,
    ``competition`` and optionally ``round``.
    """
    path = Path(path)
    if not path.exists():
        return []
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning(f"rugby fixtures file could not be read: {path}: {error}")
        return []
    if isinstance(records, dict):
        records = records.get("fixtures", [])
    fixtures = []
    for record in records if isinstance(records, list) else []:
        fixture = (
            _fixtureFromRecord(record, competitions, "fixtures file")
            if isinstance(record, dict)
            else None
        )
        if fixture is None:
            logger.warning(f"rugby fixture ignored, not understood: {record}")
            continue
        fixtures.append(fixture)
    return fixtures


_FIXTURE_TEXT = re.compile(
    r"^\s*(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<home>.+?)\s+v\s+(?P<away>.+?)"
    r"\s+-\s+(?P<competition>.+?)\s*$",
    re.I,
)


def rugbyFixtureFromText(
    text: str, competitions: dict[str, RugbyCompetition]
) -> Optional[RugbyFixture]:
    """Parse ``YYYY-MM-DD Home v Away - Competition [Round]``, or return None."""
    match = _FIXTURE_TEXT.match(text)
    if not match:
        return None
    competitionText = match.group("competition")
    roundText = None
    competition = rugbyCompetitionFind(competitionText, competitions)
    if competition is None:
        roundMatch = re.search(r"\s+((?:test\s*)?\S+)$", competitionText, re.I)
        if roundMatch:
            roundText = roundMatch.group(1)
            competition = rugbyCompetitionFind(
                competitionText[: roundMatch.start()], competitions
            )
        if competition is None or rugbyRoundNormalise(roundText) is None:
            return None
    try:
        played = date.fromisoformat(match.group("date"))
    except ValueError:
        return None
    return RugbyFixture(
        played,
        match.group("home").strip(),
        match.group("away").strip(),
        competition.key,
        rugbyRoundNormalise(roundText),
        "command line",
    )


def rugbyResultsCachePath() -> Path:
    """Return the cache of fetched website results."""
    return applicationStateDirectory() / RUGBY_RESULTS_CACHE_NAME


def rugbyResultsCacheLoad(
    path: Path, competitions: dict[str, RugbyCompetition]
) -> tuple[dict[str, datetime], list[RugbyFixture]]:
    """Return each source's fetch time and all cached fixtures."""
    path = Path(path)
    if not path.exists():
        return {}, []
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, []
    fetched: dict[str, datetime] = {}
    fixtures: list[RugbyFixture] = []
    for name, entry in (content.get("sources") or {}).items():
        try:
            fetched[name] = datetime.fromisoformat(entry["fetched"])
        except (KeyError, TypeError, ValueError):
            continue
        for record in entry.get("fixtures", []):
            fixture = _fixtureFromRecord(record, competitions, name)
            if fixture is not None:
                fixtures.append(fixture)
    return fetched, fixtures


def _fixtureRecord(fixture: RugbyFixture) -> dict:
    record = asdict(fixture)
    record["date"] = fixture.played.isoformat()
    del record["played"]
    return record


# --- website readers ----------------------------------------------------------


@dataclass(frozen=True)
class RugbyResultsReader:
    """One website page and the parser that turns it into fixtures."""

    name: str
    url: str
    parse: Callable[[str, dict[str, RugbyCompetition]], list[RugbyFixture]]


def _textOf(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", htmlLib.unescape(text)).strip()


_RUGBYPASS_DATE = re.compile(
    r'<div class="date">\s*(?P<date>[^<]+?)\s*</div>(?P<body>.*?)'
    r'(?=<div class="date-section|</template>|\Z)',
    re.S,
)
_RUGBYPASS_GAME = re.compile(
    r'<div class="comp-game[^"]*" data-round="(?P<round>[^"]*)">(?P<game>.*?)'
    r'(?=<div class="comp-game|\Z)',
    re.S,
)
_RUGBYPASS_TEAM = re.compile(
    r'<div class="team (?P<side>home|away)">(?P<name>.*?)</div>', re.S
)


def rugbyPassParse(
    page: str, competitionKey: str, sourceName: str = "RugbyPass"
) -> list[RugbyFixture]:
    """Parse a RugbyPass fixtures-results page for one competition."""
    fixtures = []
    for dateMatch in _RUGBYPASS_DATE.finditer(page):
        try:
            played = datetime.strptime(dateMatch.group("date"), "%a %d %b, %Y").date()
        except ValueError:
            continue
        for game in _RUGBYPASS_GAME.finditer(dateMatch.group("body")):
            teams = {
                team.group("side"): _textOf(team.group("name"))
                for team in _RUGBYPASS_TEAM.finditer(game.group("game"))
            }
            if not teams.get("home") or not teams.get("away"):
                continue
            fixtures.append(
                RugbyFixture(
                    played,
                    teams["home"],
                    teams["away"],
                    competitionKey,
                    rugbyRoundNormalise(htmlLib.unescape(game.group("round"))),
                    sourceName,
                )
            )
    return fixtures


NATIONS_CHAMPIONSHIP_FIRST_YEAR = 2026


def rugbyPassInternationalsParse(
    page: str, sourceName: str = "RugbyPass internationals"
) -> list[RugbyFixture]:
    """Parse the RugbyPass internationals page, which mixes competitions.

    Numbered rounds in the July and November windows from 2026 are the Nations
    Championship. Other tests are autumn or summer internationals by month.
    Anything else, such as the Six Nations, is left to its own reader.
    """
    fixtures = []
    for fixture in rugbyPassParse(page, "", sourceName):
        month = fixture.played.month
        if (
            fixture.round
            and fixture.played.year >= NATIONS_CHAMPIONSHIP_FIRST_YEAR
            and month in (7, 11)
        ):
            competition = "Nations Championship"
        elif fixture.round:
            continue
        elif month in (10, 11, 12):
            competition = "Autumn Internationals"
        elif month in (6, 7, 8):
            competition = "Summer Tour"
        else:
            continue
        fixtures.append(
            RugbyFixture(
                fixture.played,
                fixture.home,
                fixture.away,
                competition,
                fixture.round,
                sourceName,
            )
        )
    return fixtures


def _nuxtPayload(page: str) -> Optional[list]:
    match = re.search(
        r'<script[^>]*id="__NUXT_DATA__"[^>]*>(?P<data>.*?)</script>', page, re.S
    )
    if not match:
        return None
    try:
        data = json.loads(match.group("data"))
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def _nuxtResolve(data: list, value, depth: int = 0):
    """Resolve one value of a Nuxt payload, whose objects refer by index."""
    if depth > 8:
        return None
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        if not 0 <= value < len(data):
            return None
        value = data[value]
    if isinstance(value, dict):
        return {key: _nuxtResolve(data, item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        if (
            value
            and value[0] in ("Reactive", "ShallowReactive", "Ref")
            and len(value) > 1
        ):
            return _nuxtResolve(data, value[1], depth + 1)
        return [_nuxtResolve(data, item, depth + 1) for item in value]
    return value


def _nuxtName(value) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "").strip()
    return str(value or "").strip()


def gloucesterParse(
    page: str,
    competitions: dict[str, RugbyCompetition],
    sourceName: str = "gloucesterrugby.co.uk",
) -> list[RugbyFixture]:
    """Parse the fixtures embedded in a gloucesterrugby.co.uk page."""
    data = _nuxtPayload(page)
    if data is None:
        return []
    fixtures = []
    for value in data:
        if not (
            isinstance(value, dict) and "homeTeam" in value and "awayTeam" in value
        ):
            continue
        record = _nuxtResolve(data, value)
        competition = rugbyCompetitionFind(
            _nuxtName(record.get("competition")), competitions
        )
        if competition is None:
            continue
        try:
            kickOff = datetime.fromisoformat(str(record["date"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        played = kickOff.astimezone(_UK).date()
        home = _nuxtName(record.get("homeTeam"))
        away = _nuxtName(record.get("awayTeam"))
        if not home or not away:
            continue
        fixtures.append(
            RugbyFixture(
                played,
                home,
                away,
                competition.key,
                rugbyRoundNormalise(record.get("round")),
                sourceName,
            )
        )
    return fixtures


def rugbyResultsReaders() -> list[RugbyResultsReader]:
    """Return the website readers chosen on 2026-11-02 that work."""
    base = "https://www.rugbypass.com"

    def _rugbyPass(competitionKey: str):
        return lambda page, _competitions: rugbyPassParse(page, competitionKey)

    return [
        RugbyResultsReader(
            "gloucesterrugby.co.uk",
            "https://www.gloucesterrugby.co.uk/fixtures-results/",
            gloucesterParse,
        ),
        RugbyResultsReader(
            "RugbyPass PWR",
            f"{base}/premiership-womens-rugby/fixtures-results/",
            _rugbyPass("PWR"),
        ),
        RugbyResultsReader(
            "RugbyPass Premiership",
            f"{base}/premiership/fixtures-results/",
            _rugbyPass("Premiership"),
        ),
        RugbyResultsReader(
            "RugbyPass Champions Cup",
            f"{base}/european-champions-cup/fixtures-results/",
            _rugbyPass("ECC"),
        ),
        RugbyResultsReader(
            "RugbyPass internationals",
            f"{base}/internationals/fixtures-results/",
            lambda page, _competitions: rugbyPassInternationalsParse(page),
        ),
        RugbyResultsReader(
            "RugbyPass Six Nations",
            f"{base}/six-nations/fixtures-results/",
            _rugbyPass("Six Nations"),
        ),
        RugbyResultsReader(
            "RugbyPass Rugby Championship",
            f"{base}/the-rugby-championship/fixtures-results/",
            _rugbyPass("Rugby Championship"),
        ),
        RugbyResultsReader(
            "RugbyPass World Cup",
            f"{base}/rugby-world-cup/fixtures-results/",
            _rugbyPass("World Cup"),
        ),
    ]


def _fetchPage(url: str) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) organiseMyVideo"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        return response.read().decode("utf-8", errors="replace")


def rugbyResultsRefresh(
    competitions: dict[str, RugbyCompetition],
    *,
    cachePath: Optional[Path] = None,
    force: bool = False,
    readers: Optional[Iterable[RugbyResultsReader]] = None,
    fetch: Callable[[str], str] = _fetchPage,
    now: Optional[datetime] = None,
    writeText: Optional[Callable[[Path, str], None]] = None,
) -> list[RugbyFixture]:
    """Refresh stale website results and return every cached fixture.

    A failed fetch or parse keeps that source's previous results and warns.
    """
    cachePath = Path(cachePath) if cachePath is not None else rugbyResultsCachePath()
    now = now or datetime.now(timezone.utc)
    try:
        content = json.loads(cachePath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        content = {}
    sources = dict(content.get("sources") or {})
    changed = False
    for reader in readers if readers is not None else rugbyResultsReaders():
        entry = sources.get(reader.name) or {}
        try:
            fetched = datetime.fromisoformat(entry["fetched"])
        except (KeyError, TypeError, ValueError):
            fetched = None
        if not force and fetched is not None and now - fetched < RUGBY_CACHE_MAX_AGE:
            continue
        try:
            fixtures = reader.parse(fetch(reader.url), competitions)
        except Exception as error:  # a broken site must not stop filing
            logger.warning(f"rugby results not refreshed from {reader.name}: {error}")
            continue
        if not fixtures:
            logger.warning(
                f"rugby results not refreshed from {reader.name}: "
                "no fixtures found on the page"
            )
            continue
        sources[reader.name] = {
            "fetched": now.isoformat(),
            "url": reader.url,
            "fixtures": [_fixtureRecord(fixture) for fixture in fixtures],
        }
        changed = True
    if changed:
        text = json.dumps({"sources": sources}, indent=2, sort_keys=True) + "\n"
        if writeText is not None:
            writeText(cachePath, text)
        else:
            cachePath.parent.mkdir(parents=True, exist_ok=True)
            cachePath.write_text(text, encoding="utf-8")
    return (
        rugbyResultsCacheLoad(cachePath, competitions)[1] if cachePath.exists() else []
    )


def rugbyFixturesMerge(
    ownerFixtures: Iterable[RugbyFixture], fetchedFixtures: Iterable[RugbyFixture]
) -> list[RugbyFixture]:
    """Merge fixtures; the owner's file wins for the same match and day."""

    def _matchKey(fixture: RugbyFixture) -> tuple:
        teams = frozenset({rugbyTeamKey(fixture.home), rugbyTeamKey(fixture.away)})
        return (fixture.played, teams)

    merged: dict[tuple, RugbyFixture] = {}
    for fixture in fetchedFixtures:
        merged.setdefault(_matchKey(fixture), fixture)
    for fixture in ownerFixtures:
        merged[_matchKey(fixture)] = fixture
    return list(merged.values())
