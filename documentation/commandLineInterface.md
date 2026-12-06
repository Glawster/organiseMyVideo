# Command-line interface

## Entry points

The module and installed console script are equivalent:

```bash
python -m organiseMyVideo --help
organiseMyVideo --help
```

Both call `organiseMyVideo.__main__:main`. The application uses
`organiseMyProjects.logUtils` directly and intentionally maintains log and
configuration files in its documented user-state locations. Importing the
package must not copy, move, rename, or delete media.

## Canonical commands

New scripts and documentation should use the object/action hierarchy:

```bash
organiseMyVideo media organise [SOURCE]
organiseMyVideo media organise [-s SOURCE]
organiseMyVideo media organise --merge
organiseMyVideo media organise --auto --replace
organiseMyVideo media organise --adult [SOURCE] [--destination PATH]
organiseMyVideo media organise --adult --tidy [--destination PATH]
organiseMyVideo media clean [SOURCE]
organiseMyVideo media clean [-s SOURCE]
organiseMyVideo library rescan [SOURCE] [--target both|movies|tv]
organiseMyVideo library rescan [-s SOURCE] [--target both|movies|tv]
organiseMyVideo torrent maintain [SOURCE] [--clean-names]
organiseMyVideo torrent maintain [-s SOURCE] [--clean-names]
organiseMyVideo grok --import-firefox
organiseMyVideo grok --reset
organiseMyVideo grok --scan
organiseMyVideo camera inventory [SOURCE] --card ID
organiseMyVideo camera inventory [-s SOURCE] --card ID
organiseMyVideo camera inventory --card ID
```

Every canonical action that accepts one filesystem source accepts either the
positional `SOURCE` form or `-s SOURCE` / `--source SOURCE`. The two forms are
aliases for the same value. Existing positional commands remain valid.

Every command level supports `--help`. A source supplied to a canonical command
must exist and be a directory before domain services are constructed.

## Universal options

The executable supports:

- `--help` for contextual help;
- `--version` for the installed package version;
- `--confirm` to authorize changes, with dry-run as the default;
- `--debug` for debug-level logging; and
- `--quiet` for errors-only logging.

Shared behavioral options may be placed before the command hierarchy or after
the final action. `--debug` enables the DEBUG logging level.

The top-level `-s/--source` remains part of the legacy compatibility interface.
Canonical commands own their own `-s/--source` alias so a command such as
`organiseMyVideo camera inventory -s /media/card` is valid and does not depend
on where the option appears relative to the command hierarchy.

## Grok actions

The `grok` command requires exactly one mutually exclusive action:

- `--import-firefox` imports the authenticated grok.com session from Firefox;
- `--scan` scans and downloads the account's generated Imagine media; and
- `--reset` quarantines saved session configuration.

Add `--confirm` to perform writes; otherwise the selected action uses dry-run
behaviour where applicable.

## Camera inventory

The `camera inventory` action catalogues a mounted SD card or copied card
directory against an operator-assigned positive integer card ID. The source may
be supplied positionally or with `-s/--source`. GoPro, DJI, and dash-cam layouts
are recognised, as are Canon-style SLR `DCIM/100CANON` trees. Dry-run prints
date range, sold card size (32, 64, 128, or 256 GB), free space, and file
counts. `--confirm` writes a SQLite snapshot in the
shared media catalogue, writes `organiseMyVideo.NNN` onto the card, and
describes sampled `.THM` thumbnails (or JPEGs) through xAI. After that file
exists, `--card` may be omitted. To change the ID, pass
`--card NEW --reassign --confirm`. The UI should show card size and remaining
space from `catalogueCardsList()` rather than USB-reader brand strings. USB
thumb drives will use the same numbered list
([REQ-015](../project/requirements/features/015-usbVolumeInventory.md)).
`--brand` remains optional when the operator wants to store a make by hand.
Omitting `SOURCE` shows the latest stored snapshot for that card ID. See
[Camera card inventory](cameraInventory.md) and
[Media catalogue](mediaCatalogue.md).

