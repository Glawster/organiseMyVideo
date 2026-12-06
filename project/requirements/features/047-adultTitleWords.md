# 047: Adult title word substitution

## Status

Completed

## Outcome

As the owner of an adult video collection, I need configured words replaced
or removed in titles, both as scenes are filed and across what is already in the
staging folder, so that names are free of words I do not want to see.

## Context

[REQ-046](046-adultVideoFiling.md) files new scenes into
`/mnt/myVideo/decrypted/Pron/toMove`. That folder also holds earlier items
named by hand, such as `The Uranus Experiment 1999 Full Movie.mp4` and
`Fucking Boss Wife and Daughter/Fucking Boss Wife and Daughter.mp4` with a
matching `.mp4.jpg`. On 2026-11-21 the user asked for offending words to be
removed from titles and for the staging folder to be cleaned up.

## Scope

### Word list

- Read the words from their own JSON file, `adultTitleWords.json` in the
  destination folder, or from the path in `adultTitleWordsFile` in
  `config.json`. The file holds a map of word or
  phrase to replacement. An empty replacement removes the word.
  A plain list removes every word in it. A missing file means no words.
- Refuse to run, changing nothing, when the file cannot be read or holds
  neither a JSON object nor a list.
- Give each replacement the case style of the word it replaces: upper case,
  lower case or a leading capital.
- Make replacements filesystem-safe: `\`, `/`, `:` and `|` become spaces, and
  `?`, `*`, `<`, `>` and `"` are removed.
- Match whole words and phrases without regard to case. A phrase matches when
  its words are separated by spaces, dots, hyphens or underscores. A word
  inside a longer word is not matched.
- After a removal, tidy the name: collapse spaces, drop the stray half of a
  hyphenated word, remove empty brackets and empty ` - ` segments.

### Filing

- `media organise --adult` substitutes the words in the title only. Studio,
  date and performers are unchanged.

### Tidying the destination

Withdrawn on 2026-12-06 by [REQ-052](052-filedNameFormat.md): `--tidy` was
removed, and words now apply only when a scene is filed.

- Add `media organise --adult --tidy`, which renames entries already in the
  destination instead of filing. It accepts `--destination` and refuses SOURCE.
- Clean every file and folder name below the destination, except hidden ones
  and the words file itself.
- In a `Studio - yymmdd - Performers - Title` name clean only the title. In any
  other name clean the whole name.
- Keep media and companion extensions, so `Name.mp4.jpg` stays aligned with
  `Name.mp4`.
- Rename the contents of a folder before the folder itself.
- Default to a dry run. Change names only with `--confirm`.
- Never overwrite. Report a name that already exists, or that two entries would
  share, as a conflict. Report a name that would become empty. Leave both as
  they are.
- End with a summary of renamed, conflicts, empty names and failures. Exit
  non-zero if any rename failed.

## Out of scope

- Choosing the words, which the user maintains in config.
- Renaming performers or studios.
- Moving items into studio folders or otherwise reorganising the destination.
- Tidying outside the destination.

## Acceptance criteria

1. Given `adultTitleWords.json` holds `{"Full Movie": ""}`, when
   `The Uranus Experiment 1999 Full Movie.mp4` is tidied, then it becomes
   `The Uranus Experiment 1999.mp4`.
2. Given the word `Cock`, when the title `Cock-Hungry MILF` is cleaned, then it
   becomes `Hungry MILF`.
3. Given the word `cunt`, when `Scunthorpe Story` is cleaned, then it is
   unchanged.
4. Given a convention name whose performer matches a word, when it is
   tidied, then only the title changes.
5. Given a folder, its video and its `.mp4.jpg` that share a name, when they are
   tidied with `--confirm`, then all three are renamed consistently.
6. Given `--tidy` without `--confirm`, when it runs, then it prints the plan and
   changes nothing.
7. Given a cleaned name that already exists, or that would be empty, when it is
   tidied, then it is reported and both entries are unchanged.
8. Given a scene being filed, when its title contains a word, then the filed
   name omits it and the performers are unchanged.
9. Given an empty word list, when `--tidy` runs, then it warns and changes
   nothing.
10. Given `--tidy` without `--adult`, or with SOURCE, when the command is
    parsed, then it is refused.
11. Given `{"Anal": "Backdoor"}`, when `ANAL`, `anal` and `Anal` are cleaned,
    then they become `BACKDOOR`, `backdoor` and `Backdoor`.
12. Given `{"Cock": "Rooster"}`, when `Cock-Hungry` is cleaned, then it becomes
    `Rooster-Hungry`.
13. Given an `adultTitleWords.json` that is not valid JSON, when the command
    runs, then it reports the error, changes nothing and exits non-zero.

## Dependencies and decisions

- [REQ-046](046-adultVideoFiling.md): the filing workflow and naming
  convention.
- [ADR-003](../../adr/003-filesystemSafetyBoundary.md): renames go through the
  filesystem safety boundary.

## Verification

- Unit tests for whole-word and phrase matching, hyphen tidying and convention
  names.
- Workflow tests in temporary trees for dry-run, confirmed renames, companions,
  folders, hidden entries, conflicts and empty names.
- CLI tests for `--tidy`, its refusals and the configured word list.
- A dry-run plan from the real destination reviewed by the user.

## Change history

- 2026-12-06: `--tidy` withdrawn by [REQ-052](052-filedNameFormat.md) at the
  owner's request; acceptance criteria for `--tidy` no longer apply.
- 2026-11-21: completed — confirmed `--tidy` renamed four destination entries
  with no conflicts or errors.
- 2026-11-21: refined — keep the words in their own JSON file in the
  destination folder, at the user's request.
- 2026-11-21: refined — substitute words from a configured map rather than
  only remove them, at the user's request.
- 2026-11-21: created — user request to remove offending words from titles
  and clean up the destination.
