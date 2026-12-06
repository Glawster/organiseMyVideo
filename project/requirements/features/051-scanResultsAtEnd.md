# 051: Show library scan results after the progress line

## Status

Completed

## Outcome

As the owner of the media stores, I need the library scans to show their
warnings after the progress line finishes, so that I can watch the progress and
then read the results as one list.

## Context

On 2026-12-06, while testing [REQ-044](044-replaceExistingMovieFile.md), the
repair scan after `media organise` printed warnings such as "movie file possibly
incomplete" and "movie identity conflict" between progress updates. Some started
on the same line as the progress bar. The owner asked for the output to be
captured and shown at the end of the scan.

## Scope

- During the movie and TV library scans, hold the results that each item logs,
  from every organiseMyVideo module, instead of showing them between progress
  updates.
- When the scan finishes, or fails, finish the progress line and show the held
  results under `Movie library scan results:` or `TV library scan results:`.
  Show no heading when there are no results.
- Before any prompt during a scan, show the held results first, so a question is
  never asked without the results that led to it.

## Out of scope

- The log file, which still records each result when it happens.
- Other progress lines, such as camera history and catalogue loading.
- Grouping, sorting or suppressing repeated warnings.

## Acceptance criteria

1. Given a movie library with two identity conflicts, when the scan runs on a
   terminal, then no warning is shown while the progress line is active, and
   both are shown after the line finishes, under the heading.
2. Given a scan with no results, when it finishes, then no heading is shown.
3. Given a held result and a prompt during the scan, when the prompt is shown,
   then the result is shown before it and not again at the end.
4. Given a scan that fails, when it stops, then the held results are still shown.
5. Given a result logged through a module other than the scan's own, such as the
   movie identity review, when the scan runs, then it is held too.

## Dependencies and decisions

- Builds on the per-item log buffering in `organiseMyVideo/videoRescan.py`, which
  held each item's results until that item's progress update.

## Verification

- `tests/test_scanResultsAtEnd.py`.
- A `library rescan --target movies` dry run on 2026-12-06 in a pseudo-terminal:
  the progress line ran without interruption and its 20 warnings were shown
  after it under the heading.

## Traceability

- Implementation: `organiseMyVideo/videoRescan.py`, `organiseMyVideo/video.py`
- Tests: `tests/test_scanResultsAtEnd.py`
- Documentation: `documentation/commandLineInterface.md`
- Pull request: none; merged locally from `feature/051-scanWarningsAtEnd`
- Agent runs: None

## Change history

- 2026-12-06: created and completed — the owner asked for scan output to be
  captured and shown at the end of the scan.
