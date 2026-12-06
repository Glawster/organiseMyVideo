# 050: Hold rugby matches out of movie and TV filing

## Status

Completed

## Outcome

As the owner of the media stores, I need `media organise` to leave rugby matches
in the staging folder and tell me about them, so that a match is never filed as a
movie such as `Ru (2026)`.

## Context

On 2026-12-05 a dry run of the daily workflow planned both
`RU.2026.Nations.Championship.R06.England.v.New.Zealand...mkv` and
`RU.2026.Nations.Championship.R06.Ireland.v.South.Africa...mkv` as the same movie,
`/mnt/raid/Movies/Ru (2026)/Ru (2026).mkv`. Proper rugby filing is
[REQ-041](041-rugbyVideoFiling.md), which waits on results-source decisions.

## Scope

- Recognise a rugby match when its file name, or a folder between the source
  and the file, starts with an `RU.<year>.` release name, the form in which
  matches reach the staging folder.
- In `media organise`, leave each match in place, warn with its path and the
  reason, and count it as `Rugby held` in the summary.

## Out of scope

- Filing matches into the rugby store, which is REQ-041.
- Free-form YouTube names such as `14 FULL MATCH Exeter Chiefs v ...`. Those
  downloads go to `~/Downloads`, which `media organise` does not read; the owner
  confirmed this on 2026-12-06.

## Acceptance criteria

1. Given an `RU.2026.Nations.Championship...` file in the source, when
   `media organise` runs, then it stays in place, no movie or TV move is planned,
   and a "held rugby match" warning names it and the reason.
2. Given `RU.<year>.` release names, when they are checked, then each is
   recognised as a match.
3. Given movie and TV names, including `Rush.2013...` and
   `Friends.S04E15.The One with All the Rugby.mkv`, when they are checked, then
   none is recognised as a match.
4. Given a plain-named video inside an `RU.<year>.` season-pack folder in the
   source, when it is checked, then it is recognised from the folder.

## Dependencies and decisions

- [REQ-041](041-rugbyVideoFiling.md): will replace holding with filing.

## Verification

- `tests/test_rugbyDetection.py`.
- The detector checked against all videos in the movie and TV stores on
  2026-12-06, with no matches.
- A `media organise --auto` dry run against `/mnt/video/toFile`.

## Traceability

- Implementation: `organiseMyVideo/rugbyDetection.py`, `organiseMyVideo/videoMove.py`
- Tests: `tests/test_rugbyDetection.py`
- Documentation: `documentation/commandLineInterface.md`
- Pull request: none; merged locally from `feature/050-rugbyHold`
- Agent runs: None

## Change history

- 2026-12-06: created and completed — rugby matches in `toFile` were planned as a
  movie in the daily-workflow dry run.
