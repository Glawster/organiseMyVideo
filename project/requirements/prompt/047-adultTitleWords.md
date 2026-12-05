# Adult title word substitution implementation

Implement [REQ-047](../features/047-adultTitleWords.md): replace or remove the
words in `adultTitleWords.json` in titles during `media organise --adult`, and add
`media organise --adult --tidy` to rename what is already in the destination.
The requirement is authoritative for scope, exclusions and acceptance criteria.

Keep name cleaning testable without the filesystem. Route renames through
`organiseMyVideo/filesystemOperations.py`, following
[ADR-003](../../adr/003-filesystemSafetyBoundary.md). Do not rename performers
or studios, and do not reorganise the destination.

Update CLI help, `documentation/commandLineInterface.md` and `README.md`, and
add regression tests using temporary trees. Verify with `python -m pytest`.
Hand off with a dry-run plan from the real destination. Any confirmed run on
real media needs the user's approval.
