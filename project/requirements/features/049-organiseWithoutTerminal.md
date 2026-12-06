# 049: Organise without a terminal

## Status

Completed

## Outcome

As the owner running OMV from scripts or cron, I need `media organise` to stop
with a clear message before doing anything when it has no terminal to ask its
questions in, so that an unattended run never ends in a traceback halfway
through filing.

## Context

On 2026-12-05 a dry run of the daily workflow ran `media organise` with no
terminal. It started filing, reached its first "Is this correct?" question and
crashed with `EOFError`. `--auto` already runs without questions, but nothing
pointed to it.

## Scope

- `media organise` without `--auto`, and with no terminal on standard input,
  refuses to start and names `--auto`.
- `--auto` and `--adult` runs, which ask nothing, run without a terminal.

## Out of scope

- Questions asked by other commands, which already skip prompts without a
  terminal.

## Acceptance criteria

1. Given no terminal and no `--auto`, when `media organise` runs, then it exits
   with status 2 and a message naming `--auto`, before any organiser is built.
2. Given no terminal and `--auto`, when `media organise` runs, then it files
   without asking.

## Dependencies and decisions

- Delivered with the `source` part of
  [REQ-042](042-storagePathsAndCamelCaseNames.md), found in the same dry run.

## Verification

- `tests/test_cli.py`: the terminal and `--auto` tests, and the configured and
  explicit source tests for REQ-042.
- Full `pytest` run.

## Traceability

- Implementation: `organiseMyVideo/mainLegacy.py`
- Tests: `tests/test_cli.py`, `tests/conftest.py`
- Documentation: `documentation/commandLineInterface.md`, `README.md`
- Pull request: none; merged locally from `bugfix/049-organiseSourceAndPrompts`
- Agent runs: None

## Change history

- 2026-12-06: created and completed — `media organise` crashed in a dry run
  without a terminal.
