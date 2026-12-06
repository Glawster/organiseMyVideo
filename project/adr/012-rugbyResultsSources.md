# ADR-012: Rugby results from a local fixtures file and cached website results

## Status

Accepted — 2026-12-06

## Context

[REQ-041](../requirements/features/041-rugbyVideoFiling.md) files rugby matches
only when a dated results source confirms the date, home and away order, and
round. Names alone are not enough.

Checks on 2026-12-06 found that the chosen sites, RugbyPass, thepwr.com and
gloucesterrugby.co.uk, all return their fixtures in the page without a login.
Each uses a different format: RugbyPass renders HTML, and gloucesterrugby.co.uk
embeds an encoded data payload. RugbyPass shows only the current season, and
asking for an older season returns the current one. No source was found for the
Nations Championship, which began in 2026.

## Decision

Results come from two places, merged into one list of fixtures:

1. **A local fixtures file**, `~/.config/organiseMyVideo/rugbyFixtures.json`,
   which the owner edits. It holds earlier seasons, the Nations Championship and
   any correction. A fixture in this file always wins over a fetched one for the
   same match.
2. **Cached website results**, in
   `~/.local/state/organiseMyVideo/rugbyResultsCache.json`. Each reader fetches
   one site's current-season page and parses it into fixtures. A run refreshes a
   source only when `--refresh-results` is given or its cache entry is older than
   one day. A failed fetch or parse keeps the previous cache, warns, and is never
   fatal: the affected matches are held for review.

Every fixture records where it came from, so the plan shows its evidence.

A file is filed only when exactly one fixture fits it. Two or more fits, or none,
hold it for review. The owner resolves a held file by adding the fixture to the
local file, or by naming it on the command line with `--fixture`.

Website reading is isolated behind one small reader per site, each tested
against a saved page, so that a site change breaks only its reader.

## Consequences

- Earlier seasons need fixtures entered by hand before their files can be filed.
- Filing never depends on a website being reachable.
- A site redesign stops new results from that site until its reader is fixed,
  and the run says so.
- The cache and fixtures file are application state and configuration, written
  through the existing state filesystem boundary.
