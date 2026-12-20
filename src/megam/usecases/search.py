"""Find artists and albums, marking what is already owned."""

import logging
from dataclasses import dataclass

from megam.db.store import Store
from megam.domain.match import match_key
from megam.domain.models import Album, Artist
from megam.domain.ports import MetadataProvider

log = logging.getLogger(__name__)


class ArtistNotResolved(Exception):
    """No single obvious artist: the user has to choose from `candidates`."""

    def __init__(self, name: str, candidates: list[Artist]):
        super().__init__(name)
        self.name, self.candidates = name, candidates


@dataclass(frozen=True)
class OwnedAlbum:
    album: Album
    owned: list[str]  # locations
    maybe: list[str]  # locations of an equally named album without ids


def resolve_artist(metadata: MetadataProvider, name: str, mbid: str | None = None) -> Artist:
    if mbid and mbid.startswith("dz:") and hasattr(metadata, "use_second"):
        metadata.use_second()  # the first catalogue cannot know this id
    found = metadata.search_artists(name)
    named = [a for a in found if match_key(a.name) == match_key(name)]
    matches = [a for a in found if mbid in (a.mbid, a.ref)] if mbid else named
    # an id the answering catalogue cannot know: its only artist of that name will do
    if mbid and not matches and len(named) == 1 and bool(named[0].ref) != mbid.startswith("dz:"):
        matches = named
    if len(matches) != 1:
        raise ArtistNotResolved(name, matches or found)
    return matches[0]


def albums_with_ownership(
    metadata: MetadataProvider, store: Store, artist: Artist
) -> list[OwnedAlbum]:
    result = []
    for album in metadata.albums(artist):
        sure, maybe = store.album_locations(album)
        result.append(OwnedAlbum(album, sorted(sure), sorted(maybe)))
    return result


def album_size(metadata: MetadataProvider, album: Album) -> tuple[int | None, float | None]:
    """(tracks, seconds) of the tracklist a download would use; None where unknown."""
    try:
        tracks = metadata.tracks(album)
    except Exception as error:  # one album must not stop the list
        log.debug("no tracklist for %s: %s", album.title, error)
        return None, None
    lengths = [t.duration for t in tracks]
    return len(tracks) or None, sum(lengths) if lengths and all(lengths) else None
