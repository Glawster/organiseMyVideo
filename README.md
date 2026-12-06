# organiseMyVideo

Moves video files from a staging directory to organised storage locations and can also clean torrent downloads.

## Documentation

- [Suite roadmap](../organiseMediaStudio/project/suiteRoadmap.md)
- [Media library organisation](../organiseMediaStudio/documentation/mediaLibraryOrganisation.md)

The README is the canonical entry point for repository documentation. The living guides are:

- [Camera capture-time correction](documentation/cameraCaptureCorrection.md): preview and confirm clock offsets for imports or existing folders.
- [Project coding guidelines](documentation/projectGuidelines.md)
- [Master agent instructions](.github/agent-instructions.md)
- [Copilot compatibility instructions](.github/copilot-instructions.md)
- [Repository layout](documentation/repositoryLayout.md)
- [Requirements management](documentation/requirementsManagement.md)
- [Repository-specific agent instructions](.github/additional-instructions.md)
- [Requirements index](project/requirements/requirementsIndex.md)
- [Architecture decisions](project/adr/adrIndex.md)
- [Standards adoption roadmap](project/roadmap.md)
- [Filesystem safety and quarantine](documentation/filesystemSafety.md)
- [Point-in-time reviews](project/reviews/reviewsIndex.md)
- [Imagine API archive](documentation/imagineArchive.md)
- [Camera media import development plan](documentation/cameraImport.md)
- [Camera card inventory](documentation/cameraInventory.md)
- [Removable media user guide](documentation/removableMediaUserGuide.md)
- [Media catalogue](documentation/mediaCatalogue.md)
- [Home video archive](documentation/homeVideo.md)
- [Command-line interface](documentation/commandLineInterface.md)

- **Movies** → `<movie location>/Title (Year)/`, in the configured locations such as `/mnt/movies/Movies` and `/mnt/raid/Movies` (`The Title` folders are stored as `Title, The (Year)`; the title stays `The Title`. A different title or release year in metadata is reported and is not applied as a rename. Filesystem-invalid characters are removed before a rename is planned, `Sample.mkv` is not treated as the feature, and an existing folder is found by title and year across every movie location, ignoring case, punctuation and `The` placement. An existing feature file is classified and left in place unless you agree to replace it; the old file is quarantined, never deleted.)
- **TV shows** → `<TV location>/Show Name/Season NN/`, in the configured locations such as `/mnt/video/TV` and `/mnt/raid/TV` (`The Name` folders are stored as `Name, The`; the show title stays `The Name`)
- **Home video** → `/mnt/media/homeVideo/` (GoPro, Drone, tape transfers, and other personal folders), with dated footage in `byDate/`
- **Staging/source folder** → `/mnt/video/toFile`, set as `source` in `~/.config/organiseMyVideo/config.json`. Commands that take a staging folder use it when none is given; without it they fall back to `/mnt/video2/toFile`, which no longer exists
- **Rugby matches** → `/mnt/raid/Rugby/<competition>/<season>/`, filed by `media organise --rugby` from fixtures confirmed by RugbyPass, gloucesterrugby.co.uk or your `rugbyFixtures.json`. Normal filing holds `RU.<year>.` matches in the staging folder for it; matches saved from YouTube go to `~/Downloads`, which normal filing does not read
- **Torrent download folder** → sibling `Downloads` folder next to the source directory, e.g. `/mnt/video/Downloads`

---

## Usage

### Canonical commands

Use the object/action command hierarchy for new invocations:

```bash
organiseMyVideo media organise /path/to/staging
organiseMyVideo media organise /path/to/staging --confirm
organiseMyVideo media organise --merge
organiseMyVideo media organise --merge --confirm
organiseMyVideo media organise --auto --replace --confirm
organiseMyVideo media organise --rugby
organiseMyVideo media organise --rugby ~/Downloads --confirm
organiseMyVideo media organise --adult
organiseMyVideo media organise --adult --confirm
organiseMyVideo media organise --adult --tidy
organiseMyVideo media clean /path/to/staging
organiseMyVideo media scan
organiseMyVideo media scan --source /path/to/staging
organiseMyVideo media scan --show Farscape
organiseMyVideo media scan --all
organiseMyVideo library rescan /path/to/staging --target movies
organiseMyVideo torrent maintain /path/to/staging --clean-names
organiseMyVideo grok --import-firefox --confirm
organiseMyVideo grok --scan --confirm
organiseMyVideo grok --reset --confirm

organiseMyVideo camera list
organiseMyVideo camera show --card 12
organiseMyVideo camera scan -s /media/card --card 12
organiseMyVideo camera scan -s /media/card --card 12 --confirm
organiseMyVideo camera archive -s /media/card --card 12
organiseMyVideo camera archive -s /media/card --card 12 --confirm
organiseMyVideo camera history --card 12
organiseMyVideo camera history --check
organiseMyVideo camera history --card 12 --check
organiseMyVideo camera location --card 12
organiseMyVideo camera location --card 12 --set CarBMW
organiseMyVideo camera format --card 12
organiseMyVideo camera format --card 12 --confirm
```

Run `organiseMyVideo --help` or append `--help` at any command level. See the
[command-line interface guide](documentation/commandLineInterface.md) for the
complete syntax and compatibility policy.

### Organise video files

```bash
python -m organiseMyVideo
python -m organiseMyVideo --source /path/to/staging
python -m organiseMyVideo --source /path/to/staging --confirm
python -m organiseMyVideo --source /path/to/staging --auto --confirm
python -m organiseMyVideo --rescan --confirm
python -m organiseMyVideo --debug
```

