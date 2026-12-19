"""Albums from a list file, and playlists by name."""

from megam.db.store import Store
from megam.domain.filenames import unique_name
from megam.domain.match import match_key
from megam.domain.matching import Matching, Pair
from megam.domain.models import Album, Artist, Candidate, Track

from . import get


def parse_album_list(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(artist, album) per line, `Artist - Album` or tab separated; also the unclear lines."""
    entries, unclear, seen = [], [], set()
    for line in text.removeprefix("\ufeff").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t") if "\t" in line else line.split(" - ")
        if len(parts) != 2 or not all(p.strip() for p in parts):
            unclear.append(line)
            continue
        artist, album = (p.strip() for p in parts)
        if (key := (match_key(artist), match_key(album))) not in seen:
            seen.add(key)
            entries.append((artist, album))
    return entries, unclear


def playlist_album(store: Store, name: str, candidate: Candidate) -> tuple[Album, list[Track], Matching]:
    """File a playlist as an album called after it, under the searched name."""
    artists = [a for a in store.find_artists(name) if not a.mbid]
    artist = artists[0] if artists else Artist(name)
    tracks = [
        Track(t.title, number, duration=t.duration)
        for number, t in enumerate(candidate.tracks, 1)
    ]
    title, existing = candidate.title, None
    if artist.id:
        for album in store.find_albums(artist.id, title):
            old = {t.number: t.title for t in store.tracks(album.id)}
            if all(old.get(t.number, t.title) == t.title for t in tracks):
                existing = album
                break
        else:
            titles = {a.title for a in store.find_albums(artist.id)}
            title = unique_name(title, titles, candidate.url)
    album, saved = get.save(store, existing or Album(artist, title, type="Playlist"), tracks)
    saved = saved[: len(tracks)]
    pairs = [Pair(track, found, 1.0) for track, found in zip(saved, candidate.tracks)]
    return album, saved, Matching(pairs, [], [])
