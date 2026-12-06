"""Core video-file organisation: scan storage, parse filenames, move files, clean names."""

import difflib
import json
import os
import re
import shutil
import sys
import termios
import tty
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Tuple, Optional, TextIO

from .constants import APP_CONFIG_FILE, VIDEO_EXTENSIONS
from organiseMyProjects.logUtils import getLogger  # type: ignore

from .incomingNames import (
    incomingNameNormalise,
    mediaNameIsAncillary,
    mediaNameIsSample,
    mediaNameMultipartSuffix,
)
from .movieIdentity import (
    MOVIE_IDENTITY_CONFLICT,
    MOVIE_IDENTITY_PRESERVE_CASE,
    MOVIE_IDENTITY_STATE_KEYS,
    movieIdentityClassifySources,
    movieIdentityEvidence,
    movieIdentityNamingTitle,
    movieIdentityReport,
)
from .videoMove import VideoMoveMixin
from .videoRescan import VideoRescanMixin

logger = getLogger()

# "Title (Year)" at the start of a movie folder name; anything after is a tag.
_MOVIE_FOLDER_PATTERN = re.compile(r"^(?P<title>.+?)\s*\((?P<year>\d{4})\)")

_FILESYSTEM_PATH = Path
UNKNOWN_YEAR = "Unknown"
_UTF8_BOM = b"\xef\xbb\xbf"
_XML_BINARY_CHECK_WINDOW = 256
_MOVE_PROGRESS_BAR_WIDTH = 24
_MOVE_PROGRESS_MIN_COLUMNS = 20
_MOVE_PROGRESS_REDUCED_BAR_RATIO = 5
_MOVE_PROGRESS_MIN_REDUCED_BAR_WIDTH = 8
_MOVE_PROGRESS_CHUNK_SIZE = 1024 * 1024
_FILE_PROCESS_SEPARATOR = "-" * 72
_IGNORED_LOCAL_FOLDER_NAMES = {"featurettes", "extras"}


