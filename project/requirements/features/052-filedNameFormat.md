# 052: Filed rugby and adult name format

## Status

Completed

## Outcome

As the owner of the media stores, I need filed rugby matches and adult scenes to
use one name format, dated `yymmdd` and joined with `-` rather than ` - `, so
that the names I file are consistent.

## Context

On 2026-12-06 the owner first asked for `yyyymmdd` dates "for all" filings, then
settled on `yymmdd` throughout, with every ` - ` made `-`. Rugby matches had
been filed as `YYYY-MM-DD <Home> v <Away> - …` and adult scenes as
`<Studio> - yymmdd - …`. Movie and TV names have no ` - ` separators, and camera
media is filed into `YYYY/MM/DD/` folders under its original file names, so
neither changes.

A `--rugby --tidy` command was built to rename the existing rugby files and was
used once. The owner then asked to withdraw `--tidy` altogether, including the
adult `--tidy` from [REQ-047](047-adultTitleWords.md).

## Scope

- Rugby files: `<yymmdd> <Home> v <Away>-<Competition> <Round>.<ext>`, for
  example `261121 England v New Zealand-Nations Championship R6.mkv`
  ([REQ-041](041-rugbyVideoFiling.md)).
- Adult files: `<Studio>-<yymmdd>-<Performers>-<Title>.<ext>`, for example
  `PervMom-261004-Lexi Luna.mp4` ([REQ-046](046-adultVideoFiling.md)). Any
  ` - ` inside a title, and any reserved separator such as `:` or `/`, becomes
  `-`.
- Remove `media organise --tidy` for `--adult` and `--rugby`. Title words from
  `adultTitleWords.json` still apply when a scene is filed.
- Rename the files already filed once, recording each rename.

## Out of scope

- Movie, TV and camera names.
- Fixture dates given with `--fixture` or in `rugbyFixtures.json`, which stay
  `YYYY-MM-DD`.
- Files OMV did not file, such as undated web videos in the rugby store and
  adult folders that are not in the studio convention.
- Re-applying edited title words to scenes already filed.

## Acceptance criteria

1. Given a rugby match that fits one fixture, when it is filed, then its name
   starts with the match date as `yymmdd` and contains no ` - `.
2. Given an adult scene, when it is filed, then its name is
   `<Studio>-<yymmdd>-<Performers>[-<Title>]` and contains no ` - `.
3. Given `media organise --tidy`, with or without `--adult` or `--rugby`, when
   the command is parsed, then it is refused as an unrecognised argument.
4. Given configured title words, when a scene is filed, then they are still
   applied to its title.

## Dependencies and decisions

- Withdraws the `--tidy` part of [REQ-047](047-adultTitleWords.md).
- A rugby date before 2000 loses its century in the name; the season folder,
  such as `British Lions/1989/`, still shows it.

## Verification

- `tests/test_dateFormat.py`, and the updated naming tests in
  `tests/test_rugbyFiling.py` and `tests/test_adultFiling.py`.
- 2026-12-06: the 205 rugby files in `/mnt/raid/Rugby` and the 34 adult scenes
  in `/mnt/myVideo/decrypted/Pron/toMove` were renamed to the final format with
  0 conflicts. Each rename is recorded in
  `~/.local/state/organiseMyVideo/nameFormatRename.jsonl`. An earlier
  `yyyymmdd` pass is recorded in `rugbyFiling.jsonl` and
  `adultDateRename.jsonl` in the same folder.

## Traceability

- Implementation: `organiseMyVideo/rugbyFiling.py`,
  `organiseMyVideo/adultFiling.py`, `organiseMyVideo/adultTitleWords.py`,
  `organiseMyVideo/mainLegacy.py`
- Tests: `tests/test_dateFormat.py`, `tests/test_rugbyFiling.py`,
  `tests/test_adultFiling.py`
- Documentation: `documentation/commandLineInterface.md`, `README.md`
- Pull request: none; merged locally from `feature/052-yyyymmddDates`
- Agent runs: None

## Change history

- 2026-12-06: created and completed — the owner asked for `yyyymmdd` dates,
  then for `--tidy` to be withdrawn, then for `yymmdd` with `-` separators.