`media organise --merge` consolidates duplicate TV and movie folders that
share a catalogue provider ID into the most complete existing folder.
Dry-run is the default; `--confirm` performs moves. Same-name folders
without IMDb/TMDB (movies) or TVDB/TMDB/IMDb (TV) are not merged. TV show
folders that begin with `The` are stored as `Name, The`; movie folders
as `Name, The (Year)`. Titles and media filenames keep `The Name`. Season
folders are rewritten to unpadded `Season N`. Organise and merge own library
folder normalisation; `media clean` does not. Merge discovers duplicates from the current
filesystem, then reconciles catalogue location state for every storage root
it could list. That reconcile runs on a dry-run as well as after a confirmed
merge, including when no duplicate group was found. A confirmed move also
points the moved catalogue row at the new path and keeps the old path as
`stale`.

When `media organise` files a movie, it uses an existing folder in any movie
store that names the same film: case, punctuation, spacing and `The` placement
are ignored, so `Insidious The Last Key (2018)` files into
`Insidious - The Last Key (2018)`. When more than one folder matches, the movie
is not filed and the folders are listed for review.

### Replacing a movie file

When a staged movie collides with the feature file already in its folder,
including one with a different extension such as an `.mp4` for a new `.mkv`,
`media organise` can replace it
([REQ-044](../project/requirements/features/044-replaceExistingMovieFile.md)):

- An interactive run shows both files' paths, sizes, durations and resolutions
  and asks `Replace existing? [y/N]` before each replacement. The default is no.
- An `--auto` run replaces only with `--replace`, and then does not ask.
  Without it, the collision is reported and both files stay as they are.
- A dry run lists each planned replacement and asks nothing.
- A replacement is refused when the folder's `movie.xml` names a different
  film, when the new file cannot be probed, or when it is materially shorter
  than the existing one (at least 15 minutes and a quarter shorter). Samples and
  a folder in the way of the file name are never replaced.

The new file is moved into the movie folder under a hidden name, the old file
is moved into `.organiseMyVideo-quarantine` at the root of its movie store, and
the new file is then renamed to the canonical name. `movie.xml`, artwork and
subtitles stay; subtitles named after the old file are reported as possibly
out of sync. Each step is recorded in
`~/.local/state/organiseMyVideo/movieReplacements.jsonl` with the staged,
canonical and quarantined paths and both SHA-256 checksums, so the old file can
be moved back. If a step fails, the completed steps are undone, the failure is
reported, and the command exits non-zero. TV episodes are not replaced.

`media locate` reads catalogued TV show folders. `--show NAME` selects a
case-insensitive exact or partial name. Omitting `--show` lists every
catalogued show. Each folder is printed as `current` or `unverified`, and
`--all` also prints `stale` locations. `current` means an authoritative scan saw
the folder and it is still present. `stale` means that scan's root was listed
and the folder was absent, and the next scan removes the location from the
catalogue. `unverified` means the catalogue has not confirmed the path, or the
folder is missing and its root was not listed. Locate does not delete rows.

`media scan` is non-destructive. It inspects movie and TV libraries, reports
naming/metadata/catalogue issues and proposed canonical paths, and may refresh
application/catalogue state without mutating media. Use `media scan --show NAME`
for focused inspection or `media scan --all` for exhaustive episode-level
inspection and catalogue refresh. The older `library rescan` command can still target one side
independently for compatibility and retains exhaustive behaviour. The Qt browser is
expected to query the catalogue rather than walk disks.

A different movie title, or any different release year, is an identity conflict
during movie scan and when a parsed movie is moved. The report names the
current title and year, the proposed title and year, the evidence that
disagreed (usually `movie.xml`), and any IMDb id, TMDB id, or runtime already
stored. The folder and file stay where they are, `movie.xml` is left
unchanged, and no online lookup is made to decide which film is correct.
Punctuation, spacing, and filesystem-safe substitutions are proposed when the
title and year agree. A metadata title that only changes capitals does not
replace an already capitalised title. Dry-run and `--confirm` both refuse the
conflict. Apply approved canonical repairs using `media organise --confirm`;
scan aliases remain observational even with compatibility `--confirm`.

