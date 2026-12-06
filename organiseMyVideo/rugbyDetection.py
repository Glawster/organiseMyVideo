"""Recognise downloaded rugby matches so movie and TV filing leaves them alone.

Rugby matches are filed into their own store by hand until
``media organise --rugby`` (REQ-041) exists. Movie and TV filing would otherwise
treat a name such as ``RU.2026.Nations.Championship...`` as a movie called
``Ru (2026)``.

Matches reach the staging folder as rugby-union releases named ``RU.<year>.``.
Matches saved from YouTube go to a separate download folder that this filing
never reads, so their free-form names are not recognised here.
"""

import re
from pathlib import Path
from typing import Optional

_RUGBY_RELEASE = re.compile(r"^RU[ ._-]+(19|20)\d\d[ ._-]", re.IGNORECASE)


def rugbyMatchReason(videoFile: Path, sourceDir: Path) -> Optional[str]:
    """Return why *videoFile* looks like a rugby match, or None.

    The file name and every folder between *sourceDir* and the file are checked,
    so the videos of an ``RU.<year>.`` season pack are recognised too.
    """
    try:
        relativeParts = videoFile.relative_to(sourceDir).parts
    except ValueError:
        relativeParts = (videoFile.name,)
    for name in reversed(relativeParts):
        if _RUGBY_RELEASE.search(name):
            return f"RU release name: {name}"
    return None
