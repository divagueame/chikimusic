"""Interfaces of the replaceable modules. Frozen contract: change through the lead."""

from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO, Protocol, runtime_checkable

from .models import Album, Artist, Candidate, Downloaded, RemoteFile, SourceTrack, Track


@runtime_checkable
class MetadataProvider(Protocol):
    def search_artists(self, query: str) -> list[Artist]: ...
    def albums(self, artist: Artist) -> list[Album]: ...
    def tracks(self, album: Album) -> list[Track]: ...


@runtime_checkable
class AudioSource(Protocol):
    def search_playlists(self, query: str, limit: int = 20) -> list[Candidate]: ...
    def with_tracks(self, candidate: Candidate) -> Candidate: ...
    def search_videos(self, query: str, limit: int = 8) -> list[Candidate]:
        """Single songs: each candidate has one track."""
        ...
    def download(
        self, track: SourceTrack, folder: Path, cancelled: Callable[[], bool]
    ) -> Downloaded:
        """Put one finished file in `folder`; never leave a partial one that looks finished."""
        ...


@runtime_checkable
class CoverProvider(Protocol):
    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        """JPEG or PNG bytes, or None if this provider has nothing."""
        ...


@runtime_checkable
class Device(Protocol):
    def is_online(self) -> bool: ...
    def list_files(self) -> list[RemoteFile]: ...
    def open(self, file: RemoteFile) -> BinaryIO: ...
    def size(self, file: RemoteFile) -> int | None:
        """Exact size in bytes, or None if the device cannot tell."""
        ...
    def upload(self, local: Path, name: str) -> None: ...
    def delete(self, file: RemoteFile) -> None: ...
