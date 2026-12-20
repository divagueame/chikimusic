"""Read `Artist - Album - NN - Title` names of files the database does not know."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from .models import Tags

_NUMBER = re.compile(r"(?:(\d)-)?(\d{1,3})")
_SHORT_ID = re.compile(r" \[[0-9a-f]{4}\]$")
_COPY = re.compile(r"(.*[^\s-])-[1-9]")
_NUMBERED_WORD = re.compile(r"\b(part|pt|vol|volume|no|op|chapter|episode|side|take|cd|disc)\.?$", re.I)


def strip_copy_suffix(title: str) -> str:
    """Without the "-1" VLC sticks on a name instead of overwriting; "Part-1" stays."""
    found = _COPY.fullmatch(title)
    return found[1] if found and not _NUMBERED_WORD.search(found[1]) else title


@dataclass(frozen=True)
class ParsedName:
    tags: Tags | None = None  # None: unidentified, or ambiguous
    ambiguous: bool = False


def parse_filename(name: str) -> ParsedName:
    parts = [p.strip() for p in _SHORT_ID.sub("", PurePosixPath(name).stem).split(" - ")]
    # positions that can be the track number: artist and album before, a title after
    numbers = [i for i in range(2, len(parts) - 1) if _NUMBER.fullmatch(parts[i])]
    if not numbers:
        return ParsedName()
    if numbers != [2]:
        return ParsedName(ambiguous=True)
    disc, number = _NUMBER.fullmatch(parts[2]).groups()
    title = " - ".join(parts[3:])
    if not (parts[0] and parts[1] and title):
        return ParsedName()
    return ParsedName(Tags(parts[0], parts[1], title, int(number), int(disc) if disc else None))