The folder and filename are made safe before that rename is planned.
`\`, `/`, `:`, and `|` become ` - `. `?`, `*`, `<`, `>`, and `"` are removed,
so a title such as `Thunderbolts*` is planned as `Thunderbolts` and is not
passed to `rename()`. Removing those characters does not make a different
title or year safe. Recognisable sample variants and video inside sample folders are not treated as
feature media. When the safe folder or file already exists, the scan
reports a same-identity merge candidate, a possible duplicate feature file,
ignored ancillary media, or an unresolved collision. Neither side is
overwritten or deleted. A merge of the two folders is not performed.

## Incoming media cleaning

`media clean [SOURCE]` is restricted to the selected incoming/staging source
tree. It cleans staged release/site-name noise and may quarantine/remove empty
or sample-only staged folders when confirmed. It does not normalise established
TV show/season folders, rename library media, merge folders, or perform
catalogue-wide reconciliation. It refuses a source that is, contains or lies
inside a movie or TV store, and keeps a `metadata` folder whose parent holds
real video.

When a source or camera destination given on the command line differs from its
config value, an interactive run asks whether to replace that value. The default
is no. Runs with `--auto` or `--quiet`, or without a terminal, do not ask, and a
source that overlaps a library store is never offered.

`media organise`, `library rescan`, `torrent maintain`, `media scan` and
`media clean` all use `source` from config.json when no source is given. A
source on the command line takes precedence.

`media organise` asks questions while filing, so without a terminal, such as
from cron, it stops before doing anything unless `--auto` is given. `--adult`
and `--rugby` ask nothing and run either way.