By default the script runs in **dry-run** mode. Add `--confirm` to actually make changes.

```bash
organiseMyVideo media locate
organiseMyVideo media locate --show Lanterns
organiseMyVideo media locate --movie "Zone 414"
```

`media locate` prints catalogued folders as `current` or `unverified`, and
`--all` also prints `stale` locations. Use `--movie TITLE` to find movies by case-insensitive exact or
partial title, optionally including the year (for example `"Zone 414 (2021)"`).
Movie results include their release year. `--movie` and `--show` are mutually
exclusive; omit both to list every catalogued TV show.

Use `organiseMyVideo media scan` for the normal existing-library scan. It scans
both movie and TV libraries together; there is no movie/video selector on this
canonical command. The normal source comes from the `source` setting in
`~/.config/organiseMyVideo/config.json`; `--source PATH` is an explicit override.
The normal TV scan checks show-level identity metadata and only descends into shows
that need repair. Use `--show NAME` for a focused repair across all TV roots,
matching normalized partial physical folder names or catalogue show titles, and
`--all` for the exhaustive episode-by-episode integrity scan and catalogue refresh.

The `media organise`, `media clean`, `library rescan`, and `torrent maintain`
commands accept a positional source or `-s`/`--source PATH`. An explicit source
option takes precedence when both are supplied.

`media clean` is restricted to that incoming/staging source tree. It does not
normalise TV show/season folders or perform library-wide reconciliation. Its
quarantine stays inside the source and is excluded from later cleanup. Scan uses
the shared name cleaner in memory; canonical library repairs belong to
`media organise --confirm`, even if scan receives compatibility `--confirm`.

### File adult scenes

`media organise --adult` renames downloads in `/mnt/video/toMove` to
`Studio - yymmdd - Performers - Title` and files them by studio under
`/mnt/myVideo/decrypted/Pron/toMove`. Both folders can be set in `config.json`.
Words in `adultTitleWords.json` in the destination folder are replaced or
removed in titles, and
`--tidy` applies the same list to what is already in the destination. See
[adult scene filing](documentation/commandLineInterface.md#adult-scene-filing).

### Clean source-folder names and remove empty folders

```bash
python -m organiseMyVideo --clean
python -m organiseMyVideo --clean --confirm
```

`--clean` by itself works only on the incoming video source tree:

- cleans staged release/site-name noise
- removes/quarantines empty subfolders
- treats folders with only sample content as empty
- does not normalise established movie/TV library folders

Recommended workflow:

```bash
organiseMyVideo media clean
organiseMyVideo media clean --confirm
organiseMyVideo media scan
organiseMyVideo media organise
```

### Clean torrent downloads

```bash
python -m organiseMyVideo --torrent
python -m organiseMyVideo --torrent --clean
python -m organiseMyVideo --torrent --clean --confirm
```

`--torrent` switches the script to torrent cleanup mode and uses the sibling `Downloads` folder for the current source path.

- `--torrent` deletes `.torrent` files for media already found in the library
- `--torrent --clean` also renames prefixed `.torrent` files such as `www.Torrenting.com - Example.torrent`
- only `.torrent` files are renamed; download directories are **not** renamed
- if a matching `.torrent` file is inside a download subdirectory and the movie/show is already in the library, the whole download folder is deleted

---

## Command-line options

| Option | Description |
|--------|-------------|
| `--source PATH` | Source directory containing files to organize. Defaults to `source` in config.json |
| `--confirm` | Execute changes. Without this flag the script runs as a dry-run |
| `--auto` | Run organisation without prompts and write run summary state under `~/.local/state/organiseMyVideo/`. Required when `media organise` runs without a terminal, such as from cron |
| `--replace` | With `media organise --auto`, replace a library movie's feature file with a newly staged copy of the same film without asking. Interactive runs ask `Replace existing? [y/N]` before each replacement |
| `--clean` | Clean the source directory, or when combined with `--torrent`, also clean prefixed `.torrent` names |
| `--refresh` | Rebuild the saved metadata library from storage before processing files |
| `--rescan` | Scan existing movie and TV libraries, repair movie metadata/artwork, canonicalise movie names, and rename TV episodes whose filename title still looks like release noise |
| `--movie` | With `--rescan`, limit repairs to movies |
| `--video` | With `--rescan`, limit repairs to TV/video episodes |
| `--torrent` | Run torrent cleanup against the `Downloads` folder that sits next to the source directory |
| `--debug` | Enable debug logging, including TVDB title payload debug lines |
| `--quiet` | Show errors only |
| `--version` | Display the installed package version |
| `grok --import-firefox` | Import grok.com cookies from Firefox after logging in |

For capture-time correction, QuickTime movie-header clock values have no stored
UTC offset: supply a naive `--actual` when the reference evidence is naive.
Explicit timezone-bearing metadata still requires a matching offset. Global
`--debug` enables logging without changing the camera command hierarchy. See
[capture-time correction](documentation/cameraCaptureCorrection.md).

Confirmed capture-time correction writes and verifies embedded JPEG/MP4 dates on
copies before removing originals. The journal retains original/corrected tags
and pre/post SHA-256 hashes. Resulting media can be corrected again from its
current state; each transformation preserves earlier immutable audit records.
Filesystem mtime receives the same offset only when
it is earlier than corrected capture time; later modification times are
preserved. This workflow requires ExifTool (included in the Conda environment).