class VideoMixin(VideoRescanMixin, VideoMoveMixin):
    """Methods for parsing, locating, moving and cleaning video files."""

    _MOVIE_MCM_PATTERNS = (
        "folder.jpg",
        "banner.jpg",
        "backdrop*.jpg",
        "movie.xml",
        "mcm_id__*.dvdid.xml",
    )
    _TV_SHOW_MCM_PATTERNS = (
        "folder.jpg",
        "banner.jpg",
        "backdrop*.jpg",
        "series.xml",
        "mcm_id__*.dvdid.xml",
    )
    _TV_SEASON_MCM_PATTERNS = ("folder.jpg",)
    _MOVIE_ARTWORK_PATTERNS = ("folder.jpg", "banner.jpg", "backdrop*.jpg")
    _TV_SHOW_ARTWORK_PATTERNS = ("folder.jpg", "banner.jpg", "backdrop*.jpg")
    _TV_SEASON_ARTWORK_PATTERNS = ("folder.jpg",)

    def _readConfiguredStorageList(
        self, config: dict, storageConfig: dict, keys: Iterable[str]
    ) -> Optional[List[Path]]:
        """Return configured storage paths for the first present key."""
        for key in keys:
            values = storageConfig.get(key)
            if values is None:
                values = config.get(key)
            if values is None:
                continue
            if isinstance(values, str):
                values = [values]
            if not isinstance(values, list):
                logger.warning("ignoring invalid storage config key %s", key)
                return []

            storageDirs = []
            for value in values:
                if not isinstance(value, str) or not value.strip():
                    continue
                storageDir = _FILESYSTEM_PATH(value).expanduser()
                if not storageDir.is_dir():
                    logger.warning(
                        "configured storage location missing: %s", storageDir
                    )
                    continue
                storageDirs.append(storageDir)
            return sorted(set(storageDirs))

        return None

    def _loadConfiguredStorageLocations(
        self,
    ) -> Tuple[Optional[List[Path]], Optional[List[Path]]]:
        """Return storage locations from app config when present."""
        if not APP_CONFIG_FILE.exists():
            return None, None

        try:
            loaded = json.loads(APP_CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            logger.warning("could not read app config %s: %s", APP_CONFIG_FILE, error)
            return None, None
        if not isinstance(loaded, dict):
            return None, None

        storageConfig = loaded.get("storage_locations", {})
        if not isinstance(storageConfig, dict):
            logger.warning("ignoring invalid storage_locations config")
            storageConfig = {}

        movieDirs = self._readConfiguredStorageList(
            loaded,
            storageConfig,
            (
                "movies",
                "movie",
                "movie_dirs",
                "movieDirs",
                "movie_storage_locations",
            ),
        )
        videoDirs = self._readConfiguredStorageList(
            loaded,
            storageConfig,
            (
                "tv",
                "video",
                "video_dirs",
                "videoDirs",
                "tv_storage_locations",
            ),
        )
        return movieDirs, videoDirs

    def configuredStorageKinds(self) -> frozenset[str]:
        """Return the catalogue root kinds whose storage list config states.

        A root missing from a configured list has been dropped by the owner. A
        root missing from /mnt discovery may only be unmounted.
        """
        movieDirs, videoDirs = self._loadConfiguredStorageLocations()
        kinds = (("movie", movieDirs), ("tv", videoDirs))
        return frozenset(kind for kind, dirs in kinds if dirs is not None)

    def _movieStorageLocationForMount(self, mountDir: Path) -> Path:
        """Return the movie library folder for a movie-like mount."""
        moviesSubDir = mountDir / "Movies"
        return moviesSubDir if moviesSubDir.exists() else mountDir

    def _scanMountedStorageLocations(self) -> Tuple[List[Path], List[Path]]:
        """Return storage locations discovered from standard /mnt names."""
        movieDirs = []
        videoDirs = []

        mntPath = Path("/mnt")
        if mntPath.exists():
            for item in mntPath.iterdir():
                if item.is_dir():
                    if re.match(r"movie\d*$", item.name):
                        movieStorage = self._movieStorageLocationForMount(item)
                        movieDirs.append(movieStorage)
                        logger.value("movie storage location found", movieStorage)
                    elif re.match(r"myPictures$", item.name):
                        movieStorage = self._movieStorageLocationForMount(item)
                        movieDirs.append(movieStorage)
                        logger.value("movie storage location found", movieStorage)
                    elif re.match(r"video\d*$|myVideo$", item.name):
                        tvDir = item / "TV"
                        if tvDir.exists():
                            videoDirs.append(tvDir)
                            logger.value("TV storage location found", tvDir)

        return sorted(movieDirs), sorted(videoDirs)

    def scanStorageLocations(self) -> Tuple[List[Path], List[Path]]:
        """
        Scan system for movie and video storage locations.

        Returns:
            Tuple of (movie_directories, tv_directories)
        """
        logger.info("scanning for storage locations")

        discoveredMovieDirs, discoveredVideoDirs = self._scanMountedStorageLocations()
        configuredMovieDirs, configuredVideoDirs = (
            self._loadConfiguredStorageLocations()
        )
        movieDirs = (
            configuredMovieDirs
            if configuredMovieDirs is not None
            else discoveredMovieDirs
        )
        videoDirs = (
            configuredVideoDirs
            if configuredVideoDirs is not None
            else discoveredVideoDirs
        )

        if configuredMovieDirs is not None:
            for movieDir in movieDirs:
                logger.value("configured movie storage location", movieDir)
        if configuredVideoDirs is not None:
            for tvDir in videoDirs:
                logger.value("configured TV storage location", tvDir)

        logger.info(
            f"storage scan complete: {len(movieDirs)} movie, {len(videoDirs)} TV locations"
        )
        return sorted(movieDirs), sorted(videoDirs)

    def parseTvFilename(self, filename: str) -> Optional[dict]:
        """
        Parse TV show filename to extract show name, season, and episode.

        Expected format: show.SnnEnn.title.ext, or the same structure with
        spaces/underscores instead of dots.

        Args:
            filename: Name of the file to parse

        Returns:
            Dictionary with parsed info or None if parsing failed
        """
        filename = incomingNameNormalise(filename)
        stem, extension = os.path.splitext(filename)
        # TV parsing expects a real media filename so the extension must be present.
        if not extension:
            return None

        pattern = r"^(.+?)[\.\s_]+S(\d+)E(\d+)(?:[\.\s_]+(.+?))?$"
        match = re.match(pattern, stem, re.IGNORECASE)

        if match:
            showName = re.sub(r"[\.\s_]+", " ", match.group(1)).strip()
            season = int(match.group(2))
            episode = int(match.group(3))
            episodeTitle = self._cleanParsedTvEpisodeTitle(match.group(4))

            return {
                "showName": showName,
                "season": season,
                "episode": episode,
                "episodeTitle": episodeTitle,
                "extension": extension.lstrip("."),
                "type": "tv",
            }

        return None

    def _parsedTvEpisodeTitleNeedsCleanup(self, filename: str) -> bool:
        """Return True when a parsed TV episode title differs from the source filename."""
        stem, extension = os.path.splitext(filename)
        if not extension:
            return False

        pattern = r"^(.+?)[\.\s_]+S(\d+)E(\d+)(?:[\.\s_]+(.+?))?$"
        match = re.match(pattern, stem, re.IGNORECASE)
        if not match or not match.group(4):
            return False

        rawTitle = match.group(4).strip()
        separatorNormalised = re.sub(r"[._]+", " ", rawTitle)
        separatorNormalised = re.sub(r"\s+", " ", separatorNormalised).strip()
        return self._cleanParsedTvEpisodeTitle(rawTitle) != separatorNormalised

    def _cleanParsedTvEpisodeTitle(self, value: Optional[str]) -> Optional[str]:
        """Return a cleaned filename-derived episode title, dropping release noise."""
        if not value:
            return None

        original = value.strip()
        cleaned = original
        noisyBracketPattern = (
            r"[\[\(][^\]\)]*"
            r"(?:720p|1080p|2160p|web(?:-dl|rip)?|hdtv|bluray|brrip|x264|x265|"
            r"h\.?264|hevc|ddp?|aac|proper|repack|multi|eztv(?:x)?(?:\.to)?|"
            r"ettv|rarbg|successfulcrab|amb3r|ethel)"
            r"[^\]\)]*[\]\)]"
        )
        cleaned = re.sub(noisyBracketPattern, " ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"(?:\s*\[[^\]]+\])+$", "", cleaned).strip()
        cleaned = re.sub(r"[._]+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()

        noiseStartPattern = (
            r"(?:^|[\s-])"
            r"(?:720p|1080p|2160p|web(?:-dl|rip)?|hdtv|bluray|brrip|x264|x265|"
            r"h\.?264|hevc|ddp?|aac|proper|repack|multi|eztv(?:x)?(?:\.to)?|"
            r"ettv|rarbg|successfulcrab|amb3r|ethel)\b"
        )
        noiseStart = re.search(noiseStartPattern, cleaned, re.IGNORECASE)
        if noiseStart:
            cleaned = cleaned[: noiseStart.start()].strip(" -._")

        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned and cleaned != original:
            cleaned = self._normaliseTimedTvEpisodeTitle(cleaned)
        return cleaned or None

    def parseMovieFilename(self, filename: str) -> Optional[dict]:
        """
        Parse movie filename to extract title and year.

        Expected format variations:  Title (Year).ext, Title.Year.ext, etc.

        Args:
            filename: Name of the file to parse

        Returns:
            Dictionary with parsed info or None if parsing failed
        """
        filename = incomingNameNormalise(filename)
        # Remove extension
        nameWithoutExt = os.path.splitext(filename)[0]
        extension = os.path.splitext(filename)[1]

        # Pattern for "Title (Year)" or "Title.Year"
        pattern1 = r"^(.+? )\s*[\(\[]\s*(\d{4})\s*[\)\]]"
        pattern2 = r"^(.+?)[\.\s]+(\d{4})"

        match = re.match(pattern1, nameWithoutExt)
        if not match:
            match = re.match(pattern2, nameWithoutExt)

        if match:
            title = match.group(1).replace(".", " ").strip()
            year = match.group(2)

            return {
                "title": title,
                "year": year,
                "extension": extension,
                "type": "movie",
            }

        return None

    def findExistingMovieDirs(
        self, title: str, year: str, movieDirs: List[Path]
    ) -> List[Path]:
        """Return every movie folder, in any store, naming the same film.

        Folders match by title identity and year, as REQ-035 compares identity:
        case, punctuation, spacing and ``The`` placement are ignored, so
        ``Insidious - The Last Key (2018)`` matches ``Insidious The Last Key``.
        Hidden folders, such as quarantine, are never movies.
        """
        from .movieIdentity import movieTitleIdentity

        wanted = movieTitleIdentity(str(title))
        wantedYear = str(year).strip()
        matches: List[Path] = []
        for movieRoot in movieDirs:
            try:
                items = sorted(movieRoot.iterdir())
            except OSError as error:
                logger.warning(
                    "could not inspect movie storage %s: %s", movieRoot, error
                )
                continue
            for item in items:
                if item.name.startswith(".") or not item.is_dir():
                    continue
                folder = _MOVIE_FOLDER_PATTERN.match(item.name)
                if (
                    folder
                    and folder.group("year") == wantedYear
                    and movieTitleIdentity(folder.group("title")) == wanted
                ):
                    matches.append(item)
        return matches

    def findExistingMovieDir(
        self, title: str, year: str, movieDirs: List[Path]
    ) -> Optional[Path]:
        """
        Search for existing movie directory matching title and year.

        Args:
            title: Movie title
            year: Release year
            movieDirs: List of movie storage directories to search

        Returns:
            The first matching directory, or None
        """
        matches = self.findExistingMovieDirs(title, year, movieDirs)
        if matches:
            logger.value("found existing movie", matches[0])
            return matches[0]
        return None

    def findExistingTvShowDir(
        self, showName: str, videoDirs: List[Path]
    ) -> Optional[Path]:
        """
        Search for existing TV show directory.

        Args:
            showName: Name of the TV show
            videoDirs: List of TV storage directories to search

        Returns:
            Path to existing directory or None
        """
        exactFolderName = showName.casefold()
        canonicalFolderName = self._buildTvShowFolderName(showName).casefold()
        for tvRoot in videoDirs:
            canonicalMatch = None
            exactMatch = None
            for item in tvRoot.iterdir():
                if not item.is_dir():
                    continue
                itemName = item.name.casefold()
                if itemName == canonicalFolderName:
                    canonicalMatch = item
                    continue
                if itemName == exactFolderName:
                    exactMatch = item
            if canonicalMatch is not None:
                logger.value("found existing TV show", canonicalMatch)
                return canonicalMatch
            if exactMatch is not None:
                logger.value("found existing TV show", exactMatch)
                return exactMatch

        return None

    def findBestMatchingTvShow(
        self, showName: str, videoDirs: List[Path]
    ) -> Optional[str]:
        """
        Find the best matching existing TV show folder name.

        Uses fuzzy matching so that minor differences in punctuation or
        capitalisation between the filename-derived show name and the folder
        name on disk are tolerated.

        Args:
            showName: Show name parsed from the filename
            videoDirs: List of TV storage directories to search

        Returns:
            Best matching folder name, or None if no close match is found
        """
        folderNames = []
        for tvRoot in videoDirs:
            if tvRoot.exists():
                for item in tvRoot.iterdir():
                    if item.is_dir():
                        folderNames.append(item.name)

        if not folderNames:
            return None

        for candidateName in (showName, self._buildTvShowFolderName(showName)):
            matches = difflib.get_close_matches(
                candidateName, folderNames, n=1, cutoff=0.6
            )
            if matches:
                return matches[0]
        return None

    def _buildTvShowFolderName(self, showName: str) -> str:
        """Return the on-disk TV show folder name for *showName*."""
        from .showFolders import canonicalTvShowFolderName

        return canonicalTvShowFolderName(showName)

    def _stripResetTvShowDuplicateSuffixes(self, showName: str) -> str:
        """Return a canonical show name with duplicate-only suffixes removed."""
        suffixPatterns = (
            r"[\s._-]+$",
            r"\s*\[\d+\]\s*$",
            r"\s*\((?:19|20)\d{2}\)\s*$",
            r"\s+(?:19|20)\d{2}\s*$",
            r"\s+the\s+series\s*$",
        )

        def _stripSuffixes(value: str) -> str:
            normalisedValue = re.sub(r"\s+", " ", value).strip()
            changed = True
            while changed and normalisedValue:
                changed = False
                for pattern in suffixPatterns:
                    updated = re.sub(
                        pattern, "", normalisedValue, flags=re.IGNORECASE
                    ).strip()
                    if updated != normalisedValue:
                        normalisedValue = updated
                        changed = True
            return normalisedValue

        rawName = unicodedata.normalize("NFKC", showName)
        strippedName = _stripSuffixes(rawName)
        canonicalName = self._buildTvShowFolderName(strippedName)
        normalised = _stripSuffixes(unicodedata.normalize("NFKC", canonicalName))
        return normalised or self._buildTvShowFolderName(showName)

    def _buildResetTvShowDuplicateKey(self, showName: str) -> str:
        """Return a loose duplicate-detection key for TV show folder names."""
        return "".join(
            ch.lower()
            for ch in self._stripResetTvShowDuplicateSuffixes(showName)
            if ch.isalnum()
        )

    def _canReachResetDuplicateKeyMatchThreshold(
        self, leftKey: str, rightKey: str, threshold: float
    ) -> bool:
        """Return whether two keys could reach *threshold* before fuzzy matching."""
        minLength = min(len(leftKey), len(rightKey))
        maxPossibleRatio = (2 * minLength) / (len(leftKey) + len(rightKey))
        return maxPossibleRatio >= threshold

    def _findResetDuplicateCanonicalNameGroup(
        self, duplicateKey: str, groups: list[dict], groupsByKey: dict[str, dict]
    ) -> Optional[dict]:
        """Return an existing duplicate-name group close enough to *duplicateKey*."""
        if duplicateKey in groupsByKey:
            return groupsByKey[duplicateKey]

        ratioThreshold = 0.9
        bestGroup = None
        bestRatio = 0.0
        for group in groups:
            if not self._canReachResetDuplicateKeyMatchThreshold(
                duplicateKey, group["key"], ratioThreshold
            ):
                continue
            ratio = difflib.SequenceMatcher(None, duplicateKey, group["key"]).ratio()
            if ratio > bestRatio:
                bestGroup = group
                bestRatio = ratio
        return bestGroup if bestRatio >= ratioThreshold else None

    def _makePromptCacheKey(self, defaultName: str, fileType: str) -> tuple[str, str]:
        """
        Return a stable cache key for repeated interactive prompt choices.

        ``casefold()`` is used for robust case-insensitive matching, including
        international characters that are not normalised as well by ``lower()``.

        Returns:
            Tuple of ``(fileType, normalized_name)`` used for cache lookup.
        """
        return (fileType, defaultName.casefold())

    def _getCachedPromptDecision(
        self, defaultName: str, fileType: str
    ) -> Optional[dict]:
        """
        Return a cached same-type interactive choice for repeated TV detections.

        TV shows are cached because many files in the same run share the same
        show name, while movie detections are typically one-off decisions.
        Returned values are copied so callers cannot mutate cached state.
        This shallow copy assumes cached values remain simple scalar fields.

        Returns:
            Prompt decision dict with ``name`` and ``type`` keys, or ``None``
            when no cached TV decision exists.
        """
        if fileType != "tv":
            return None
        cachedResult = self._promptDecisionCache.get(
            self._makePromptCacheKey(defaultName, fileType)
        )
        return dict(cachedResult) if cachedResult is not None else None

    def _cachePromptDecision(
        self, defaultName: str, fileType: str, result: Optional[dict]
    ) -> None:
        """
        Remember confirmed same-type TV prompt choices for this run.

        Args:
            defaultName: Detected name shown to the user.
            fileType: Detected file type; only ``"tv"`` results are cached.
            result: Prompt decision dict, or ``None`` when nothing should be
                cached.

        A defensive copy is stored so later mutations to *result* do not change
        the cached choice reused by subsequent episodes.
        """
        if (
            fileType != "tv"
            or result is None
            or not result.get("name")
            or result.get("type") != fileType
        ):
            return
        self._promptDecisionCache[self._makePromptCacheKey(defaultName, fileType)] = (
            dict(result)
        )

    def _shouldUseCursesPrompts(self) -> bool:
        """
        Return True when curses single-key prompts can be used safely.

        Both stdin and stdout must be attached to a terminal so curses can read
        keystrokes and redraw the prompt screen reliably.
        """
        return bool(self.useCurses and sys.stdin.isatty() and sys.stdout.isatty())

    def _flushPendingScanLogs(self) -> None:
        """Show results held back by a running library scan before a prompt."""
        flush = getattr(self, "_flushDeferredScanLogs", None)
        if callable(flush):
            flush()

    def _readTextResponse(self, prompt: str) -> str:
        """Read a line of text using the standard input prompt."""
        self._flushPendingScanLogs()
        promptStream = sys.stdout
        stderrIsTtyMethod = getattr(sys.stderr, "isatty", None)
        if callable(stderrIsTtyMethod) and stderrIsTtyMethod():
            promptStream = sys.stderr
        promptStream.write(prompt)
        promptStream.flush()
        return input().strip()

    def _readCursesMenuChoice(
        self,
        prompt: str,
        *,
        validChoices: set[str],
        defaultChoice: Optional[str] = None,
    ) -> str:
        """Read a single menu choice without redrawing earlier terminal output.

        Args:
            prompt: Prompt text displayed before waiting for a single key.
            validChoices: Accepted single-character menu responses.
            defaultChoice: Response returned when Enter is pressed.

        Returns:
            The accepted single-character response.

        Raises:
            KeyboardInterrupt: If the user presses Ctrl+C.
            EOFError: If the user presses Ctrl+D.
            OSError: If raw terminal input cannot be initialized.
        """
        inputStream = sys.stdin
        outputStream = sys.stdout
        if sys.stderr.isatty():
            outputStream = sys.stderr
        fileDescriptor = inputStream.fileno()
        try:
            originalTerminalState = termios.tcgetattr(fileDescriptor)
        except OSError as error:
            raise OSError(
                f"single-key prompts require an interactive terminal: {error}"
            ) from error
        promptText = f"{prompt.rstrip()} "
        validChoiceText = ", ".join(sorted(validChoices))

        def _showPrompt() -> None:
            print(promptText, end="", flush=True, file=outputStream)

        _showPrompt()
        try:
            tty.setraw(fileDescriptor)
            while True:
                key = inputStream.read(1)
                if key == "\x03":
                    raise KeyboardInterrupt
                if key == "\x04":
                    raise EOFError("single-key prompt cancelled by user (Ctrl+D)")
                if key in ("\n", "\r") and defaultChoice is not None:
                    print(defaultChoice, end="\r\n", file=outputStream, flush=True)
                    return defaultChoice
                if key:
                    lowered = key.lower()
                    if lowered in validChoices:
                        print(lowered, end="\r\n", file=outputStream, flush=True)
                        return lowered
                print(
                    f"\r\nUse one of: {validChoiceText}",
                    end="\r\n",
                    file=outputStream,
                    flush=True,
                )
                _showPrompt()
        finally:
            try:
                termios.tcsetattr(
                    fileDescriptor, termios.TCSADRAIN, originalTerminalState
                )
            except OSError as error:
                logger.warning(
                    "Failed to restore terminal state after single-key prompt: %s",
                    error,
                )

    def _readMenuChoice(
        self,
        prompt: str,
        *,
        validChoices: set[str],
        defaultChoice: Optional[str] = None,
    ) -> str:
        """Read a menu selection using curses when enabled, otherwise plain input."""
        self._flushPendingScanLogs()
        if self._shouldUseCursesPrompts():
            try:
                return self._readCursesMenuChoice(
                    prompt,
                    validChoices=validChoices,
                    defaultChoice=defaultChoice,
                )
            except OSError as error:
                logger.warning(
                    "single-key prompt initialization failed, falling back to text input: %s",
                    error,
                )
        return self._readTextResponse(prompt)

    def getStorageWithMostSpace(self, storageDirs: List[Path]) -> Optional[Path]:
        """
        Return the storage location with the most free space.

        Args:
            storageDirs: List of storage directories to check

        Returns:
            Path with most free space or None
        """
        if not storageDirs:
            return None

        maxSpace = -1
        bestDir = None

        for storageDir in storageDirs:
            try:
                stat = os.statvfs(storageDir)
                freeSpace = stat.f_bavail * stat.f_frsize
                if freeSpace > maxSpace:
                    maxSpace = freeSpace
                    bestDir = storageDir
            except Exception as e:
                logger.warning(f"could not check space for {storageDir}: {e}")
                continue

        if bestDir:
            logger.value("selected storage with most space", bestDir)

        return bestDir

    def _collectMatchingFiles(
        self, sourceDir: Path, patterns: Iterable[str]
    ) -> List[Path]:
        """
        Return unique files in *sourceDir* matching the supplied glob patterns.

        Args:
            sourceDir: Directory to scan for companion metadata files.
            patterns: Glob patterns to evaluate within *sourceDir*.

        Returns:
            Sorted matching files with duplicates removed while preserving pattern order.
        """
        if not sourceDir.exists() or not sourceDir.is_dir():
            return []

        matches = []
        seen = set()
        for pattern in patterns:
            for match in sorted(sourceDir.glob(pattern)):
                if not match.is_file() or match in seen:
                    continue
                seen.add(match)
                matches.append(match)
        return matches

    def _hasMatchingFiles(self, sourceDir: Path, patterns: Iterable[str]) -> bool:
        """
        Return True when *sourceDir* contains at least one glob-pattern match.

        Uses the same matching rules as :meth:`_collectMatchingFiles`.
        Returns False when *sourceDir* is missing or not a directory.
        """
        return bool(self._collectMatchingFiles(sourceDir, patterns))

    def _copyFilesIntoDir(self, sourceFiles: Iterable[Path], destDir: Path) -> None:
        """
        Copy pre-filtered companion files into *destDir*.

        Args:
            sourceFiles: Existing files selected by the caller for replication.
            destDir: Destination directory that should receive the copied files.
        """
        for sourcePath in sourceFiles:
            self._copyFileIfMissing(sourcePath, destDir / sourcePath.name)

    def _copyFileIfMissing(self, sourcePath: Path, destPath: Path) -> None:
        """
        Copy *sourcePath* to *destPath* only when destination does not already exist.

        Existing destinations are preserved unchanged. Parent directories are
        created automatically when writing.
        """
        if destPath.exists():
            logger.value("preserving existing metadata", destPath)
            return

        logger.action(f"copy metadata: {sourcePath} -> {destPath}")
        self.filesystem.copyFile(sourcePath, destPath)

    def _getMoveProgressStream(self) -> Optional[TextIO]:
        """Return the live console stream for move progress, if interactive."""
        stream = sys.stderr
        isatty = getattr(stream, "isatty", None)
        if self.dryRun or not callable(isatty) or not isatty():
            return None
        return stream

    def _getMoveProgressColumns(self) -> int:
        """Return move-progress columns, using an 80-column fallback and a 20-column readability floor."""
        return max(
            shutil.get_terminal_size(fallback=(80, 24)).columns,
            _MOVE_PROGRESS_MIN_COLUMNS,
        )

    def _truncateMoveProgressText(self, text: str, maxWidth: int) -> str:
        """Truncate *text* so a move-progress line can stay within the terminal width."""
        if maxWidth <= 0:
            return ""
        if len(text) <= maxWidth:
            return text
        if maxWidth <= 3:
            return text[:maxWidth]
        return f"{text[: maxWidth - 3]}..."

    def _getReducedMoveProgressBarWidth(self, columns: int) -> int:
        """Return a narrower progress-bar width that still leaves room for the filename."""
        return min(
            _MOVE_PROGRESS_BAR_WIDTH,
            max(
                columns // _MOVE_PROGRESS_REDUCED_BAR_RATIO,
                _MOVE_PROGRESS_MIN_REDUCED_BAR_WIDTH,
            ),
        )

    def _formatMoveProgressLine(
        self, filename: str, copiedBytes: int, totalBytes: int, columns: int
    ) -> str:
        """Build a single-line progress display that fits the current terminal width."""
        progress = 1.0 if totalBytes <= 0 else min(copiedBytes / totalBytes, 1.0)
        totalDisplay = totalBytes if totalBytes > 0 else copiedBytes
        progressText = f"{progress * 100:3.0f}%"
        movingPrefix = "Moving "

        def _buildSuffix(barWidth: int, includeBytes: bool) -> str:
            if barWidth > 0:
                filledWidth = int(progress * barWidth)
                bar = "#" * filledWidth + "-" * (barWidth - filledWidth)
                suffix = f": [{bar}] {progressText}"
            else:
                suffix = f": {progressText}"
            if includeBytes:
                suffix += f" ({copiedBytes}/{totalDisplay} bytes)"
            return suffix

        # When the terminal is narrow, keep a smaller bar so some filename text
        # can still fit; a ratio of 5 means one fifth of the terminal width,
        # with an 8-character minimum to stay readable without forcing wraps.
        reducedBarWidth = self._getReducedMoveProgressBarWidth(columns)
        # Degrade in stages so the line stays on one terminal row: prefer the
        # full bar with byte counts, then remove byte counts, then use a
        # smaller bar, and finally fall back to percentage only.
        for barWidth, includeBytes in (
            (_MOVE_PROGRESS_BAR_WIDTH, True),
            (_MOVE_PROGRESS_BAR_WIDTH, False),
            (reducedBarWidth, True),
            (reducedBarWidth, False),
            (0, False),
        ):
            suffix = _buildSuffix(barWidth, includeBytes)
            availableFilenameWidth = columns - len(movingPrefix) - len(suffix)
            if availableFilenameWidth >= 1:
                filenameDisplay = self._truncateMoveProgressText(
                    filename, availableFilenameWidth
                )
                return f"{movingPrefix}{filenameDisplay}{suffix}"

        return self._truncateMoveProgressText(
            f"{movingPrefix}{filename}: {progressText}", columns
        )

    def _renderMoveProgress(
        self, stream: TextIO, filename: str, copiedBytes: int, totalBytes: int
    ) -> None:
        """Render a single-line progress bar for a file move."""
        line = self._formatMoveProgressLine(
            filename, copiedBytes, totalBytes, self._getMoveProgressColumns()
        )
        paddingWidth = max(self._moveProgressDisplayWidth - len(line), 0)
        stream.write(f"\r{line}{' ' * paddingWidth}")
        self._moveProgressDisplayWidth = len(line)
        stream.flush()

    def _copyFileWithProgress(self, sourceFile: Path, destFile: Path) -> None:
        """Move one file through the filesystem boundary with terminal progress."""
        self._moveFileWithProgress(sourceFile, destFile)

    def _moveFileWithProgress(self, sourceFile: Path, destFile: Path) -> None:
        """Move one file through the filesystem boundary with terminal progress."""
        stream = sys.stderr
        isatty = getattr(stream, "isatty", None)
        if not callable(isatty) or not isatty():
            self.filesystem.move(sourceFile, destFile)
            return

        self._moveProgressDisplayWidth = 0

        def _progress(copiedBytes: int, totalBytes: int) -> None:
            self._renderMoveProgress(
                stream,
                sourceFile.name,
                copiedBytes,
                totalBytes,
            )

        try:
            self.filesystem.move(
                sourceFile,
                destFile,
                progressCallback=_progress,
            )
        finally:
            if self._moveProgressDisplayWidth:
                stream.write("\n")
                stream.flush()
                self._moveProgressDisplayWidth = 0

    def _recordSummaryTransfer(self, sourcePath: Path, destPath: Path) -> None:
        """Record a file transfer for the optional text summary."""
        self._summaryTransfers.append((str(sourcePath), str(destPath)))

    def _recordSummaryRename(self, sourcePath: Path, destPath: Path) -> None:
        """Record an in-place rename for the optional text summary."""
        self._summaryRenames.append((str(sourcePath), str(destPath)))

    def _recordSummaryCleanup(self, task: str) -> None:
        """Record cleanup work performed or still needed for the optional summary."""
        self._summaryCleanupTasks.append(task)

    def _recordSummaryInvestigation(self, category: str, *details: str) -> None:
        """Record one item that needs operator investigation after the scan."""
        entry = (str(category), tuple(str(detail) for detail in details if detail))
        if entry not in self._summaryInvestigations:
            self._summaryInvestigations.append(entry)

    def _recordSummaryDuplicateTvShow(
        self, label: str, showNames: Iterable[str]
    ) -> None:
        """Record a possible duplicate TV show warning for the optional summary."""
        orderedShowNames = tuple(showNames)
        entry = (str(label), orderedShowNames)
        if entry not in self._summaryDuplicateTvShows:
            self._summaryDuplicateTvShows.append(entry)

    def _writeSummaryReport(self) -> None:
        """Write the optional transfer/rename summary file when configured."""
        summaryReportPath = getattr(self, "summaryReportPath", None)
        if not summaryReportPath:
            return

        reportPath = Path(summaryReportPath)
        reportMode = getattr(self, "summaryReportMode", None)
        runLabel = "DRY-RUN" if self.dryRun else "ACTUAL-RUN"
        summaryLabel = " ".join(
            part
            for part in (
                "organiseMyVideo",
                runLabel,
                reportMode,
                "summary",
            )
            if part
        )
        lines = [
            summaryLabel,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "",
            "Transfers:",
        ]
        if self._summaryTransfers:
            for index, (sourcePath, destPath) in enumerate(self._summaryTransfers):
                if index:
                    lines.append("")
                lines.extend(
                    [
                        f"- from: {sourcePath}",
                        f"  to:   {destPath}",
                    ]
                )
        else:
            lines.append("- none")

        lines.extend(["", "Renames:"])
        if self._summaryRenames:
            previousWasFolder = False
            previousDestination = None
            for sourcePath, destPath in self._summaryRenames:
                source = Path(sourcePath)
                destination = Path(destPath)
                isMovie = source.suffix.lower() in VIDEO_EXTENSIONS

                groupedMovie = bool(
                    isMovie
                    and previousWasFolder
                    and previousDestination is not None
                    and destination.parent == previousDestination
                )
                if not groupedMovie and lines[-1] != "Renames:":
                    lines.append("")

                if groupedMovie:
                    lines.extend(
                        [
                            f"  movie:   {sourcePath}",
                            f"  to:      {destPath}",
                        ]
                    )
                else:
                    label = "movie" if isMovie else "folder"
                    lines.extend(
                        [
                            f"- {label}:  {sourcePath}",
                            f"  to:      {destPath}",
                        ]
                    )
                previousWasFolder = not isMovie
                previousDestination = destination if not isMovie else None
        else:
            lines.append("- none")
        lines.extend(["", "Cleanup:"])
        if self._summaryCleanupTasks:
            lines.extend(f"- {task}" for task in self._summaryCleanupTasks)
        else:
            lines.append("- none")
        lines.extend(["", "Possible duplicate TV shows:"])
        if self._summaryDuplicateTvShows:
            for label, showNames in self._summaryDuplicateTvShows:
                lines.append(f"- {label}")
                lines.extend(f"  - {showName}" for showName in showNames)
        else:
            lines.append("- none")

        lines.extend(["", "Needs further investigation:"])
        if self._summaryInvestigations:
            for category, details in self._summaryInvestigations:
                lines.append(f"- {category}")
                lines.extend(f"  {detail}" for detail in details)
        else:
            lines.append("- none")

        lines.append("")
        previous = reportPath.read_text(encoding="utf-8") if reportPath.exists() else ""
        separator = "\n\n" if previous else ""
        reportText = "\n".join(lines)
        self.stateFilesystem.writeText(
            reportPath,
            f"{previous}{separator}{reportText}",
            stateKind="application-state",
        )
        logger.value("summary report", reportPath)

    def _extractEpisodeMetadataImage(self, metadataFile: Path) -> Optional[str]:
        """Return the local metadata image filename referenced by an MCM episode XML file."""
        xmlText = self._readXmlText(metadataFile)
        if xmlText is None:
            return None

        try:
            root = ET.fromstring(xmlText)
        except ET.ParseError as e:
            logger.warning("could not parse metadata XML %s: %s", metadataFile, e)
            return None

        filename = root.findtext("filename")
        if not filename:
            return None

        imageName = Path(filename.strip().lstrip("/\\")).name
        return imageName or None

    def _readXmlRoot(self, xmlFile: Path) -> Optional[ET.Element]:
        """Return the parsed XML root for *xmlFile*, or None if it cannot be read."""
        if not xmlFile.exists() or not xmlFile.is_file():
            return None

        xmlText = self._readXmlText(xmlFile)
        if xmlText is None:
            return None

        try:
            return ET.fromstring(xmlText)
        except ET.ParseError as e:
            logger.warning("could not parse metadata XML %s: %s", xmlFile, e)
            return None

    def _readXmlText(self, xmlFile: Path) -> Optional[str]:
        """Return decoded XML text for *xmlFile*, or None for unreadable/non-XML files."""
        try:
            raw = xmlFile.read_bytes()
        except OSError as e:
            logger.warning("could not read metadata XML %s: %s", xmlFile, e)
            return None

        stripped = raw.lstrip(_UTF8_BOM + b" \t\r\n")
        if (
            not stripped
            or b"\x00" in stripped[:_XML_BINARY_CHECK_WINDOW]
            or not (
                stripped.startswith(b"<?xml")
                or re.match(rb"<[A-Za-z_!?]", stripped) is not None
            )
        ):
            return None

        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def _readFirstXmlText(
        self, root: Optional[ET.Element], tags: Iterable[str]
    ) -> Optional[str]:
        """Return the first non-empty text value for any tag in *tags*."""
        if root is None:
            return None

        for tag in tags:
            value = root.findtext(tag)
            if value and value.strip():
                return value.strip()

        return None

    def _readIntXmlText(
        self, root: Optional[ET.Element], tags: Iterable[str]
    ) -> Optional[int]:
        """Return the first tag value that can be converted to an integer."""
        value = self._readFirstXmlText(root, tags)
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    def _inferSeasonFromPath(self, seasonDir: Path) -> Optional[int]:
        """Return the season number inferred from a season directory name."""
        match = re.search(r"(?:season\s*|s)(\d+)", seasonDir.name, re.IGNORECASE)
        if match:
            return int(match.group(1))
        return None

    def _readTvShowTopLevelSeriesId(self, showDir: Optional[Path]) -> Optional[str]:
        """Return a show SeriesID from show-level metadata only."""
        if showDir is None:
            return None

        seriesRoot = self._readXmlRoot(showDir / "series.xml")
        seriesId = self._readFirstXmlText(seriesRoot, ("SeriesID", "seriesid", "id"))
        if seriesId:
            return seriesId

        for dvdIdFile in sorted(showDir.glob("mcm_id__*.dvdid.xml")):
            dvdIdRoot = self._readXmlRoot(dvdIdFile)
            seriesId = self._readFirstXmlText(dvdIdRoot, ("SeriesID", "seriesid", "id"))
            if seriesId:
                return seriesId

        return None

    def _readTvSeasonMetadataSeriesId(self, seasonDir: Optional[Path]) -> Optional[str]:
        """Return a SeriesID from season-level ``metadata/*.xml`` files."""
        if seasonDir is None:
            return None

        metadataDir = seasonDir / "metadata"
        if not metadataDir.is_dir():
            return None

        for episodeXml in sorted(metadataDir.glob("*.xml")):
            episodeRoot = self._readXmlRoot(episodeXml)
            seriesId = self._readFirstXmlText(
                episodeRoot, ("SeriesID", "seriesid", "id")
            )
            if seriesId:
                return seriesId

        return None

    def _readTvShowSeriesId(
        self, showDir: Optional[Path], seasonDir: Optional[Path] = None
    ) -> Optional[str]:
        """Return a SeriesID using show XML, show dvdid XML, then season metadata."""
        seriesId = self._readTvShowTopLevelSeriesId(showDir)
        if seriesId:
            return seriesId

        if seasonDir is not None:
            return self._readTvSeasonMetadataSeriesId(seasonDir)

        if showDir is None:
            return None

        for episodeXml in sorted(showDir.rglob("metadata/*.xml")):
            episodeRoot = self._readXmlRoot(episodeXml)
            seriesId = self._readFirstXmlText(
                episodeRoot, ("SeriesID", "seriesid", "id")
            )
            if seriesId:
                return seriesId

        return None

    def _readMovieMcmHints(self, sourceFile: Path) -> Optional[dict]:
        """
        Return standardised movie hints from nearby MCM XML files.

        The returned structure is designed for both current move-time decisions
        and future scraper output, so it carries stable IDs in addition to the
        title/year values used today.

        Args:
            sourceFile: Video file whose parent directory may contain movie.xml.

        Returns:
            ``None`` when no usable movie metadata exists, otherwise a dict with
            ``type`` (str), ``title`` (Optional[str]), ``year`` (Optional[str]),
            ``imdbId`` (Optional[str]), ``tmdbId`` (Optional[str]), and
            ``metadataSource`` (str).
        """
        sourceDir = sourceFile.parent
        movieXmlFile = sourceDir / "movie.xml"
        movieRoot = self._readXmlRoot(movieXmlFile)
        mcmPresence = {
            "movieXmlExists": movieXmlFile.exists(),
            "dvdIdXmlExists": self._hasMatchingFiles(
                sourceDir, ("mcm_id__*.dvdid.xml",)
            ),
            "artworkExists": self._hasMatchingFiles(
                sourceDir, self._MOVIE_ARTWORK_PATTERNS
            ),
        }

        if movieRoot is None and not any(mcmPresence.values()):
            return None

        title = self._readFirstXmlText(movieRoot, ("LocalTitle", "OriginalTitle"))
        year = self._readFirstXmlText(movieRoot, ("ProductionYear", "Year"))
        imdbId = self._readFirstXmlText(movieRoot, ("IMDbId", "IMDB", "IMDB_ID"))
        tmdbId = self._readFirstXmlText(movieRoot, ("TMDbId", "TMDBId"))
        runtime = self._readFirstXmlText(
            movieRoot, ("RunningTime", "Runtime", "Duration")
        )

        if not self._hasAnyMetadata(
            title=title, year=year, imdbId=imdbId, tmdbId=tmdbId
        ) and not any(mcmPresence.values()):
            return None

        hints = {
            "type": "movie",
            "title": title,
            "year": year,
            "imdbId": imdbId,
            "tmdbId": tmdbId,
            "metadataSource": "mcm",
            "mcm": mcmPresence,
        }
        # Present only when the sidecar already recorded it, so callers that
        # compare the whole hint dict stay stable.
        if runtime:
            hints["runtime"] = runtime
        return hints

    def _readTvMcmHints(
        self,
        sourceFile: Path,
        *,
        evidenceOnly: bool = False,
        showDir: Optional[Path] = None,
    ) -> Optional[dict]:
        """
        Return standardised TV hints from nearby MCM XML files.

        The shape matches the future scraper-oriented metadata model so that
        move logic can consume the same keys whether the files already exist on
        disk or are generated later by organiseMyVideo.

        Args:
            sourceFile: Episode file whose show/season structure may contain
                        ``series.xml`` and episode metadata XML.
            evidenceOnly: Exclude inferred seasons and series IMDb fallback.
            showDir: Known series folder, including nonstandard season layouts.

        Returns:
            ``None`` when no usable TV metadata exists, otherwise a dict with
            ``type`` (str), ``showName`` (Optional[str]), ``season``
            (Optional[int]), ``episode`` (Optional[int]), ``episodeTitle``
            (Optional[str]), ``imdbId`` (Optional[str]), ``seriesId``
            (Optional[str]), ``episodeId`` (Optional[str]), and
            ``metadataSource`` (str).
        """
        sourceSeasonDir = sourceFile.parent
        sourceShowDir = None
        if (
            sourceSeasonDir != self.sourceDir
            and sourceSeasonDir.parent != self.sourceDir
        ):
            sourceShowDir = sourceSeasonDir.parent
        if showDir is not None:
            sourceShowDir = showDir
        seriesRoot = (
            self._readXmlRoot(sourceShowDir / "series.xml") if sourceShowDir else None
        )
        episodeRoot = self._readXmlRoot(
            sourceSeasonDir / "metadata" / f"{sourceFile.stem}.xml"
        )

        showName = self._readFirstXmlText(seriesRoot, ("LocalTitle", "SeriesName"))
        season = self._readIntXmlText(
            episodeRoot, ("SeasonNumber",)
        ) or self._inferSeasonFromPath(sourceSeasonDir)
        episode = self._readIntXmlText(episodeRoot, ("EpisodeNumber", "ID"))
        episodeTitle = self._readFirstXmlText(episodeRoot, ("EpisodeName",))
        imdbId = self._readFirstXmlText(episodeRoot, ("IMDB_ID", "IMDbId")) or (
            self._readFirstXmlText(seriesRoot, ("IMDB_ID", "IMDbId"))
        )
        # Evidence consumers must not mistake path hints or series IDs for
        # episode XML evidence. Keep legacy organiser defaults compatible.
        if evidenceOnly:
            season = self._readIntXmlText(episodeRoot, ("SeasonNumber",))
            imdbId = self._readFirstXmlText(episodeRoot, ("IMDB_ID", "IMDbId"))
        tmdbEpisodeId = self._readFirstXmlText(
            episodeRoot, ("TMDbEpisodeId", "TMDBEpisodeId", "TMDbId", "TMDBId")
        )
        seriesId = self._readTvShowSeriesId(sourceShowDir, sourceSeasonDir)
        episodeId = self._readFirstXmlText(episodeRoot, ("EpisodeID",))
        sourceHasTvLayout = bool(
            sourceShowDir
            or re.match(r"^season\b", sourceSeasonDir.name, re.IGNORECASE)
            or (sourceSeasonDir / "metadata").is_dir()
        )
        tvMcm = {
            "showXmlExists": bool(
                sourceHasTvLayout
                and sourceShowDir
                and (sourceShowDir / "series.xml").exists()
            ),
            "dvdIdXmlExists": bool(
                sourceHasTvLayout
                and sourceShowDir
                and self._hasMatchingFiles(sourceShowDir, ("mcm_id__*.dvdid.xml",))
            ),
            "seasonMetadataFolderExists": bool(
                sourceHasTvLayout
                and sourceSeasonDir != self.sourceDir
                and (sourceSeasonDir / "metadata").is_dir()
            ),
            "episodeXmlExists": bool(
                sourceHasTvLayout
                and sourceSeasonDir != self.sourceDir
                and self._hasMatchingFiles(
                    sourceSeasonDir / "metadata",
                    ("*.xml",),
                )
            ),
            "artworkExists": bool(
                sourceHasTvLayout
                and (
                    (
                        sourceShowDir
                        and self._hasMatchingFiles(
                            sourceShowDir, self._TV_SHOW_ARTWORK_PATTERNS
                        )
                    )
                    or (
                        sourceSeasonDir != self.sourceDir
                        and self._hasMatchingFiles(
                            sourceSeasonDir, self._TV_SEASON_ARTWORK_PATTERNS
                        )
                    )
                )
            ),
        }

        if not self._hasAnyMetadata(
            showName=showName,
            season=season,
            episode=episode,
            episodeTitle=episodeTitle,
            imdbId=imdbId,
            seriesId=seriesId,
            episodeId=episodeId,
        ) and not any(tvMcm.values()):
            return None

        return {
            "type": "tv",
            "showName": showName,
            "season": season,
            "episode": episode,
            "episodeTitle": episodeTitle,
            "imdbId": imdbId,
            "seriesId": seriesId,
            "episodeId": episodeId,
            **({"tmdbEpisodeId": tmdbEpisodeId} if tmdbEpisodeId else {}),
            "metadataSource": "mcm",
            "mcm": tvMcm,
        }

    def _readMcmHints(self, sourceFile: Path) -> Optional[dict]:
        """
        Return standardised MCM metadata hints for *sourceFile*.

        These hints help current move-time classification and naming decisions,
        and they also define the metadata shape future scraping code should
        populate when organiseMyVideo starts generating MCM-style files itself.

        TV hints are attempted first, then movie hints.

        Args:
            sourceFile: Video file whose nearby MCM files should be inspected.

        Returns:
            ``None`` when no usable hints exist, otherwise either the TV hint
            dict returned by :meth:`_readTvMcmHints` or the movie hint dict
            returned by :meth:`_readMovieMcmHints`.
        """
        hints = self._readTvMcmHints(sourceFile) or self._readMovieMcmHints(sourceFile)
        self._updateMetadataLibraryFromHints(hints)
        return hints

    def _applyMovieMcmHints(
        self, movieInfo: Optional[dict], mcmHints: Optional[dict], sourceFile: Path
    ) -> Optional[dict]:
        """
        Merge movie-specific MCM hints into filename-derived movie info.

        Args:
            movieInfo: Filename-derived movie info, or ``None`` when filename
                       parsing failed.
            mcmHints: Standardised MCM hints, which may describe another type.
            sourceFile: Source file used to supply a fallback extension.

        Returns:
            A merged movie info dict when a usable title is available,
            otherwise the original ``movieInfo`` value.
        """
        if not mcmHints or mcmHints.get("type") != "movie":
            return movieInfo

        merged = dict(movieInfo or {})
        merged["title"] = mcmHints.get("title") or merged.get("title")
        merged["year"] = mcmHints.get("year") or merged.get("year") or UNKNOWN_YEAR
        merged["extension"] = merged.get("extension") or sourceFile.suffix
        merged["type"] = "movie"
        for key in ("imdbId", "tmdbId", "metadataSource", "runtime"):
            if mcmHints.get(key):
                merged[key] = mcmHints[key]
        return merged if merged.get("title") else movieInfo

    def _movieMetadataWithoutIdentityState(self, movieInfo: dict) -> dict:
        """Return movie metadata without transient rename-guard keys."""
        return {
            key: value
            for key, value in movieInfo.items()
            if key not in MOVIE_IDENTITY_STATE_KEYS
        }

    def _movieNamingTitle(self, movieInfo: dict) -> str:
        """Return the title a folder or file rename should use."""
        return movieIdentityNamingTitle(movieInfo) or ""

    def _refuseMovieIdentityChange(self, movieInfo: dict, *paths: Path) -> bool:
        """Return True when *paths* must keep their current movie identity.

        A different title or release year is logged once and blocks the
        rename. A case-only downgrade records the capitalised on-disk title
        so later name building does not replace it.
        """
        if movieInfo.get("identityConflict"):
            if not movieInfo.get("identityConflictReported"):
                self._reportMovieIdentityConflict(movieInfo, *paths)
                movieInfo["identityConflictReported"] = True
            return True

        sources = []
        for path in paths:
            parsed = self.parseMovieFilename(Path(path).name)
            if not parsed or not parsed.get("title"):
                continue
            sources.append((parsed.get("title"), parsed.get("year")))

        decision = movieIdentityClassifySources(
            sources,
            movieInfo.get("title"),
            movieInfo.get("year"),
        )
        if decision.kind == MOVIE_IDENTITY_CONFLICT:
            movieInfo["identityConflict"] = decision
            self._reportMovieIdentityConflict(movieInfo, *paths)
            movieInfo["identityConflictReported"] = True
            return True
        if decision.kind == MOVIE_IDENTITY_PRESERVE_CASE and decision.retainedTitle:
            movieInfo["identityNamingTitle"] = decision.retainedTitle
        return False

    def _reportMovieIdentityConflict(self, movieInfo: dict, *paths: Path) -> None:
        """Warn with the current identity, proposal, location, and local evidence."""
        report = movieIdentityReport(
            movieInfo["identityConflict"],
            evidence=movieIdentityEvidence(movieInfo),
            imdbId=movieInfo.get("imdbId"),
            tmdbId=movieInfo.get("tmdbId"),
            runtime=movieInfo.get("runtime"),
        )
        logger.warning("%s", report)
        location = next(
            (
                path if path.is_dir() else path.parent
                for path in (Path(path) for path in paths)
            ),
            None,
        )
        details = list(report.splitlines()[1:])
        if location is not None:
            details.insert(0, f"folder: {location}")
        self._recordSummaryInvestigation(
            "movie identity conflict",
            *details,
        )

    def _applyTvMcmHints(
        self, tvInfo: Optional[dict], mcmHints: Optional[dict], sourceFile: Path
    ) -> Optional[dict]:
        """
        Merge TV-specific MCM hints into filename-derived TV info.

        Args:
            tvInfo: Filename-derived TV info, or ``None`` when filename parsing
                    failed.
            mcmHints: Standardised MCM hints, which may describe another type.
            sourceFile: Source file used to supply a fallback extension.

        Returns:
            A merged TV info dict when show name and season are known,
            otherwise the original ``tvInfo`` value.
        """
        if not mcmHints or mcmHints.get("type") != "tv":
            return tvInfo

        merged = dict(tvInfo or {})
        merged["showName"] = mcmHints.get("showName") or merged.get("showName")
        merged["season"] = mcmHints.get("season") or merged.get("season")
        merged["episode"] = mcmHints.get("episode") or merged.get("episode")
        merged["extension"] = merged.get("extension") or sourceFile.suffix
        merged["type"] = "tv"
        for key in (
            "episodeTitle",
            "imdbId",
            "seriesId",
            "episodeId",
            "metadataSource",
        ):
            if mcmHints.get(key):
                merged[key] = mcmHints[key]
        if merged.get("showName") and merged.get("season") is not None:
            return merged
        return tvInfo

    def _classifyVideoFile(
        self, sourceFile: Path, mcmHints: Optional[dict]
    ) -> Tuple[Optional[dict], Optional[dict]]:
        """Return ``(tvInfo, movieInfo)`` while preferring metadata hints first."""
        hintType = mcmHints.get("type") if mcmHints else None

        if hintType == "tv":
            tvInfo = self._applyTvMcmHints(None, mcmHints, sourceFile)
            if tvInfo:
                return self._resolveAndEnrichTvInfo(tvInfo), None

            tvInfo = self._parseAndResolveTvInfo(sourceFile, mcmHints)
            if tvInfo:
                return tvInfo, None

        if hintType == "movie":
            movieInfo = self._applyMovieMcmHints(None, mcmHints, sourceFile)
            if movieInfo:
                return None, movieInfo

            movieInfo = self._applyMovieMcmHints(
                self.parseMovieFilename(sourceFile.name), mcmHints, sourceFile
            )
            if movieInfo:
                return None, movieInfo

        tvInfo = self._parseAndResolveTvInfo(sourceFile, mcmHints)
        if tvInfo:
            return tvInfo, None

        movieInfo = self._applyMovieMcmHints(
            self.parseMovieFilename(sourceFile.name), mcmHints, sourceFile
        )
        if movieInfo:
            return None, movieInfo
        # Consult the enclosing cleaned name only when the feature is undecidable.
        candidate = incomingNameNormalise(sourceFile.parent.name) + sourceFile.suffix
        tvInfo = self.parseTvFilename(candidate)
        if tvInfo:
            return self._resolveAndEnrichTvInfo(tvInfo), None
        return None, self.parseMovieFilename(candidate)

    def _resolveAndEnrichTvInfo(self, tvInfo: Optional[dict]) -> Optional[dict]:
        """Return scraped/library-enriched TV info, or the original parsed info if enrichment fails."""
        if not tvInfo:
            return None
        resolved = self._enrichTvMetadata(tvInfo) or tvInfo
        if resolved.get("season") is not None and resolved.get("episode") is not None:
            marked = dict(resolved)
            marked["_tvMetadataLookupAttempted"] = True
            return marked
        return resolved

    def _parseAndResolveTvInfo(
        self, sourceFile: Path, mcmHints: Optional[dict]
    ) -> Optional[dict]:
        """Return resolved TV info from the filename plus any matching hints."""
        return self._resolveAndEnrichTvInfo(
            self._applyTvMcmHints(
                self.parseTvFilename(sourceFile.name), mcmHints, sourceFile
            )
        )

    def _hasAnyMetadata(self, **metadataValues) -> bool:
        """Return True when any metadata hint has a usable value."""
        return any(
            value is not None and value != "" for value in metadataValues.values()
        )

    def _buildMovieDvdIdFilename(self, movieInfo: dict) -> Optional[str]:
        """
        Return a deterministic movie MCM dvdid filename using resolved IDs.

        Naming order is: imdb+tmdb, imdb-only, then tmdb-only.
        """
        imdbId = self._safeMcmIdFilenamePart(movieInfo.get("imdbId"))
        tmdbId = self._safeMcmIdFilenamePart(movieInfo.get("tmdbId"))
        if imdbId and tmdbId:
            return f"mcm_id__{imdbId}-{tmdbId}.dvdid.xml"
        if imdbId:
            return f"mcm_id__{imdbId}.dvdid.xml"
        if tmdbId:
            return f"mcm_id__{tmdbId}.dvdid.xml"
        return None

    def _ensureMovieDvdIdMetadata(self, destDir: Path, movieInfo: dict) -> None:
        """
        Create a movie-level ``mcm_id__*.dvdid.xml`` only when missing.

        Args:
            destDir: Destination movie directory for the dvdid XML file.
            movieInfo: Resolved movie metadata.
        """
        existing = self._collectMatchingFiles(destDir, ("mcm_id__*.dvdid.xml",))
        if existing:
            logger.value("preserving existing metadata files", len(existing))
            return

        dvdIdFilename = self._buildMovieDvdIdFilename(movieInfo)
        if not dvdIdFilename:
            return

        imdbId = movieInfo.get("imdbId")
        tmdbId = movieInfo.get("tmdbId")
        dvdIdFile = destDir / dvdIdFilename
        root = ET.Element("Item")
        if imdbId:
            ET.SubElement(root, "IMDbId").text = imdbId
        if tmdbId:
            ET.SubElement(root, "TMDbId").text = tmdbId
        ET.SubElement(root, "Type").text = "movie"

        logger.action("create metadata: %s", dvdIdFile)
        if self.dryRun:
            return
        self._writeXml(dvdIdFile, root)

    def _writeMovieMcmTemplate(self, destDir: Path, movieInfo: dict) -> None:
        """Create a starter ``movie.xml`` when enough movie metadata is known."""
        title = movieInfo.get("title")
        if not title:
            return

        root = ET.Element("Title")
        ET.SubElement(root, "LocalTitle").text = title
        ET.SubElement(root, "OriginalTitle").text = title
        ET.SubElement(root, "ProductionYear").text = movieInfo.get("year") or ""
        ET.SubElement(root, "IMDbId").text = movieInfo.get("imdbId") or ""
        ET.SubElement(root, "TMDbId").text = movieInfo.get("tmdbId") or ""

        self._writeMovieMetadataFile(destDir / "movie.xml", root)

    def _writeMovieMetadataFile(self, movieFile: Path, root: ET.Element) -> None:
        """Write ``movie.xml`` to *movieFile*."""
        if movieFile.exists():
            logger.value("preserving existing metadata", movieFile)
            return
        logger.action("create metadata: %s", movieFile)
        if self.dryRun:
            return
        self._writeXml(movieFile, root)

    def _ensureMovieMetadata(self, destDir: Path, movieInfo: dict) -> None:
        """Create destination ``movie.xml`` only when missing; preserve existing files."""
        title = movieInfo.get("title")
        if not title:
            return
        movieFile = destDir / "movie.xml"
        if movieFile.exists():
            logger.value("preserving existing metadata", movieFile)
            return
        self._writeMovieMcmTemplate(destDir, movieInfo)

    def _replicateMovieMetadata(
        self, sourceFile: Path, destDir: Path, movieInfo: Optional[dict] = None
    ) -> None:
        """Copy supported MCM movie companion files into the destination folder."""
        if sourceFile.parent != self.sourceDir:
            movieMetadataFiles = self._collectMatchingFiles(
                sourceFile.parent, self._MOVIE_MCM_PATTERNS
            )
            self._copyFilesIntoDir(movieMetadataFiles, destDir)

        if not movieInfo:
            return

        enriched = self._enrichMovieMetadata(
            self._movieMetadataWithoutIdentityState(movieInfo)
        )
        resolved = enriched or movieInfo

        self._ensureMovieMetadata(destDir, resolved)
        self._ensureMovieDvdIdMetadata(destDir, resolved)
        self._fetchMovieArtwork(resolved, destDir)

    def _sanitiseFilenamePart(self, value: str) -> str:
        """Return a dot-separated, filesystem-safe filename fragment."""
        normalised = unicodedata.normalize("NFKC", value).replace("'", "")
        normalised = re.sub(r"[^\w]+", " ", normalised, flags=re.UNICODE)
        normalised = normalised.replace("_", " ")
        tokens = normalised.split()
        return ".".join(tokens)

    def _sanitiseTvFilenamePart(self, value: str) -> str:
        """Return a spacing-preserving, filesystem-safe TV filename fragment."""
        normalised = unicodedata.normalize("NFKC", value).replace("'", "")
        normalised = re.sub(r"\s*:\s*", " - ", normalised)
        normalised = re.sub(r"[^\w.\s-]+", " ", normalised, flags=re.UNICODE)
        normalised = normalised.replace("_", " ")
        normalised = re.sub(r"\s+", " ", normalised).strip()
        return re.sub(r"\s*-\s*", "-", normalised)

    def _normaliseTimedTvEpisodeTitle(self, value: Optional[str]) -> Optional[str]:
        """Return a spacing-preserving title when the episode name contains times."""
        if not value:
            return value

        normalised = unicodedata.normalize("NFKC", value)
        timePattern = re.compile(
            r"\b(\d{1,2})(?:[:.\s](\d{2}))?\s*([AP])\.?\s*M\.?(?=$|[^A-Za-z0-9])",
            re.IGNORECASE,
        )
        timeRangeToken = "organisemyvideotimerange"

        matchedTime = False

        def _replaceTime(match: re.Match[str]) -> str:
            nonlocal matchedTime
            matchedTime = True
            hour = match.group(1)
            minute = match.group(2) or "00"
            meridiem = match.group(3).lower()
            return f"{hour}.{minute}{meridiem}m"

        normalised = timePattern.sub(_replaceTime, normalised)
        if not matchedTime:
            return value

        normalised = re.sub(
            r"(\b\d{1,2}\.\d{2}[ap]m)\s*-\s*(\d{1,2}\.\d{2}[ap]m\b)",
            rf"\1 {timeRangeToken} \2",
            normalised,
        )
        normalised = re.sub(r"[^\w.\s]+", " ", normalised, flags=re.UNICODE)
        normalised = normalised.replace("_", " ")
        normalised = re.sub(r"\s+", " ", normalised).strip()
        normalised = re.sub(rf"\b{timeRangeToken}\b", "-", normalised)
        normalised = re.sub(r"\s*-\s*", "-", normalised)
        return normalised or value

    def _sanitiseTvEpisodeTitlePart(
        self, value: str, *, preserveInternalSpaces: bool = False
    ) -> str:
        """Return a filesystem-safe TV episode title fragment."""
        timedTitle = self._normaliseTimedTvEpisodeTitle(value)
        if timedTitle and re.search(r"\b\d{1,2}(?:\.\d{2})?[ap]m\b", timedTitle):
            sanitised = self._sanitiseTvFilenamePart(timedTitle)
        elif preserveInternalSpaces:
            sanitised = self._sanitiseTvFilenamePart(value)
        else:
            sanitised = self._sanitiseFilenamePart(value)
        return sanitised.rstrip(".")

    def _capitaliseLowercaseTvShowTitle(self, showName: Optional[str]) -> Optional[str]:
        """Return *showName* with word initials capitalised when it is all lowercase."""
        if not showName:
            return showName
        normalised = re.sub(r"\s+", " ", showName).strip()
        letters = [character for character in normalised if character.isalpha()]
        if not letters or any(not character.islower() for character in letters):
            return normalised
        return re.sub(
            r"(^|[^A-Za-z])([a-z])",
            lambda match: f"{match.group(1)}{match.group(2).upper()}",
            normalised,
        )

    def _normaliseTvShowCaseOnlyVariant(
        self, candidateName: str, currentName: str
    ) -> str:
        """Prefer readable case when a metadata candidate only differs by casing."""
        candidate = re.sub(r"\s+", " ", candidateName).strip()
        current = re.sub(r"\s+", " ", currentName).strip()
        candidateLetters = [character for character in candidate if character.isalpha()]
        currentLetters = [character for character in current if character.isalpha()]
        if candidateLetters and all(
            character.islower() for character in candidateLetters
        ):
            if currentLetters and any(
                character.isupper() for character in currentLetters
            ):
                return current
            return self._capitaliseLowercaseTvShowTitle(candidate) or candidate
        if candidateLetters and all(
            character.isupper() for character in candidateLetters
        ):
            if currentLetters and all(
                character.islower() for character in currentLetters
            ):
                return self._capitaliseLowercaseTvShowTitle(current) or current
            return current
        return candidate

    def _resolveStoredTvShowFolderName(
        self, showDir: Path, showName: str, videoFiles: list[Path]
    ) -> str:
        """Return the preferred on-disk show folder name for rescan fixes."""
        normalised = re.sub(r"\s+", " ", showName).strip()
        if not normalised:
            return showName

        seriesRoot = self._readXmlRoot(showDir / "series.xml")
        candidateNames = [
            self._readFirstXmlText(seriesRoot, ("LocalTitle", "SeriesName"))
        ]
        candidateNames.extend(
            (self.parseTvFilename(videoFile.name) or {}).get("showName")
            for videoFile in videoFiles
        )
        for candidate in candidateNames:
            if not candidate:
                continue
            candidate = re.sub(r"\s+", " ", candidate).strip()
            if (
                candidate.casefold() == normalised.casefold()
                and candidate != normalised
            ):
                candidate = self._normaliseTvShowCaseOnlyVariant(candidate, normalised)
                if candidate != normalised:
                    return candidate

        return self._capitaliseLowercaseTvShowTitle(normalised) or showName

    def _buildTvDestinationFilename(
        self,
        sourceFile: Path,
        tvInfo: dict,
        *,
        preserveSourceSpacing: bool = False,
        preferSpaceStyle: bool = False,
    ) -> str:
        """Return the destination TV filename, preferring canonical enriched names."""
        showName = tvInfo.get("showName")
        season = tvInfo.get("season")
        episode = tvInfo.get("episode")
        episodeTitle = tvInfo.get("episodeTitle")
        extension = tvInfo.get("extension") or sourceFile.suffix
        if extension and not str(extension).startswith("."):
            extension = f".{extension}"

        if not showName or season is None or episode is None:
            return sourceFile.name

        sourceStem = sourceFile.stem
        sourceMatch = re.match(
            r"^(.+?)[\.\s_]+S(\d+)E(\d+)(?:[\.\s_]+(.+?))?$", sourceStem, re.IGNORECASE
        )
        preserveShowSpaces = False
        preserveTitleSpaces = False
        if preserveSourceSpacing and sourceMatch:
            rawShow = sourceMatch.group(1) or ""
            rawTitle = sourceMatch.group(4) or ""
            preserveShowSpaces = bool(re.search(r"\s", rawShow)) and not re.search(
                r"[._]", rawShow
            )
            preserveTitleSpaces = bool(re.search(r"\s", rawTitle)) and not re.search(
                r"[._]", rawTitle
            )

        useSpaceStyleShow = preferSpaceStyle or preserveShowSpaces
        useSpaceStyleTitle = preferSpaceStyle or preserveTitleSpaces

        showPart = (
            self._sanitiseTvFilenamePart(showName)
            if useSpaceStyleShow
            else self._sanitiseFilenamePart(showName)
        )
        titlePart = (
            self._sanitiseTvEpisodeTitlePart(
                episodeTitle, preserveInternalSpaces=useSpaceStyleTitle
            )
            if episodeTitle
            else ""
        )
        if not showPart:
            return sourceFile.name

        parts = [showPart, f"S{season:02d}E{episode:02d}"]
        if titlePart:
            parts.append(titlePart)
        return f"{'.'.join(parts)}{extension}"

    def _maybeRenameResetTvShowFolder(
        self, tvDir: Path, showName: str, videoFiles: list[Path]
    ) -> tuple[str, list[Path]]:
        """Return the rescan show label and video paths after any lowercase-folder fix."""
        showDir = tvDir / showName
        displayName = self._resolveStoredTvShowFolderName(showDir, showName, videoFiles)
        folderName = self._buildTvShowFolderName(displayName)
        if folderName == showName:
            return displayName, videoFiles

        destinationDir = tvDir / folderName
        if destinationDir.exists():
            logger.error("rescan TV show target already exists: %s", destinationDir)
            return displayName, videoFiles

        logger.multiline(["renaming TV show", showDir.name, destinationDir.name])
        self._recordSummaryRename(showDir, destinationDir)
        if self.dryRun:
            return displayName, videoFiles

        try:
            self.filesystem.rename(showDir, destinationDir)
        except OSError as error:
            logger.error("could not rename TV show folder %s: %s", showDir, error)
            return displayName, videoFiles

        return displayName, [
            destinationDir / videoFile.relative_to(showDir) for videoFile in videoFiles
        ]

    def _buildMovieDestinationFilename(self, sourceFile: Path, movieInfo: dict) -> str:
        """Return the destination movie filename, preferring canonical metadata names."""
        title = self._movieNamingTitle(movieInfo)
        year = movieInfo.get("year")
        extension = movieInfo.get("extension") or sourceFile.suffix
        if extension and not extension.startswith("."):
            extension = f".{extension}"

        if not title or not year:
            return sourceFile.name
        # The same character rules as the movie folder, applied before any
        # caller checks whether this path already exists or renames onto it.
        from .showFolders import movieFilesystemSafeTitle

        safeTitle = movieFilesystemSafeTitle(str(title))
        if not safeTitle:
            return sourceFile.name
        return f"{safeTitle} ({year}){mediaNameMultipartSuffix(sourceFile.name)}{extension}"

    def _writeEpisodeMcmTemplate(
        self,
        sourceFile: Path,
        destMetadataDir: Path,
        tvInfo: dict,
        destStem: Optional[str] = None,
    ) -> None:
        """
        Create a starter MCM episode XML file when only show-level metadata is available.

        Args:
            sourceFile: Episode file being moved.
            destMetadataDir: Destination metadata directory for the generated XML.
            tvInfo: Parsed or inferred TV metadata.  When season or episode is
                    missing, the method returns without writing a template.
        """
        destFile = destMetadataDir / f"{destStem or sourceFile.stem}.xml"
        if destFile.exists():
            logger.value("preserving existing metadata", destFile)
            return

        mcmHints = self._readTvMcmHints(sourceFile) or {}
        season = tvInfo.get("season") or mcmHints.get("season")
        episode = tvInfo.get("episode")
        if season is None or episode is None:
            return

        seriesId = tvInfo.get("seriesId") or mcmHints.get("seriesId") or ""
        imdbId = tvInfo.get("imdbId") or mcmHints.get("imdbId") or ""
        episodeId = tvInfo.get("episodeId") or mcmHints.get("episodeId") or ""
        episodeTitle = tvInfo.get("episodeTitle") or mcmHints.get("episodeTitle") or ""

        item = ET.Element("Item")
        fields = {
            "ID": str(episode),
            "EpisodeID": episodeId,
            "EpisodeNumber": str(episode),
            "SeasonNumber": str(season),
            "seriesid": seriesId,
            "IMDB_ID": imdbId,
            "EpisodeName": episodeTitle,
            "Type": "",
        }
        for key, value in fields.items():
            child = ET.SubElement(item, key)
            child.text = value

        destFile = destMetadataDir / f"{destStem or sourceFile.stem}.xml"
        logger.action("create episode metadata template:")
        logger.info(f"  {destFile.name}")
        if self.dryRun:
            return

        self._writeXml(destFile, item)
        logger.info("  episode metadata written")

    def _buildEpisodeMetadataTemplateRoot(self, tvInfo: dict) -> Optional[ET.Element]:
        """Return a starter episode metadata XML root from resolved TV metadata."""
        season = tvInfo.get("season")
        episode = tvInfo.get("episode")
        if season is None or episode is None:
            return None

        item = ET.Element("Item")
        fields = {
            "ID": str(episode),
            "EpisodeID": tvInfo.get("episodeId") or "",
            "EpisodeNumber": str(episode),
            "SeasonNumber": str(season),
            "seriesid": tvInfo.get("seriesId") or "",
            "IMDB_ID": tvInfo.get("imdbId") or "",
            "EpisodeName": tvInfo.get("episodeTitle") or "",
            "Type": "",
        }
        for key, value in fields.items():
            child = ET.SubElement(item, key)
            child.text = value
        return item

    def _safeMcmIdFilenamePart(self, value: Optional[str]) -> str:
        """Return a value containing only ``[A-Za-z0-9_-]`` characters."""
        if not value:
            return ""
        return re.sub(r"[^A-Za-z0-9_-]+", "", value)

    def _buildTvDvdIdFilename(self, tvInfo: dict, mcmHints: dict) -> Optional[str]:
        """
        Return a deterministic TV MCM dvdid filename using resolved IDs.

        ``tvInfo`` values take precedence over ``mcmHints`` fallbacks.
        Naming order is: imdb+series, imdb-only, then series-only.
        """
        imdbId = self._safeMcmIdFilenamePart(
            tvInfo.get("imdbId") or mcmHints.get("imdbId")
        )
        seriesId = self._safeMcmIdFilenamePart(
            tvInfo.get("seriesId") or mcmHints.get("seriesId")
        )
        if imdbId and seriesId:
            return f"mcm_id__{imdbId}-{seriesId}.dvdid.xml"
        if imdbId:
            return f"mcm_id__{imdbId}.dvdid.xml"
        if seriesId:
            return f"mcm_id__{seriesId}.dvdid.xml"
        return None

    def _ensureTvDvdIdMetadata(
        self, sourceFile: Path, showDir: Path, tvInfo: dict
    ) -> None:
        """
        Create a show-level TV ``mcm_id__*.dvdid.xml`` only when missing.

        Args:
            sourceFile: Episode file used to read fallback MCM hints.
            showDir: Destination show directory for show-level metadata files.
            tvInfo: Resolved TV metadata from parsing/enrichment.
        """
        mcmHints = self._readTvMcmHints(sourceFile) or {}
        existing = self._collectMatchingFiles(showDir, ("mcm_id__*.dvdid.xml",))
        if existing:
            updated = 0
            for existingFile in existing:
                root = self._readXmlRoot(existingFile)
                if root is None:
                    continue
                changed = False
                changed = (
                    self._setXmlFieldIfMissing(
                        root,
                        "SeriesID",
                        tvInfo.get("seriesId") or mcmHints.get("seriesId"),
                    )
                    or changed
                )
                changed = (
                    self._setXmlFieldIfMissing(
                        root, "IMDB_ID", tvInfo.get("imdbId") or mcmHints.get("imdbId")
                    )
                    or changed
                )
                if not changed:
                    continue
                updated += 1
                logger.action("update metadata: %s", existingFile)
                if self.dryRun:
                    continue
                self._writeXml(existingFile, root)
            if updated == 0:
                logger.value("preserving existing metadata files", len(existing))
            return

        dvdIdFilename = self._buildTvDvdIdFilename(tvInfo, mcmHints)
        if not dvdIdFilename:
            return

        seriesId = tvInfo.get("seriesId") or mcmHints.get("seriesId")
        imdbId = tvInfo.get("imdbId") or mcmHints.get("imdbId")
        dvdIdFile = showDir / dvdIdFilename
        root = ET.Element("Item")
        if seriesId:
            ET.SubElement(root, "SeriesID").text = seriesId
        if imdbId:
            ET.SubElement(root, "IMDB_ID").text = imdbId
        ET.SubElement(root, "Type").text = "tv"

        logger.action("create metadata: %s", dvdIdFile)
        if self.dryRun:
            return
        self._writeXml(dvdIdFile, root)

    def _setXmlFieldIfMissing(
        self, root: ET.Element, tag: str, value: Optional[str]
    ) -> bool:
        """Set XML ``tag`` only when missing/blank and return True if changed."""
        if value in (None, ""):
            return False
        valueText = str(value)
        child = root.find(tag)
        if child is None:
            child = ET.SubElement(root, tag)
            child.text = valueText
            return True
        if child.text is None or not child.text.strip():
            child.text = valueText
            return True
        return False

    def _writeSeriesMcmTemplate(self, showDir: Path, tvInfo: dict) -> None:
        """Create a starter ``series.xml`` when enough canonical show metadata is known."""
        showName = tvInfo.get("showName")
        seriesId = tvInfo.get("seriesId")
        imdbId = tvInfo.get("imdbId")
        if not showName or not (seriesId or imdbId):
            return

        root = ET.Element("Series")
        ET.SubElement(root, "SeriesName").text = showName
        ET.SubElement(root, "LocalTitle").text = showName
        ET.SubElement(root, "SeriesID").text = seriesId or ""
        ET.SubElement(root, "IMDB_ID").text = imdbId or ""
        self._writeSeriesMetadataFile(showDir / "series.xml", root)

    def _updateSeriesMetadataRoot(
        self, root: ET.Element, tvInfo: dict
    ) -> tuple[ET.Element, bool]:
        """Backfill missing ``SeriesID`` in ``series.xml`` without overwriting values."""
        changed = False
        changed = (
            self._setXmlFieldIfMissing(root, "SeriesID", tvInfo.get("seriesId"))
            or changed
        )
        return root, changed

    def _writeSeriesMetadataFile(self, seriesFile: Path, root: ET.Element) -> None:
        """Write ``series.xml`` to *seriesFile*."""
        if seriesFile.exists():
            logger.value("preserving existing metadata", seriesFile)
            return
        logger.action("create metadata: %s", seriesFile)
        if self.dryRun:
            return
        self._writeXml(seriesFile, root)

    def _ensureSeriesMetadata(self, showDir: Path, tvInfo: dict) -> None:
        """Create, repair, or backfill destination ``series.xml`` metadata."""
        showName = tvInfo.get("showName")
        seriesId = tvInfo.get("seriesId")
        imdbId = tvInfo.get("imdbId")
        if not showName:
            return
        seriesFile = showDir / "series.xml"
        if seriesFile.exists():
            root = self._readXmlRoot(seriesFile)
            if root is None:
                if not (seriesId or imdbId):
                    logger.warning(
                        "could not repair corrupt series metadata without provider identity: %s",
                        seriesFile,
                    )
                    return
                logger.action("repair metadata: %s", seriesFile)
                if self.dryRun:
                    return
                root = ET.Element("Series")
                ET.SubElement(root, "SeriesName").text = showName
                ET.SubElement(root, "LocalTitle").text = showName
                ET.SubElement(root, "SeriesID").text = seriesId or ""
                ET.SubElement(root, "IMDB_ID").text = imdbId or ""
                self._writeXml(seriesFile, root)
                return
            root, changed = self._updateSeriesMetadataRoot(root, tvInfo)
            if not changed:
                logger.value("preserving existing metadata", seriesFile)
                return
            logger.action("update metadata: %s", seriesFile)
            if self.dryRun:
                return
            self._writeXml(seriesFile, root)
            return
        self._writeSeriesMcmTemplate(showDir, tvInfo)

    def _updateEpisodeMetadataRoot(self, root: ET.Element, tvInfo: dict) -> ET.Element:
        """Update an episode XML root with resolved metadata values."""
        updates = {
            "EpisodeID": tvInfo.get("episodeId"),
            "EpisodeNumber": (
                str(tvInfo["episode"]) if tvInfo.get("episode") is not None else None
            ),
            "SeasonNumber": (
                str(tvInfo["season"]) if tvInfo.get("season") is not None else None
            ),
            "seriesid": tvInfo.get("seriesId"),
            "IMDB_ID": tvInfo.get("imdbId"),
            "EpisodeName": tvInfo.get("episodeTitle"),
        }
        changed = False
        for tag, value in updates.items():
            changed = self._setXmlFieldIfMissing(root, tag, value) or changed
        return root, changed

    def _writeEpisodeMetadataFile(self, destFile: Path, root: ET.Element) -> None:
        """Write an episode metadata XML file to *destFile*."""
        logger.action("update episode metadata:")
        logger.info(f"  {destFile.name}")
        if self.dryRun:
            return

        self._writeXml(destFile, root)
        logger.info("  episode metadata written")

    def _replicateTvMetadata(
        self,
        sourceFile: Path,
        showDir: Path,
        seasonDir: Path,
        tvInfo: dict,
        destFile: Optional[Path] = None,
    ) -> None:
        """
        Copy supported MCM TV-show companion files into show and season folders.

        Args:
            sourceFile: Episode file being moved.
            showDir: Destination show directory.
            seasonDir: Destination season directory.
            tvInfo: Parsed or inferred TV metadata used for template creation
                    when no episode XML exists yet.
        """
        sourceSeasonDir = sourceFile.parent
        sourceHasSeasonContext = (
            sourceSeasonDir != self.sourceDir and sourceSeasonDir.is_dir()
        )

        logger.info("replicating MCM metadata")

        if re.match(r"^season\b", sourceSeasonDir.name, re.IGNORECASE):
            sourceShowDir = sourceSeasonDir.parent
            if sourceShowDir != self.sourceDir:
                showMetadataFiles = self._collectMatchingFiles(
                    sourceShowDir, self._TV_SHOW_MCM_PATTERNS
                )
                self._copyFilesIntoDir(showMetadataFiles, showDir)

        if sourceHasSeasonContext:
            seasonMetadataFiles = self._collectMatchingFiles(
                sourceSeasonDir, self._TV_SEASON_MCM_PATTERNS
            )
            self._copyFilesIntoDir(seasonMetadataFiles, seasonDir)

        self._ensureSeriesMetadata(showDir, tvInfo)
        self._ensureTvDvdIdMetadata(sourceFile, showDir, tvInfo)

        metadataDir = sourceSeasonDir / "metadata" if sourceHasSeasonContext else None
        episodeMetadataFile = (
            metadataDir / f"{sourceFile.stem}.xml" if metadataDir else None
        )
        destMetadataDir = seasonDir / "metadata"
        destStem = destFile.stem if destFile else sourceFile.stem
        if not episodeMetadataFile or not episodeMetadataFile.exists():
            # New episodes generate a starter XML instead of copying an existing file.
            self._writeEpisodeMcmTemplate(
                sourceFile, destMetadataDir, tvInfo, destStem=destStem
            )
            return

        if destStem == sourceFile.stem:
            self._copyFilesIntoDir([episodeMetadataFile], destMetadataDir)
        else:
            self._copyFileIfMissing(
                episodeMetadataFile, destMetadataDir / f"{destStem}.xml"
            )

        imageName = self._extractEpisodeMetadataImage(episodeMetadataFile)
        if not imageName:
            return

        imagePath = metadataDir / imageName
        if imagePath.exists():
            self._copyFilesIntoDir([imagePath], destMetadataDir)

    def _isSampleLikeFolder(self, path: Path) -> bool:
        """Return True if the folder name indicates it is a sample/extras folder."""
        return mediaNameIsSample(path.name)

    def _hasRealVideoContent(self, folder: Path) -> bool:
        """
        Return True if folder contains real video files outside of sample-like sub-folders.

        Args:
            folder: Directory to inspect recursively
        """
        for item in folder.rglob("*"):
            if item.is_file() and item.suffix.lower() in VIDEO_EXTENSIONS:
                if mediaNameIsAncillary(item.name):
                    continue
                # Ignore files that live inside a sample-like folder
                relativeParts = item.relative_to(folder).parts
                if any(
                    self._isSampleLikeFolder(Path(part)) for part in relativeParts[:-1]
                ):
                    continue
                return True
        return False

    def _renameExtrasFolders(self) -> None:
        """Rename local ``Extras`` folders to ``Featurettes`` before scanning files."""
        extrasFolders = sorted(
            (
                folder
                for folder in self.sourceDir.rglob("*")
                if folder.is_dir() and folder.name.casefold() == "extras"
            ),
            key=lambda folder: (len(folder.parts), str(folder)),
            reverse=True,
        )
        for folder in extrasFolders:
            destination = folder.with_name("Featurettes")
            if destination.exists():
                logger.warning("featurettes folder already exists: %s", destination)
                self._recordSummaryCleanup(
                    f"cleanup needed: {folder} conflicts with existing {destination}"
                )
                continue
            logger.action("rename folder: %s -> %s", folder, destination)
            self._recordSummaryRename(folder, destination)
            if self.dryRun:
                continue
            try:
                self.filesystem.rename(folder, destination)
            except Exception as e:
                logger.error("failed to rename %s: %s", folder, e)

    def _shouldIgnoreLocalVideoFile(self, videoFile: Path) -> bool:
        """Return True when *videoFile* lives inside an ignored local subfolder."""
        try:
            relativePath = videoFile.relative_to(self.sourceDir)
        except ValueError:
            relativePath = videoFile
        return any(
            part.casefold() in _IGNORED_LOCAL_FOLDER_NAMES
            for part in relativePath.parts[:-1]
        )

    def _cleanPathIsContained(self, path: Path) -> bool:
        """Exclude symlinks, escaped paths and the retained cleanup quarantine."""
        try:
            relative = path.relative_to(self.sourceDir)
            path.resolve().relative_to(self.sourceDir.resolve())
        except ValueError:
            return False
        return (
            not any(
                self.sourceDir.joinpath(*relative.parts[:index]).is_symlink()
                for index in range(1, len(relative.parts) + 1)
            )
            and ".organiseMyVideo-quarantine" not in relative.parts
        )

    def sourceLibraryOverlap(self) -> Optional[Path]:
        """Return a library store the source is, contains or lies inside."""
        movieDirs, videoDirs = self._loadConfiguredStorageLocations()
        if movieDirs is None or videoDirs is None:
            discoveredMovies, discoveredTv = self._scanMountedStorageLocations()
            movieDirs = discoveredMovies if movieDirs is None else movieDirs
            videoDirs = discoveredTv if videoDirs is None else videoDirs

        source = self.sourceDir.resolve()
        for store in [*movieDirs, *videoDirs]:
            resolved = store.resolve()
            if (
                source == resolved
                or source in resolved.parents
                or resolved in source.parents
            ):
                return store
        return None

    def _cleanSourceRefused(self, stats: dict) -> bool:
        """Record an error and return True when the source overlaps a library."""
        store = self.sourceLibraryOverlap()
        if store is None:
            return False
        logger.error(
            f"refusing to clean {self.sourceDir}: it overlaps library store {store}"
        )
        stats["errors"] += 1
        return True

    def cleanNames(self) -> dict:
        """
        Strip known torrent/index prefixes from file and directory names in the source directory.

        Returns:
            Dictionary with counts: {'renamed': int, 'skipped': int, 'errors': int}
        """
        logger.doing("starting clean of prefixed names")

        stats = {"renamed": 0, "skipped": 0, "errors": 0}

        if not self.sourceDir.exists():
            logger.error(f"source directory does not exist: {self.sourceDir}")
            return stats
        if self._cleanSourceRefused(stats):
            return stats

        for entry in sorted(self.sourceDir.iterdir()):
            oldName = entry.name
            if not self._cleanPathIsContained(entry):
                continue
            newName = incomingNameNormalise(oldName)

            if newName == oldName:
                continue
            if not newName:
                stats["skipped"] += 1
                continue

            newPath = entry.parent / newName
            if newPath == self.sourceDir or not self._cleanPathIsContained(newPath):
                stats["errors"] += 1
                continue

            try:
                if not self.dryRun:
                    self.filesystem.rename(entry, newPath)
                logger.action(f"rename: {oldName} → {newName}")
                self._recordSummaryRename(entry, newPath)
                stats["renamed"] += 1
            except FileExistsError:
                logger.error(f"target already exists, skipping: {newName}")
                stats["errors"] += 1
            except PermissionError:
                logger.error(f"permission denied renaming: {oldName}")
                stats["errors"] += 1
            except Exception as e:
                logger.error(f"error renaming {oldName}: {e}")
                stats["errors"] += 1

        logger.done("clean names complete")
        return stats

    def cleanEmptyFolders(self) -> dict:
        """
        Remove sub-folders in the source directory that contain no real video files.

        Folders whose only video content is inside sample-like sub-folders are
        treated as empty and removed together with their contents.

        Returns:
            Dictionary with counts: {'removed': int, 'skipped': int, 'errors': int}
        """
        logger.doing("starting clean of empty folders")

        stats = {"removed": 0, "skipped": 0, "errors": 0}

        if not self.sourceDir.exists():
            logger.error(f"source directory does not exist: {self.sourceDir}")
            return stats
        if self._cleanSourceRefused(stats):
            return stats

        # Select complete eligible trees first: quarantine a sample-only release
        # once rather than separately moving each nested sample directory.
        retained = []
        for subDir in sorted(
            self.sourceDir.rglob("*"), key=lambda p: (len(p.parts), str(p))
        ):
            if not self._cleanPathIsContained(subDir) or not subDir.is_dir():
                continue
            if any(parent in subDir.parents for parent in retained):
                continue
            if self._hasRealVideoContent(subDir):
                logger.value("keeping (has video content)", subDir.name)
                stats["skipped"] += 1
                continue
            if (
                subDir.name.casefold() == "metadata"
                and subDir.parent != self.sourceDir
                and self._hasRealVideoContent(subDir.parent)
            ):
                logger.value("keeping (title metadata)", subDir)
                stats["skipped"] += 1
                continue

            retained.append(subDir)
            try:
                # A supplied filesystem collaborator must respect this command's
                # destination boundary as well as its source boundary.
                quarantineRoot = (
                    self.filesystem.quarantineRoot
                    or self.sourceDir / ".organiseMyVideo-quarantine"
                )
                Path(quarantineRoot).resolve().relative_to(self.sourceDir.resolve())
                quarantinePath = self.filesystem.quarantine(
                    subDir, sourceRoot=self.sourceDir
                )
                logger.action(f"quarantine folder: {subDir} -> {quarantinePath}")
                self._recordSummaryCleanup(
                    f"quarantine folder: {subDir} -> {quarantinePath}"
                )
                stats["removed"] += 1
            except Exception as e:
                logger.error(f"failed to remove {subDir}: {e}")
                stats["errors"] += 1

        logger.done(f"clean complete")
        return stats

    def _writeXml(self, path: Path, root: ET.Element) -> None:
        """Atomically write an XML document through the filesystem boundary."""
        content = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        self.filesystem.writeBytes(path, content, stateKind="metadata")