`media organise` holds rugby matches in the source instead of filing them as
movies or TV, and reports each one as "held rugby match" with the reason, counted
as `Rugby held` in the summary. A file is a match when its name, or a folder
inside the source, starts with an `RU.<year>.` release name. Matches saved from
YouTube go to `~/Downloads`, which `media organise` does not read. File held
matches with `media organise --rugby`, described under
[Rugby match filing](#rugby-match-filing).

The normal workflow is:

```bash
organiseMyVideo media clean
organiseMyVideo media clean --confirm
organiseMyVideo media scan
organiseMyVideo media organise
```

After filing, `media organise` runs the library repair scan, which reconciles
catalogue location state from the storage roots it can list. That reconcile runs
on a dry-run too: the catalogue records what is on disk, and dry-run still
moves and renames no media.

While the movie and TV library scans show their progress line, the warnings and
renames they find are held back. They are shown together under
`Movie library scan results:` or `TV library scan results:` once the line
finishes, or earlier if the scan needs to ask a question. The log file still
records each one as it happens.

`media scan` may reuse the same name-normalisation rules in memory for
classification without filesystem writes. Trusted metadata takes precedence,
then the feature filename, then the cleaned enclosing folder. Cleanup quarantine
is retained under `.organiseMyVideo-quarantine` inside the selected source;
symlinks and retained quarantine are excluded from subsequent cleanup.

Multipart features retain their `-partN` suffix. Bounded sample tokens and
explicit release markers such as `RARBG.COM.mp4` are ancillary, never duplicate
features. All-uppercase movie titles receive readable casing; for example,
`TAYLOR SWIFT | THE ERAS TOUR` becomes `Taylor Swift - The Eras Tour`.
Already capitalised titles such as `Anyone But You` are preserved.

Run summaries are application state and are written under
`~/.local/state/organiseMyVideo/` (or `XDG_STATE_HOME`). They group related
movie folder/file renames and finish with a `Needs further investigation`
section for unresolved identity conflicts, merge candidates and possible
duplicates.

## Rugby match filing

`media organise --rugby [SOURCE]` files downloaded rugby matches into the rugby
store ([REQ-041](../project/requirements/features/041-rugbyVideoFiling.md)):

```bash
organiseMyVideo media organise --rugby                    # plan from "source"
organiseMyVideo media organise --rugby ~/Downloads        # saved web videos
organiseMyVideo media organise --rugby /mnt/raid/Rugby    # loose files in the store
organiseMyVideo media organise --rugby --confirm
```

Each match is filed as
`<store>/<competition folder>/<season year>/<YYYY-MM-DD> <Home> v <Away> - <Competition> <Round>.<ext>`,
for example
`Gloucester Hartpury/2025/2025-11-01 Exeter Chiefs v Gloucester-Hartpury - PWR R2.mp4`.
Club competitions use the season's start year, so a March 2025 match is in
`2024`; internationals use the year played. Lions tours name only the opponent,
and halves and highlights end with ` Part 1`, ` Part 2` or ` Highlights`.

A match is filed only when exactly one fixture fits its name, and the plan shows
that fixture as evidence. Fixtures come from
[ADR-012](../project/adr/012-rugbyResultsSources.md):

- `~/.config/organiseMyVideo/rugbyFixtures.json`, which you edit, for earlier
  seasons and corrections. It is a list of
  `{"date": "2025-03-02", "home": "Gloucester-Hartpury", "away": "Bristol Bears", "competition": "PWR", "round": "SF"}`.
  It wins over a fetched fixture for the same match.
- Results fetched from RugbyPass (PWR, Premiership, Champions Cup, Six Nations,
  internationals including the Nations Championship, Rugby Championship and
  World Cup) and gloucesterrugby.co.uk. They are cached in
  `~/.local/state/organiseMyVideo/rugbyResultsCache.json` for a day;
  `--refresh-results` fetches them now. A site that cannot be read is reported
  and the run carries on with what it has.

A name with no fitting fixture, or several, is held for review with the
candidates listed. Play it to check the date or score, then give the fixture with
`--fixture "2025-03-02 Gloucester-Hartpury v Bristol Bears - PWR SF"` or add it
to the fixtures file. A competition or round in the download's name only narrows
the candidates, because downloads mislabel them; a date or year in the name must
agree.

Files that cannot be played are reported as damaged, and videos whose names are
not rugby matches are reported and left alone. An identical copy already in the
store is a duplicate; a different file for the same match is a conflict; neither
is overwritten. Moves between drives are copied and verified before the source
is removed, and each move is recorded with its checksum in
`~/.local/state/organiseMyVideo/rugbyFiling.jsonl`. The command exits non-zero
if a move fails.

When SOURCE is the store itself, only loose files at its top level are read. A
SOURCE inside the store, or containing it, is refused. `--rugby` cannot be
combined with `--merge`, `--replace`, `--adult` or `--tidy`.

| Config key | Purpose |
| --- | --- |
| `storage_locations.rugbyStore` | The rugby store; `--destination PATH` overrides it. Default `/mnt/raid/Rugby` |
| `storage_locations.rugbySource` | Default SOURCE for `--rugby`; otherwise `source` |
| `rugbyFixturesFile` | Another location for the fixtures file |
| `rugbyTeamNames` | Store spellings of team names, such as `{"Bath Rugby": "Bath"}` |
| `rugbyCompetitions` | Per competition: `folder`, `label`, `seasonYear` (`season` or `calendar`), `aliases` and `numbered` |

## Adult scene filing

`media organise --adult [SOURCE]` renames downloaded adult scenes and files
them into the collection's staging folder
([REQ-046](../project/requirements/features/046-adultVideoFiling.md)).
SOURCE defaults to `storage_locations.adultSource` in `config.json`, otherwise
`/mnt/video/toMove`. `--destination PATH` overrides
`storage_locations.adultDestination`, otherwise `/mnt/myVideo/decrypted/Pron/toMove`.
These two values are separate from the movie and TV `source`, which `--adult`
never reads. When SOURCE or `--destination` differs from its config value, the
command offers to save it. Dry-run is the default; `--confirm` moves files.

Each video is filed as `<Studio>/<Studio> - <yymmdd> - <Performers> - <Title>.<ext>`,
for example `PureTaboo/PureTaboo - 260526 - Sophia Locke - Her Loss His Gain.mp4`.
The title part is left out when the name has none, and several performers are
joined with `, `. Three name forms are recognised:

- scene releases such as `PervMom.26.10.04.Lexi.Luna.XXX.1080p.MP4-WRB[XC]`,
  read from the release folder name when the folder holds one video;
- `Studio - Performer, Performer - Title (dd.mm.yyyy) rq.mp4`; and
- `[Studio] Performers Title (yy.mm.dd)[720p].mp4`.

Scene and bracket names do not mark where performers end. The first two words,
and further names joined by `And`, are taken as performers, as is any known
performer: those listed in `adultPerformers` in `config.json` and those named
explicitly by hyphen-form files in the same run. Add a name to
`adultPerformers` when a scene puts a second performer straight after the
first without `And`.

Names without a recognisable studio and date are reported as unparsed and left
in place. An existing destination, or two videos planned to the same name, is
reported as a conflict and neither file changes. Moves go through the
filesystem safety boundary, so a move between drives is copied, verified and
only then removed from the source. Once a release folder's video has moved, its
tracker files (`.nfo`, `.txt`, `.url`, `.sfv`) are quarantined under
`SOURCE/.organiseMyVideo-quarantine` and the empty folder is removed. A folder
holding anything else is kept and reported. `--adult` cannot be combined with
`--merge`. The command exits non-zero if any move fails.

### Substituting words in adult titles

`adultTitleWords.json` in the destination folder maps words and phrases to
replacements in titles
([REQ-047](../project/requirements/features/047-adultTitleWords.md)):

```json
{"Anal": "Backdoor", "Full Movie": "", "DVDRip": ""}
```

Set `adultTitleWordsFile` in `config.json` to keep the file somewhere else.
`--tidy` never renames the words file itself. A
missing file means no words; a file that is not a JSON object or list stops the
command before anything changes. An empty replacement removes the word, and a
plain list removes every word in it. A replacement takes the case of the word it replaces, so `ANAL` becomes
`BACKDOOR` and `Anal` becomes `Backdoor`. Replacements are made
filesystem-safe. Matching ignores case and only changes whole words, so `cunt` does not change
`Scunthorpe`. A phrase also matches when its words are joined by dots, hyphens
or underscores. When a word is removed, the stray half of a hyphenated word is
dropped, so removing `Cock` turns `Cock-Hungry` into `Hungry`, and empty brackets and empty ` - `
parts are removed.

`media organise --adult` substitutes words in the title of each scene it files; studio,
date and performers are unchanged. `media organise --adult --tidy` renames
what is already in the destination instead of filing. It cleans every file and
folder name below the destination except hidden ones. In a
`Studio - yymmdd - Performers - Title` name only the title is cleaned. Media
and companion extensions are kept, so `Name.mp4.jpg` stays with `Name.mp4`,
and a folder is renamed after its contents. A name that already exists, or
that would be empty, is reported and left as it is. Dry-run is the default;
`--confirm` renames. `--tidy` refuses SOURCE, and warns and does nothing when
the word list is empty.

## Compatibility interface

The previous flags and the no-command organiser form remain supported without
deprecation warnings during Phase 3. `--clean`, `--rescan`, `--movie`, `--video`
and `--torrent` no longer appear in help, because `media clean`, `library rescan`
and `torrent maintain` replace them. Given after a command, such as
`media organise --clean`, they stop with the command to use. Examples include:

```bash
organiseMyVideo --source SOURCE
organiseMyVideo --source SOURCE --clean
organiseMyVideo --source SOURCE --rescan --movie
organiseMyVideo --source SOURCE --torrent --clean
```

The former `--non-interactive` and `--no-curses` options have been removed.
Use `media organise --auto` for unattended processing. The former top-level
Grok flags and `gallery` commands have been replaced by the `grok` options
shown above.

Canonical commands remain stable and documented for at least one minor release
before legacy warnings may begin. Removing a legacy form requires a later major
release, a dedicated requirement, migration notes, and evidence that maintained
automation has migrated.

## Status codes

Successful execution returns zero. Argument errors, conflicting modes, missing
canonical source directories, and handled runtime failures return non-zero.
Dry-run success still returns zero because no requested mutation failed.
