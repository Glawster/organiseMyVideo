#!/usr/bin/env python3
"""Entry point: ``python -m organiseMyVideo``."""

import argparse
import json
import logging
import os
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import sys
from typing import Optional, Sequence

from organiseMyProjects.logUtils import (  # type: ignore
    drawBox,
    getLogger,
    line,
    runStart,
    setApplication,
)

from .constants import APP_CONFIG_FILE, applicationStateDirectory
from .filesystemOperations import FilesystemOperations

thisApplication = Path(__file__).parent.name
setApplication(thisApplication)
logger = getLogger(includeConsole=False)

try:
    APP_VERSION = version("organiseMyVideo")
except PackageNotFoundError:
    APP_VERSION = "0.6.0"


def _getAppConfigPath() -> Path:
    """Return the persistent application config file path."""
    return APP_CONFIG_FILE


def _loadAppConfig(configPath: Path) -> dict:
    """Return config data from *configPath*, or an empty dict when unavailable."""
    if not configPath.exists():
        return {}
    try:
        loaded = json.loads(configPath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        logger.warning("could not read app config %s: %s", configPath, error)
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _saveAppConfig(configPath: Path, config: dict) -> None:
    """Write *config* JSON data to *configPath*."""
    FilesystemOperations(dryRun=False).writeText(
        configPath,
        json.dumps(config, indent=2, sort_keys=True),
        encoding="utf-8",
        stateKind="application-state",
    )


def _persistTvdbApiKey(key: str, configPath: Path) -> Optional[str]:
    """Persist a cleaned TVDB API key and return it, or ``None`` when blank."""
    cleaned = key.strip()
    if not cleaned:
        return None
    config = _loadAppConfig(configPath)
    config["tvdb_api_key"] = cleaned
    _saveAppConfig(configPath, config)
    os.environ["ORGANISEMYVIDEO_TVDB_API_KEY"] = cleaned
    logger.value("saved TVDB API key config", configPath)
    return cleaned


def _loadTvdbApiKeyFromConfig(configPath: Path) -> None:
    """Load a saved TVDB API key into the environment when one is not set."""
    if os.environ.get("ORGANISEMYVIDEO_TVDB_API_KEY"):
        return
    config = _loadAppConfig(configPath)
    configured = config.get("tvdb_api_key")
    if isinstance(configured, str) and configured.strip():
        os.environ["ORGANISEMYVIDEO_TVDB_API_KEY"] = configured.strip()


def _configuredSource(configPath: Path) -> str:
    """Return the configured media source, falling back to the historical default."""
    config = _loadAppConfig(configPath)
    configured = config.get("source")
    if isinstance(configured, str) and configured.strip():
        return configured.strip()
    return "/mnt/video2/toFile"


def _configFolderValue(config: dict, keys: tuple[str, ...]) -> Optional[str]:
    """Return the non-blank text stored at *keys*, or None."""
    value: object = config
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def _offerConfigFolderUpdate(
    args: argparse.Namespace,
    configPath: Path,
    label: str,
    given: Optional[str],
    keys: tuple[str, ...],
) -> None:
    """Ask whether a folder given for this run should replace its config value."""
    if not given or args.quiet or getattr(args, "auto", False):
        return
    if not sys.stdin.isatty():
        return
    folder = Path(given).expanduser()
    if not folder.is_dir():
        return
    config = _loadAppConfig(configPath)
    if configPath.exists() and not config:
        # An unreadable config must not be replaced by a single value.
        return
    configured = _configFolderValue(config, keys)
    if (
        configured is not None
        and Path(configured).expanduser().resolve() == folder.resolve()
    ):
        return
    try:
        answer = input(
            f"{label} differs from config.\n"
            f"  config:   {configured or 'not set'}\n"
            f"  this run: {folder}\n"
            "Replace the config value? [y/N] "
        )
    except EOFError:
        return
    if answer.strip().casefold() not in {"y", "yes"}:
        return
    section = config
    for key in keys[:-1]:
        if not isinstance(section.get(key), dict):
            section[key] = {}
        section = section[key]
    section[keys[-1]] = str(folder)
    _saveAppConfig(configPath, config)
    logger.value("saved config value", ".".join(keys))


def _promptForTvdbApiKey(configPath: Path) -> Optional[str]:
    """Prompt the user for a TVDB API key and persist it when provided."""
    try:
        entered = input(
            "TVDB API key required for TVDB lookup. Enter key (blank to skip): "
        )
    except EOFError:
        return None
    return _persistTvdbApiKey(entered, configPath)


def _runGrokGalleryCommand(args, gallery, sessionFile: Path) -> None:
    """Run the selected Grok session or gallery operation."""
    if args.reset_grok:
        logger.doing("resetting grok session files")
        resetStats = gallery.resetGrokConfig()
        deletedList = (
            "\n".join(f"  {path}" for path in resetStats["deleted"]) or "  (none)"
        )
        notFoundList = (
            "\n".join(f"  {path}" for path in resetStats["notFound"]) or "  (none)"
        )
        summary = f"""RESET GROK SUMMARY
Deleted:
{deletedList}
Not found:
{notFoundList}
"""
        drawBox(summary)
        return
    if args.import_firefox_session:
        logger.doing("importing grok firefox session")
        ok = gallery.importFirefoxSession()
        if ok:
            summary = (
                f"FIREFOX SESSION IMPORTED\n"
                f"  Session file: {sessionFile}\n\n"
                f"Run 'organiseMyVideo grok --scan --confirm' to download media."
            )
        else:
            summary = (
                "FIREFOX SESSION IMPORT FAILED\n\n"
                "Make sure you are logged into grok.com in Firefox,\n"
                "then run 'organiseMyVideo grok --import-firefox' again."
            )
        drawBox(summary)
        return
    logger.doing("downloading generated grok.com imagine media")
    grokStats = gallery.downloadGeneratedMedia()
    summary = f"""GROK SUMMARY
Generated assets: {grokStats['assetsFound']}
Files handled:    {grokStats['downloaded']}
Already present:  {grokStats['skipped']}
Errors:           {grokStats['errors']}
Session file:     {sessionFile}
  (use 'organiseMyVideo grok --reset --confirm' to force re-login)
"""
    drawBox(summary)


def _getSummaryReportPath(sourcePath: str, mode: str) -> Path:
    """Return the summary-report path for auto/rescan runs."""
    del sourcePath, mode
    return (
        applicationStateDirectory() / f"summary.{datetime.now().strftime('%Y%m%d')}.txt"
    )


_LEGACY_FLAG_COMMANDS = {
    "--clean": "media clean",
    "--rescan": "library rescan",
    "--torrent": "torrent maintain",
}
_PUBLIC_COMMANDS = {"media", "library", "torrent"}
_BUILT_IN_SOURCE = "/mnt/video2/toFile"
_ROOT_VALUE_FLAGS = {"-s", "--source", "--key"}


def _buildSharedFlags(suppressDefaults: bool = False) -> argparse.ArgumentParser:
    """Return flags shared by the organiser and grok subcommands."""
    shared = argparse.ArgumentParser(
        add_help=False,
        argument_default=(argparse.SUPPRESS if suppressDefaults else None),
    )
    shared.add_argument(
        "-y",
        "--confirm",
        "--y",
        dest="confirm",
        action="store_true",
        help="confirm execution — actually make changes (default is dry-run)",
    )
    shared.add_argument(
        "--debug",
        action="store_true",
        help="enable debug-level logging",
    )
    shared.add_argument("--quiet", action="store_true", help="show errors only")
    return shared


def _addSourceArguments(
    parser: argparse.ArgumentParser, *, default: Optional[str], sourceHelp: str
) -> None:
    """Add the positional staging source and its ``-s`` equivalent."""
    parser.add_argument(
        "source", nargs="?", default=default, metavar="SOURCE", help=sourceHelp
    )
    parser.add_argument(
        "-s",
        "--source",
        dest="sourceOverride",
        metavar="PATH",
        help="same as SOURCE, and takes precedence over it",
    )


def _misplacedLegacyFlag(argv: Sequence[str]) -> Optional[tuple[str, str]]:
    """Return a legacy flag given after a command, and the command replacing it."""
    values = list(argv)
    commandIndex = next(
        (
            index
            for index, value in enumerate(values)
            if value in _PUBLIC_COMMANDS
            and (index == 0 or values[index - 1] not in _ROOT_VALUE_FLAGS)
        ),
        None,
    )
    if commandIndex is None:
        return None
    for value in values[commandIndex + 1 :]:
        if value in _LEGACY_FLAG_COMMANDS:
            return value, _LEGACY_FLAG_COMMANDS[value]
    return None


def buildParser(*, internalCamera: bool = False) -> argparse.ArgumentParser:
    """Return the public CLI parser, including the grok subcommand."""
    parser = argparse.ArgumentParser(
        description="Organize video files into movies and TV show directories",
        parents=[_buildSharedFlags()],
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {APP_VERSION}"
    )
    parser.add_argument(
        "-s",
        "--source",
        default="/mnt/video2/toFile",
        help="Source directory containing files to organize (default: /mnt/video2/toFile)",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="run without prompts and append a dated text summary in the application directory",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--refresh",
        dest="refresh_metadata_library",
        action="store_true",
        help="rebuild the saved metadata library from storage before processing",
    )
    parser.add_argument(
        "--rescan",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--movie",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--video",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--torrent",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--key",
        help="TVDB API key to save to ~/.config/organiseMyVideo/config.json",
    )
    parser.set_defaults(
        curses=True,
        grok=False,
        import_firefox_session=False,
        reset_grok=False,
    )
    subparsers = parser.add_subparsers(dest="command")
    mediaParser = subparsers.add_parser("media", help="organise or clean staged media")
    mediaSub = mediaParser.add_subparsers(
        dest="mediaAction", metavar="ACTION", required=True
    )
    mediaLocate = mediaSub.add_parser(
        "locate",
        parents=[_buildSharedFlags(True)],
        help="locate catalogued movies or TV shows",
    )
    locateSelectors = mediaLocate.add_mutually_exclusive_group()
    locateSelectors.add_argument(
        "--show",
        help=(
            "TV show to locate (case-insensitive exact or partial match); "
            "omit to list every catalogued show"
        ),
    )
    locateSelectors.add_argument(
        "--movie",
        help="Movie title to locate (case-insensitive exact or partial match)",
    )
    mediaOrganise = mediaSub.add_parser(
        "organise", parents=[_buildSharedFlags(True)], help="organise staged media"
    )
    _addSourceArguments(
        mediaOrganise,
        default=None,
        sourceHelp='staging folder to organise (default: "source" in config.json)',
    )
    mediaOrganise.add_argument(
        "--auto",
        action="store_true",
        help="run without prompts and append a dated text summary",
    )
    mediaOrganise.add_argument(
        "--refresh",
        dest="refresh_metadata_library",
        action="store_true",
        help="rebuild the saved metadata library from storage first",
    )
    mediaOrganise.add_argument(
        "--merge",
        action="store_true",
        help="merge provider-identified duplicate TV and movie folders into the most complete existing folder",
    )
    mediaOrganise.add_argument(
        "--replace",
        action="store_true",
        help=(
            "with --auto, replace a library movie file with a newly staged copy "
            "of the same film without asking; an interactive run asks before "
            "each replacement either way"
        ),
    )
    mediaOrganise.add_argument(
        "--adult",
        action="store_true",
        help=(
            "rename adult scenes to 'Studio - yymmdd - Performers - Title' and "
            "file them by studio (default source: storage_locations.adultSource "
            "or /mnt/video/toMove)"
        ),
    )
    mediaOrganise.add_argument(
        "--rugby",
        action="store_true",
        help=(
            "file rugby matches into the rugby store as "
            "'<competition>/<season>/<date> <Home> v <Away> - <Competition> <Round>', "
            "using fixtures from rugbyFixtures.json and cached website results"
        ),
    )
    mediaOrganise.add_argument(
        "--refresh-results",
        dest="refreshResults",
        action="store_true",
        help="with --rugby, fetch website results now, even if the cache is recent",
    )
    mediaOrganise.add_argument(
        "--fixture",
        dest="fixtures",
        metavar="FIXTURE",
        action="append",
        default=[],
        help=(
            "with --rugby, a fixture to use for a held match, written "
            "'YYYY-MM-DD Home v Away - Competition [Round]'; may be repeated"
        ),
    )
    mediaOrganise.add_argument(
        "--destination",
        metavar="PATH",
        default=None,
        help=(
            "with --adult, the folder to file into (default: "
            "storage_locations.adultDestination or /mnt/myVideo/decrypted/Pron/toMove); "
            "with --rugby, the rugby store (default: storage_locations.rugbyStore "
            "or /mnt/raid/Rugby)"
        ),
    )
    mediaOrganise.add_argument(
        "--tidy",
        action="store_true",
        help=(
            "with --adult, rename what is already in the destination, removing "
            "or substituting the words in DESTINATION/adultTitleWords.json, instead of filing"
        ),
    )
    mediaClean = mediaSub.add_parser(
        "clean",
        parents=[_buildSharedFlags(True)],
        help="clean incoming/staging source names and empty folders",
        description=(
            "Clean only the incoming/staging folder. A folder that is, contains or "
            "lies inside a movie or TV store is refused."
        ),
    )
    _addSourceArguments(
        mediaClean,
        default=None,
        sourceHelp='staging folder to clean (default: "source" in config.json)',
    )
    mediaScan = mediaSub.add_parser(
        "scan",
        parents=[_buildSharedFlags(True)],
        help="scan existing movie and TV libraries",
    )
    mediaScan.add_argument(
        "-s",
        "--source",
        default=None,
        help="override the media source stored in application config",
    )
    mediaScan.add_argument(
        "--show",
        help="limit TV scanning/repair to matching show folders across all TV roots",
    )
    mediaScan.add_argument(
        "--all",
        dest="scan_all",
        action="store_true",
        help="perform the full movie/TV integrity scan, including every TV episode",
    )

    libraryParser = subparsers.add_parser("library", help="maintain media libraries")
    librarySub = libraryParser.add_subparsers(
        dest="libraryAction", metavar="ACTION", required=True
    )
    libraryRescan = librarySub.add_parser(
        "rescan", parents=[_buildSharedFlags(True)], help="rescan movie and TV metadata"
    )
    _addSourceArguments(
        libraryRescan,
        default=None,
        sourceHelp='staging folder (default: "source" in config.json)',
    )
    libraryRescan.add_argument(
        "--target", choices=("both", "movies", "tv"), default="both"
    )

    torrentParser = subparsers.add_parser("torrent", help="maintain torrent downloads")
    torrentSub = torrentParser.add_subparsers(
        dest="torrentAction", metavar="ACTION", required=True
    )
    torrentMaintain = torrentSub.add_parser(
        "maintain",
        parents=[_buildSharedFlags(True)],
        help="remove obsolete torrent files",
    )
    _addSourceArguments(
        torrentMaintain,
        default=None,
        sourceHelp='staging folder (default: "source" in config.json)',
    )
    torrentMaintain.add_argument("--clean-names", action="store_true")

    if internalCamera:
        cameraParser = subparsers.add_parser(
            "camera",
            help="inventory camera SD cards or import camera media",
        )
        cameraSub = cameraParser.add_subparsers(dest="cameraAction", required=True)
        cameraInventory = cameraSub.add_parser(
            "inventory",
            parents=[_buildSharedFlags(True)],
            help="catalogue a numbered camera SD card",
        )
        cameraInventory.add_argument(
            "inventorySource",
            nargs="?",
            metavar="SOURCE",
            help="mounted card or copied card directory",
        )
        cameraInventory.add_argument(
            "--card",
            type=int,
            help="numeric ID assigned to this SD card (required on first scan)",
        )
        cameraInventory.add_argument(
            "--reassign",
            action="store_true",
            help="allow --card to replace an existing on-card ID (requires --confirm)",
        )
        cameraInventory.add_argument(
            "--brand",
            help="SD card brand to store on the card, for example SanDisk",
        )
        cameraImport = cameraSub.add_parser(
            "import",
            parents=[_buildSharedFlags(True)],
            help="plan or import supported camera media",
        )
        cameraImport.add_argument(
            "-s",
            "--source",
            dest="importSource",
            required=True,
            metavar="SOURCE",
            help="mounted card or copied card directory",
        )
        cameraImport.add_argument(
            "--gopro-destination",
            help="override the configured GoPro archive destination",
        )
        cameraImport.add_argument(
            "--drone-destination",
            help="override the configured Drone archive destination",
        )
        cameraImport.add_argument(
            "--dashcam-destination",
            help="override the configured Dashcam archive destination",
        )
        cameraImport.add_argument(
            "--photo-destination",
            help="override the configured photo archive root for SLR stills",
        )
        cameraImport.add_argument(
            "--video-destination",
            help="override the configured home-video root for SLR clips",
        )
        cameraImport.add_argument(
            "--manifest-directory",
            help="override the camera-import manifest directory",
        )
        cameraImport.add_argument(
            "--include-gopro-companions",
            action="store_true",
            help="retain GoPro LRV and THM helper files",
        )

    else:
        from .cameraCli import _cameraParserBuild

        subparsers.add_parser(
            "camera",
            parents=[_cameraParserBuild(inheritedGlobals=True)],
            add_help=False,
            help="manage camera cards and capture times",
        )

    grokParser = subparsers.add_parser(
        "grok",
        parents=[_buildSharedFlags(True)],
        help="import a Firefox session, reset it, or scan Grok Imagine media",
    )
    grokActions = grokParser.add_mutually_exclusive_group(required=True)
    grokActions.add_argument(
        "--import-firefox",
        dest="import_firefox_session",
        action="store_true",
        help="import the grok.com session from Firefox",
    )
    grokActions.add_argument(
        "--reset",
        dest="reset_grok",
        action="store_true",
        help="quarantine the saved grok.com session files",
    )
    grokActions.add_argument(
        "--scan",
        dest="grok",
        action="store_true",
        help="scan and download this account's generated Imagine media",
    )
    return parser


def _normalizeArguments(args: argparse.Namespace) -> argparse.Namespace:
    """Map canonical commands onto the established workflow argument shape."""
    # Keep optional source aliases independent of positional argparse defaults.
    if getattr(args, "sourceOverride", None) is not None:
        args.source = args.sourceOverride
    command = getattr(args, "command", None)
    if command == "media":
        args.clean = args.mediaAction == "clean"
        if args.mediaAction == "scan":
            args.rescan = True
            args.movie = False
            args.video = False
    elif command == "library":
        args.rescan = True
        args.movie = args.target == "movies"
        args.video = args.target == "tv"
    elif command == "torrent":
        args.torrent = True
        args.clean = bool(args.clean_names)
    return args


def _validateArguments(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Reject conflicting modes and invalid canonical source paths."""
    legacyModes = sum(
        bool(value)
        for value in (
            args.rescan,
            args.torrent,
            args.grok,
            args.import_firefox_session,
            args.reset_grok,
        )
    )
    if legacyModes > 1:
        parser.error("select only one workflow mode")
    if args.command and legacyModes:
        canonicalLegacyMode = (
            (args.command == "library" and args.rescan)
            or (args.command == "torrent" and args.torrent)
            or (
                args.command == "grok"
                and (args.grok or args.import_firefox_session or args.reset_grok)
            )
            or (
                args.command == "media"
                and getattr(args, "mediaAction", None) == "scan"
                and args.rescan
            )
        )
        if not canonicalLegacyMode:
            parser.error("do not combine a canonical command with a legacy mode flag")
    if args.command == "camera":
        if getattr(args, "cameraAction", None) == "inventory":
            cardId = getattr(args, "card", None)
            inventorySource = getattr(args, "inventorySource", None)
            if cardId is not None and cardId < 1:
                parser.error("--card must be a positive integer")
            if getattr(args, "reassign", False):
                if not inventorySource:
                    parser.error("--reassign requires SOURCE")
                if cardId is None or cardId < 1:
                    parser.error("--reassign requires --card with the new ID")
            if not inventorySource and (cardId is None or cardId < 1):
                parser.error("--card is required when SOURCE is omitted")
            if inventorySource:
                sourcePath = Path(inventorySource).expanduser()
                if not sourcePath.is_dir():
                    parser.error(f"source directory does not exist: {sourcePath}")
                args.inventorySource = str(sourcePath)
        return
    if args.command == "media" and args.mediaAction == "locate":
        return
    if args.command == "media" and args.mediaAction == "organise":
        _validateRugbyArguments(parser, args)
        _validateAdultArguments(parser, args)
        unattended = args.adult or args.rugby or args.auto
        if not unattended and not _stdinIsTerminal():
            # Filing asks questions; without a terminal it would stop at the first.
            parser.error(
                "media organise asks questions and needs a terminal; "
                "add --auto to run unattended"
            )
    if args.command in {"media", "library", "torrent"} and not args.source:
        args.source = _configuredSource(_getAppConfigPath())
    if args.command in {"media", "library", "torrent"}:
        sourcePath = Path(args.source).expanduser()
        if not sourcePath.is_dir():
            parser.error(
                f"source directory does not exist: {sourcePath} "
                '(give a staging folder with -s PATH, or set "source" in '
                f"{_getAppConfigPath()})"
            )
        args.source = str(sourcePath)


def _stdinIsTerminal() -> bool:
    """Return True when standard input can answer interactive prompts."""
    isTerminal = getattr(sys.stdin, "isatty", None)
    return bool(callable(isTerminal) and isTerminal())


_ADULT_SOURCE_KEY = "adultSource"
_ADULT_DESTINATION_KEY = "adultDestination"


def _adultStorage(key: str, fallback: str) -> str:
    """Return a configured adult storage folder, or *fallback*."""
    storage = _loadAppConfig(_getAppConfigPath()).get("storage_locations", {})
    value = storage.get(key) if isinstance(storage, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else fallback


_RUGBY_SOURCE_KEY = "rugbySource"
_RUGBY_STORE_KEY = "rugbyStore"


def _validateRugbyArguments(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Reject invalid --rugby combinations and fill in its store and source."""
    from .rugbyFiling import DEFAULT_RUGBY_STORE

    if not getattr(args, "rugby", False):
        if getattr(args, "refreshResults", False):
            parser.error("--refresh-results is only used with --rugby")
        if getattr(args, "fixtures", None):
            parser.error("--fixture is only used with --rugby")
        return
    for flag, attribute in (
        ("--merge", "merge"),
        ("--replace", "replace"),
        ("--adult", "adult"),
        ("--tidy", "tidy"),
    ):
        if getattr(args, attribute, False):
            parser.error(f"--rugby cannot be combined with {flag}")
    store = args.destination or _adultStorage(_RUGBY_STORE_KEY, DEFAULT_RUGBY_STORE)
    storePath = Path(store).expanduser()
    if not storePath.is_dir():
        parser.error(f"rugby store does not exist: {storePath}")
    args.rugbyStore = str(storePath)
    args.destination = None
    if args.source is None:
        configured = _adultStorage(_RUGBY_SOURCE_KEY, "")
        args.source = configured or None


def _validateAdultArguments(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Reject invalid --adult combinations and fill in its default folders."""
    from .adultFiling import DEFAULT_ADULT_DESTINATION, DEFAULT_ADULT_SOURCE

    if not getattr(args, "adult", False):
        if getattr(args, "destination", None) and not getattr(args, "rugby", False):
            parser.error("--destination is only used with --adult or --rugby")
        if getattr(args, "tidy", False):
            parser.error("--tidy is only used with --adult")
        return
    if getattr(args, "merge", False):
        parser.error("--adult cannot be combined with --merge")
    if getattr(args, "replace", False):
        parser.error("--adult cannot be combined with --replace")
    # --adult has its own source and destination config values, separate from
    # the movie/TV "source", which is filled in only after this.
    sourceGiven = args.source is not None
    args.adultSourceGiven = args.source if sourceGiven else None
    args.adultDestinationGiven = args.destination
    if not sourceGiven:
        args.source = _adultStorage(_ADULT_SOURCE_KEY, DEFAULT_ADULT_SOURCE)
    if not args.destination:
        args.destination = _adultStorage(
            _ADULT_DESTINATION_KEY, DEFAULT_ADULT_DESTINATION
        )
    destination = Path(args.destination).expanduser()
    if not destination.is_dir():
        parser.error(f"destination directory does not exist: {destination}")
    args.destination = str(destination)
    if args.tidy:
        if sourceGiven:
            parser.error("--tidy works on the destination; do not give SOURCE")
        # Tidy never reads the source, so it must not depend on it existing.
        args.source = args.destination


def _adultConfigList(config: dict, key: str) -> list[str]:
    """Return the text entries of the config list *key*, ignoring anything else."""
    values = config.get(key, [])
    if not isinstance(values, list):
        return []
    return [value for value in values if isinstance(value, str)]


def _adultTitleWordsPath(config: dict, destination: Path) -> Path:
    """Return the title words file: adultTitleWordsFile, or in the destination."""
    from .adultTitleWords import ADULT_TITLE_WORDS_FILE

    configured = config.get("adultTitleWordsFile")
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip()).expanduser()
    return destination / ADULT_TITLE_WORDS_FILE


def _adultTitleWordsLoad(path: Path) -> dict[str, str]:
    """Return {word: replacement} from *path*; a JSON list removes each word.

    A missing file means no words. A file that cannot be read or has the wrong
    shape raises ``ValueError`` so a typo never silently disables the list.
    """
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read title words file {path}: {error}") from error
    if isinstance(value, list):
        value = {word: "" for word in value}
    if not isinstance(value, dict):
        raise ValueError(f"title words file must hold a JSON object or list: {path}")
    return {
        word: replacement if isinstance(replacement, str) else ""
        for word, replacement in value.items()
        if isinstance(word, str)
    }


def _runAdultTidy(args: argparse.Namespace, dryRun: bool, words: dict[str, str]) -> int:
    """Substitute configured words in names already in the destination (REQ-047)."""
    from .adultTitleWords import adultTidyRun

    logger.value("destination directory", args.destination)
    if not words:
        logger.warning("no title words configured; nothing to tidy")
        return 0
    logger.doing("tidying adult destination names")
    stats = adultTidyRun(Path(args.destination), words, dryRun=dryRun)
    renamedLabel = "To rename:" if dryRun else "Renamed:  "
    drawBox(f"""ADULT TIDY SUMMARY
{renamedLabel}      {stats.renamed}
Conflicts:      {stats.conflicts}
Would be empty: {stats.emptied}
Errors:         {stats.errors}
""")
    return 1 if stats.errors else 0


def _runAdultWorkflow(args: argparse.Namespace, dryRun: bool) -> int:
    """File adult scenes (REQ-046), or tidy destination names (REQ-047)."""
    from .adultFiling import adultFilingRun

    configPath = _getAppConfigPath()
    # Offer to remember folders given for this run, as media organise does.
    for label, given, key in (
        ("Adult source", args.adultSourceGiven, _ADULT_SOURCE_KEY),
        ("Adult destination", args.adultDestinationGiven, _ADULT_DESTINATION_KEY),
    ):
        _offerConfigFolderUpdate(
            args, configPath, label, given, ("storage_locations", key)
        )
    config = _loadAppConfig(configPath)
    wordsPath = _adultTitleWordsPath(config, Path(args.destination))
    try:
        words = _adultTitleWordsLoad(wordsPath)
    except ValueError as error:
        logger.error("%s", error)
        return 2
    logger.value("title words file", wordsPath)
    if args.tidy:
        return _runAdultTidy(args, dryRun, words)
    logger.value("source directory", args.source)
    logger.value("destination directory", args.destination)
    logger.doing("filing adult scenes")
    try:
        stats = adultFilingRun(
            Path(args.source),
            Path(args.destination),
            dryRun=dryRun,
            knownPerformers=_adultConfigList(config, "adultPerformers"),
            titleWords=words,
        )
    except ValueError as error:
        logger.error("%s", error)
        return 2
    movedLabel = "To move:" if dryRun else "Moved:  "
    drawBox(f"""ADULT FILING SUMMARY
{movedLabel}        {stats.moved}
Unparsed:       {stats.unparsed}
Conflicts:      {stats.conflicts}
Folders kept:   {stats.foldersKept}
Errors:         {stats.errors}
""")
    return 1 if stats.errors else 0


def _runRugbyWorkflow(args: argparse.Namespace, dryRun: bool) -> int:
    """File rugby matches into the rugby store (REQ-041)."""
    from .rugbyFiling import rugbyFilingRun
    from .rugbyFixtures import (
        RUGBY_FIXTURES_FILE,
        rugbyCompetitionsLoad,
        rugbyFixtureFromText,
        rugbyFixturesFileLoad,
        rugbyFixturesMerge,
        rugbyResultsRefresh,
    )

    config = _loadAppConfig(_getAppConfigPath())
    competitions = rugbyCompetitionsLoad(config)
    teamNames = config.get("rugbyTeamNames") or {}
    fixturesPath = Path(
        config.get("rugbyFixturesFile") or RUGBY_FIXTURES_FILE
    ).expanduser()
    ownerFixtures = rugbyFixturesFileLoad(fixturesPath, competitions)
    for text in args.fixtures:
        fixture = rugbyFixtureFromText(text, competitions)
        if fixture is None:
            logger.error(
                f"fixture not understood: {text!r}; write it as "
                "'YYYY-MM-DD Home v Away - Competition [Round]'"
            )
            return 2
        ownerFixtures.append(fixture)
    logger.value("source directory", args.source)
    logger.value("rugby store", args.rugbyStore)
    logger.value("fixtures file", fixturesPath)
    logger.doing("reading rugby results")
    fetched = rugbyResultsRefresh(competitions, force=args.refreshResults)
    fixtures = rugbyFixturesMerge(ownerFixtures, fetched)
    logger.info(
        f"rugby fixtures: {len(ownerFixtures)} from the fixtures file or command "
        f"line, {len(fetched)} from website results"
    )
    logger.doing("filing rugby matches")
    try:
        stats = rugbyFilingRun(
            Path(args.source),
            Path(args.rugbyStore),
            fixtures,
            competitions,
            dryRun=dryRun,
            teamNames=teamNames,
        )
    except ValueError as error:
        logger.error("%s", error)
        return 2
    movedLabel = "To file:" if dryRun else "Filed:"
    drawBox(f"""RUGBY FILING SUMMARY
{movedLabel:<17}{stats.moved}
{'Held for review:':<17}{stats.held}
{'Damaged:':<17}{stats.damaged}
{'Not rugby:':<17}{stats.notRugby}
{'Duplicates:':<17}{stats.duplicates}
{'Conflicts:':<17}{stats.conflicts}
{'Failed:':<17}{stats.failed}
""")
    return 1 if stats.failed else 0


def _loggingLevel(args: argparse.Namespace) -> int:
    """Return the requested process logging level."""
    if args.quiet:
        return logging.ERROR
    if args.debug:
        return logging.DEBUG
    return logging.INFO


def _configureLogging(args: argparse.Namespace, dryRun: bool) -> None:
    """Configure the established application logger for CLI execution."""
    global logger
    logger = getLogger(
        includeConsole=True,
        dryRun=dryRun,
        level=_loggingLevel(args),
    )


def _selectedMode(args: argparse.Namespace) -> str:
    """Return the normalized organiser workflow mode."""
    if args.torrent:
        return "torrent"
    if args.rescan:
        return "rescan"
    if args.clean:
        return "clean"
    if getattr(args, "merge", False):
        return "merge"
    return "process"


def _runCameraImportWorkflow(args: argparse.Namespace, dryRun: bool) -> int:
    """Run camera media import through the public application service."""

    from . import constants
    from .cameraImport import cameraImportRun, cameraImportSummary

    configPath = _getAppConfigPath()
    for label, given, key in (
        ("GoPro destination", args.gopro_destination, "gopro"),
        ("Drone destination", args.drone_destination, "drone"),
        ("Dashcam destination", args.dashcam_destination, "dashcam"),
        ("Photo destination", args.photo_destination, "photos"),
        ("Video destination", args.video_destination, "homeVideo"),
    ):
        _offerConfigFolderUpdate(
            args, configPath, label, given, ("storage_locations", key)
        )
    config = _loadAppConfig(configPath)
    configuredStorage = config.get("storage_locations", {})
    if not isinstance(configuredStorage, dict):
        configuredStorage = {}
    homeVideoRoot = Path("/mnt/myVideo/Video")
    goproDestination = Path(
        args.gopro_destination
        or configuredStorage.get("gopro")
        or homeVideoRoot / "GoPro"
    )
    droneDestination = Path(
        args.drone_destination
        or configuredStorage.get("drone")
        or homeVideoRoot / "Drone"
    )
    dashcamDestination = Path(
        args.dashcam_destination
        or configuredStorage.get("dashcam")
        or homeVideoRoot / "Dashcam"
    )
    photoDestination = Path(
        args.photo_destination
        or configuredStorage.get("photos")
        or configuredStorage.get("photo")
        or "/mnt/myPictures"
    )
    videoDestination = Path(
        args.video_destination
        or configuredStorage.get("homeVideo")
        or configuredStorage.get("videoByDate")
        or homeVideoRoot
    )
    manifestDirectory = Path(
        args.manifest_directory
        or constants.applicationStateDirectory() / "cameraImports"
    )
    logger.value("mode", "camera-import")
    logger.value("source directory", args.importSource)
    try:
        result = cameraImportRun(
            source=Path(args.importSource),
            goproDestination=goproDestination,
            droneDestination=droneDestination,
            dashcamDestination=dashcamDestination,
            photoDestination=photoDestination,
            videoDestination=videoDestination,
            manifestDirectory=manifestDirectory,
            dryRun=dryRun,
            includeGoproCompanions=bool(args.include_gopro_companions),
        )
    except (OSError, RuntimeError, ValueError) as error:
        logger.error("%s", error)
        return 1
    drawBox(cameraImportSummary(result))
    return 1 if result.failed else 0


def _runCameraWorkflow(args: argparse.Namespace, dryRun: bool) -> int:
    """Run camera-card inventory through the Python application service."""

    from . import constants
    from .cameraInventory import cameraInventoryRun, cameraInventorySummary

    logger.value("mode", "camera-inventory")
    source = getattr(args, "inventorySource", None)
    sourcePath = Path(source) if source else None
    try:
        record = cameraInventoryRun(
            cardId=args.card,
            source=sourcePath,
            dryRun=dryRun,
            databasePath=constants.CAMERA_INVENTORY_DATABASE,
            reassign=bool(getattr(args, "reassign", False)),
            brand=getattr(args, "brand", None),
        )
    except PermissionError as error:
        logger.error(
            f"camera inventory permission denied: {error.filename or sourcePath}; "
            "select the card mount itself and check its write permissions"
        )
        return 1
    except (OSError, RuntimeError, ValueError) as error:
        logger.error("%s", error)
        return 1
    persisted = True if sourcePath is None else not dryRun
    drawBox(
        cameraInventorySummary(
            record,
            persisted=persisted,
            databasePath=constants.CAMERA_INVENTORY_DATABASE,
        )
    )
    return 0


def _runGalleryWorkflow(args: argparse.Namespace, dryRun: bool) -> int:
    """Run a normalized legacy-gallery action."""
    from .grokGallery import GROK_SESSION_FILE, GrokGallery

    gallery = GrokGallery(dryRun=dryRun)
    logger.value("mode", "grok-gallery")
    try:
        _runGrokGalleryCommand(args, gallery, GROK_SESSION_FILE)
    except RuntimeError as error:
        logger.error("%s", error)
        return 1
    return 0


def _mergeSummary(stats, *, label: str) -> str:
    """Return the terminal summary for one library merge run."""

    return f"""{label} MERGE SUMMARY
Groups found:        {stats.groupsFound}
Groups merged:       {stats.groupsMerged}
Identity conflicts:  {stats.identityConflicts}
Files moved:         {stats.filesMoved}
Directories moved:   {stats.directoriesMoved}
Directories removed: {stats.directoriesRemoved}
Duplicates kept:     {stats.duplicates}
Conflicts kept:      {stats.conflicts}
Errors:              {stats.errors}
"""


def _seasonSummary(stats, *, label: str) -> str:
    """Return the terminal summary for TV library-folder normalisation."""

    return f"""{label} SUMMARY
Folders renamed:     {stats.renamed}
Files moved:         {stats.filesMoved}
Directories removed: {stats.directoriesRemoved}
Duplicates kept:     {stats.duplicates}
Conflicts kept:      {stats.conflicts}
Errors:              {stats.errors}
"""


def _retiredRootKinds(organizer) -> frozenset[str]:
    """Return the storage kinds whose root list the configuration states."""

    configuredKinds = getattr(organizer, "configuredStorageKinds", None)
    return frozenset(configuredKinds()) if callable(configuredKinds) else frozenset()


def _normaliseSeasonFolders(organizer, dryRun: bool, *, refreshCatalogue: bool):
    """Canonicalise TV show and season folder names and optionally refresh TV paths."""

    from .mediaCatalogue import MediaCatalogue
    from .seasonFolders import SeasonFolderStats, normaliseTvSeasonFolders
    from .showFolders import normaliseMovieFolderNames, normaliseTvShowFolderNames

    storageLocations = organizer.scanStorageLocations()
    if not isinstance(storageLocations, (tuple, list)) or len(storageLocations) != 2:
        # A malformed discovery result cannot be used safely. This is principally
        # useful for lightweight mocked organizers, while keeping production
        # behaviour explicit rather than attempting to infer locations.
        logger.debug("skipping TV folder normalisation: storage locations unavailable")
        return SeasonFolderStats()

    movieDirs, videoDirs = storageLocations
    filesystem = FilesystemOperations(dryRun=dryRun)
    showStats = normaliseTvShowFolderNames(
        videoDirs,
        filesystem=filesystem,
        dryRun=dryRun,
    )
    drawBox(_seasonSummary(showStats, label="TV SHOW FOLDER"))
    movieFolderStats = normaliseMovieFolderNames(
        movieDirs,
        filesystem=filesystem,
        dryRun=dryRun,
    )
    drawBox(_seasonSummary(movieFolderStats, label="MOVIE FOLDER"))
    seasonStats = normaliseTvSeasonFolders(
        videoDirs,
        filesystem=filesystem,
        dryRun=dryRun,
    )
    drawBox(_seasonSummary(seasonStats, label="SEASON FOLDER"))
    changed = showStats.changed or movieFolderStats.changed or seasonStats.changed
    if not dryRun and refreshCatalogue and changed:
        logger.doing("refreshing media catalogue after folder normalisation")
        MediaCatalogue().catalogueReplaceFromStorage(
            movieDirs,
            videoDirs,
            replaceMovies=True,
            replaceTv=True,
            retiredRootKinds=_retiredRootKinds(organizer),
        )
    combined = SeasonFolderStats(
        renamed=showStats.renamed + movieFolderStats.renamed + seasonStats.renamed,
        filesMoved=showStats.filesMoved
        + movieFolderStats.filesMoved
        + seasonStats.filesMoved,
        directoriesRemoved=showStats.directoriesRemoved
        + movieFolderStats.directoriesRemoved
        + seasonStats.directoriesRemoved,
        duplicates=showStats.duplicates
        + movieFolderStats.duplicates
        + seasonStats.duplicates,
        conflicts=showStats.conflicts
        + movieFolderStats.conflicts
        + seasonStats.conflicts,
        errors=showStats.errors + movieFolderStats.errors + seasonStats.errors,
    )
    return combined


def _runOrganizerWorkflow(args: argparse.Namespace, dryRun: bool) -> int:
    """Construct the domain organizer and dispatch one normalized workflow."""
    configPath = _getAppConfigPath()
    if args.key is not None:
        if not _persistTvdbApiKey(args.key, configPath):
            logger.warning("blank TVDB API key provided; not saving")
    else:
        _loadTvdbApiKeyFromConfig(configPath)

    selectedMode = _selectedMode(args)
    # Compatibility confirmation must never enable scan mutations.
    if selectedMode == "rescan":
        dryRun = True
    logger.value("source directory", args.source)
    displayMode = "scan" if selectedMode == "rescan" else selectedMode
    logger.value("mode", displayMode)
    logger.doing("initializing video organizer")
    from . import VideoOrganizer

    organizer = VideoOrganizer(
        sourceDir=args.source,
        dryRun=dryRun,
        refreshMetadataLibrary=args.refresh_metadata_library,
        useCurses=True,
    )
    organizer.tvdbApiKeyPrompt = (
        (lambda: _promptForTvdbApiKey(configPath))
        if selectedMode == "process" and not args.auto
        else None
    )
    if args.auto or selectedMode == "rescan":
        organizer.summaryReportPath = _getSummaryReportPath(args.source, selectedMode)
        organizer.summaryReportMode = selectedMode
    logger.done("video organizer initialized")

    # The built-in default was not chosen by the owner, and a source overlapping
    # a library store is never a staging folder worth remembering.
    if args.source != _BUILT_IN_SOURCE and organizer.sourceLibraryOverlap() is None:
        _offerConfigFolderUpdate(args, configPath, "Source", args.source, ("source",))

    if args.torrent:
        logger.doing("running torrent maintenance")
        torrentDir = organizer.sourceDir.parent / "Downloads"
        nameStats = {"renamed": 0, "skipped": 0, "errors": 0}
        if args.clean:
            nameStats = organizer.cleanTorrentNames(torrentDir=torrentDir)
        removeStats = organizer.removeTorrentsInLibrary(torrentDir=torrentDir)
        drawBox(f"""TORRENT SUMMARY
Torrents deleted: {removeStats['deleted']}
Torrents kept:    {removeStats['skipped']}
Delete errors:    {removeStats['errors']}
Names renamed:    {nameStats['renamed']}
Names skipped:    {nameStats['skipped']}
Rename errors:    {nameStats['errors']}
""")
    elif args.clean:
        logger.doing("running clean mode")
        nameStats = organizer.cleanNames()
        cleanStats = organizer.cleanEmptyFolders()
        drawBox(f"""CLEAN SUMMARY
Names renamed:   {nameStats['renamed']}
Name errors:     {nameStats['errors']}
Folders removed: {cleanStats['removed']}
Folders kept:    {cleanStats['skipped']}
Folder errors:   {cleanStats['errors']}
""")
    elif args.rescan:
        showFilter = getattr(args, "show", None)
        canonicalScan = (
            getattr(args, "command", None) == "media"
            and getattr(args, "mediaAction", None) == "scan"
        )
        target = (
            "tv"
            if showFilter
            else (
                "movies"
                if args.movie and not args.video
                else "tv" if args.video and not args.movie else "both"
            )
        )
        deepScan = bool(getattr(args, "scan_all", False)) if canonicalScan else True
        logger.doing(f"running scan mode ({target})")
        organizer.resetLibraryMetadata(
            target=target,
            showFilter=showFilter,
            deepScan=deepScan,
        )
    elif getattr(args, "merge", False):
        from .mediaCatalogue import MediaCatalogue
        from .mediaMerge import mergeDuplicateMovies, mergeDuplicateTvShows

        logger.doing("normalising TV show and season folders before merge")
        seasonStats = _normaliseSeasonFolders(
            organizer,
            dryRun,
            refreshCatalogue=True,
        )
        logger.doing("running TV library merge mode")
        catalogue = MediaCatalogue()
        filesystem = FilesystemOperations(dryRun=dryRun)
        tvStats = mergeDuplicateTvShows(
            catalogue=catalogue,
            filesystem=filesystem,
            dryRun=dryRun,
        )
        drawBox(_mergeSummary(tvStats, label="TV"))
        logger.doing("running movie library merge mode")
        movieStats = mergeDuplicateMovies(
            catalogue=catalogue,
            filesystem=filesystem,
            dryRun=dryRun,
        )
        drawBox(_mergeSummary(movieStats, label="MOVIE"))
        # Location state is application data. Reconcile it even when dry-run
        # changed no media and even when no duplicate group was merged.
        logger.doing("reconciling media catalogue")
        movieDirs, videoDirs = organizer.scanStorageLocations()
        catalogue.catalogueReplaceFromStorage(
            movieDirs,
            videoDirs,
            replaceMovies=True,
            replaceTv=True,
            retiredRootKinds=_retiredRootKinds(organizer),
        )
        return 1 if tvStats.errors or movieStats.errors or seasonStats.errors else 0
    else:
        logger.doing("running file organisation mode")
        organizer.replaceMode = bool(getattr(args, "replace", False))
        organizer.processFiles(interactive=not args.auto)
        # Reuse library repair only in the approved organisation workflow.
        organizer.resetLibraryMetadata()
        logger.doing("normalising TV show and season folders")
        seasonStats = _normaliseSeasonFolders(
            organizer,
            dryRun,
            refreshCatalogue=True,
        )
        if seasonStats.errors:
            return 1
        replaceStats = getattr(organizer, "replaceStats", None)
        if isinstance(replaceStats, dict) and replaceStats.get("failed"):
            return 1
    return 0


def main(argv: Optional[Sequence[str]] = None, *, internalCamera: bool = False) -> int:
    """Run the command-line application and return a process status."""
    parser = buildParser(internalCamera=internalCamera)
    misplaced = _misplacedLegacyFlag(sys.argv[1:] if argv is None else argv)
    if misplaced is not None:
        flag, command = misplaced
        parser.error(f"{flag} is not an option here; use: omv {command}")
    args = _normalizeArguments(parser.parse_args(argv))
    _validateArguments(parser, args)

    dryRun = not args.confirm
    _configureLogging(args, dryRun)
    if getattr(args, "command", None) == "camera" and not internalCamera:
        from .cameraCli import cameraCliExecute

        return cameraCliExecute(args)
    if getattr(args, "command", None) == "media" and args.mediaAction == "locate":
        from .cli import _runMediaLocate

        show = getattr(args, "show", None)
        movie = getattr(args, "movie", None)
        if movie is not None:
            return _runMediaLocate(["--movie", movie])
        return _runMediaLocate(["--show", show] if show is not None else [])
    runStart()
    logger.doing("organiseMyVideo starting")
    line()

    if dryRun:
        logger.info("entering dry-run mode, use --confirm to execute")
    else:
        logger.info("confirm mode, changes will be made")

    command = getattr(args, "command", None)
    try:
        if command == "grok":
            status = _runGalleryWorkflow(args, dryRun)
        elif command == "camera":
            # Archive wrappers use the internal import command after inventory.
            if args.cameraAction == "import":
                status = _runCameraImportWorkflow(args, dryRun)
            else:
                status = _runCameraWorkflow(args, dryRun)
        elif getattr(args, "adult", False):
            status = _runAdultWorkflow(args, dryRun)
        elif getattr(args, "rugby", False):
            status = _runRugbyWorkflow(args, dryRun)
        else:
            status = _runOrganizerWorkflow(args, dryRun)
    except KeyboardInterrupt:
        logger.warning("cancelled by user")
        return 130

    line()
    logger.done("organiseMyVideo complete")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
