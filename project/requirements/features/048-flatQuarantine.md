# 048: Flat quarantine folder

## Status

Completed

## Outcome

As the owner of the media stores, I need quarantined items placed directly in
`.organiseMyVideo-quarantine`, without a dated subfolder for each run, so that
the quarantine is easy to browse and empty.

## Context

[REQ-007](007-filesystemSafety.md) moved cleanup targets into
`.organiseMyVideo-quarantine/<UTC timestamp>/`. After
[REQ-046](046-adultVideoFiling.md) quarantined six tracker files with the same
name, the quarantine held six dated folders of one file each. On 2026-11-21 the
user asked for no date subfolder.

## Scope

- Quarantine every item directly into `.organiseMyVideo-quarantine` for all
  workflows that use the filesystem safety boundary.
- Give a name that is already taken a number before its extension, as
  `name (2).ext`. Number a folder's whole name, as `Show.2020 (2)`.
- Give each item planned in a dry run a distinct name, even though nothing is
  created.

## Out of scope

- Moving items already in dated quarantine folders.
- A purge command.

## Acceptance criteria

1. Given a file quarantined from a source, when it is moved, then it sits
   directly in `.organiseMyVideo-quarantine` under its own name.
2. Given three files with the same name, when they are quarantined, then they
   become `name.nfo`, `name (2).nfo` and `name (3).nfo` in the same folder.
3. Given a folder whose name is taken, when it is quarantined, then its whole
   name is numbered.
4. Given two same-named files in a dry run, when they are planned, then the
   planned names differ and nothing is created.

## Dependencies and decisions

- [REQ-007](007-filesystemSafety.md) and
  [ADR-003](../../adr/003-filesystemSafetyBoundary.md): the quarantine
  boundary. The ADR's unique, source-filesystem quarantine still holds.
- The quarantine date is now only in the run log. No purge exists yet, so
  nothing depends on the dated folders.

## Verification

- Unit tests in `tests/test_filesystemOperations.py` for placement, numbering,
  folders and dry-run planning.
- The existing quarantine tests for clean, torrent, Grok and adult workflows.

## Change history

- 2026-11-21: created and completed — user preference for no dated quarantine
  subfolder.
