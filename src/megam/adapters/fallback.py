"""Ask one catalogue; when it fails, ask another for the rest of the run."""

import logging
from dataclasses import replace

from megam.domain.match import match_key
from megam.domain.models import Album, Artist, ArtistNotResolved, Track
from megam.domain.ports import MetadataProvider

from .musicbrainz import MetadataError

log = logging.getLogger(__name__)


class Fallback:
    def __init__(self, first: MetadataProvider, second: MetadataProvider):
        self._first, self._second = first, second
        self._failure: MetadataError | None = None

    def use_second(self) -> None:
        """For when the user names something by the second catalogue's id."""
        self._failure = self._failure or MetadataError("Deezer was asked for")

    def _ask(self, first, second):
        if not self._failure:
            try:
                return first()
            except MetadataError as error:
                log.warning("%s; using Deezer instead", error)
                self._failure = error
        return second()

    def _only(self, found: list, what: str):
        if len(found) != 1:
            raise MetadataError(f"{self._failure}; and Deezer has {len(found)} {what}")
        return found[0]

    def _named(self, artist: Artist) -> list[Artist]:
        """The second catalogue's artists of this name."""
        key = match_key(artist.name)
        found = [a for a in self._second.search_artists(artist.name) if match_key(a.name) == key]
        if not found:
            self._only(found, f"artists called {artist.name}")
        return found

    def _same_artist(self, artist: Artist) -> Artist:
        found = self._named(artist)
        if len(found) > 1:  # never guess: the user says which
            raise ArtistNotResolved(artist.name, found)
        return found[0]

    def _same_album(self, album: Album) -> Album:
        key = match_key(album.title)
        found = [  # the album tells same-named artists apart
            a
            for artist in self._named(album.artist)
            for a in self._second.albums(artist)
            if match_key(a.title) == key
        ]
        if len(found) > 1:
            found = [a for a in found if a.year == album.year] or found
        return self._only(found, f"albums called {album.title}")

    def search_artists(self, query: str) -> list[Artist]:
        return self._ask(
            lambda: self._first.search_artists(query),
            lambda: self._second.search_artists(query),
        )

    def albums(self, artist: Artist) -> list[Album]:
        if artist.ref:
            return self._second.albums(artist)
        return self._ask(
            lambda: self._first.albums(artist),
            lambda: [
                replace(a, artist=artist)
                for a in self._second.albums(self._same_artist(artist))
            ],
        )

    def tracks(self, album: Album) -> list[Track]:
        if album.ref:
            return self._second.tracks(album)
        return self._ask(
            lambda: self._first.tracks(album),
            lambda: self._second.tracks(self._same_album(album)),
        )
