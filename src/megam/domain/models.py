"""Plain values shared by all modules. Frozen contract: change through the lead."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Artist:
    name: str
    mbid: str | None = None
    id: int | None = None  # database id
    disambiguation: str = ""
    ref: str = ""  # id in a catalogue other than MusicBrainz; not stored
    picture: str = field(default="", compare=False)  # web address; not stored
    fans: int = field(default=0, compare=False)  # how well known; not stored


@dataclass(frozen=True)
class Album:
    artist: Artist
    title: str
    year: int | None = None
    type: str = "Album"
    mbid: str | None = None  # MusicBrainz release-group id
    id: int | None = None
    ref: str = ""  # as Artist.ref
    picture: str = field(default="", compare=False)  # its cover, as Artist.picture
    fans: int = field(default=0, compare=False)  # Deezer's count, to tell the best known; not stored
    released: str = field(default="", compare=False)  # the day, 2026-12-31, where known; not stored


@dataclass(frozen=True)
class Track:
    title: str
    number: int
    disc: int = 1
    duration: float | None = None  # seconds
    id: int | None = None


@dataclass(frozen=True)
class Tags:
    """What is written into, or read from, an audio file."""

    artist: str = ""
    album: str = ""
    title: str = ""
    number: int | None = None
    disc: int | None = None


@dataclass(frozen=True)
class SourceTrack:
    url: str
    title: str
    duration: float | None = None


@dataclass(frozen=True)
class Candidate:
    """A playlist that may contain an album. `tracks` is empty until fetched."""

    url: str
    title: str
    channel: str = ""
    tracks: tuple[SourceTrack, ...] = ()


@dataclass(frozen=True)
class Downloaded:
    path: Path
    source_url: str
    codec: str
    bitrate: int | None = None  # kbps


@dataclass(frozen=True)
class RemoteFile:
    name: str
    path: str  # the device's own identifier, used for every operation


class ArtistNotResolved(Exception):
    """No single obvious artist: the user has to choose from `candidates`."""

    def __init__(self, name: str, candidates: list[Artist]):
        super().__init__(name)
        self.name, self.candidates = name, candidates


class SourceBlocked(Exception):
    """The source is refusing us for a while: asking again only makes it longer."""
