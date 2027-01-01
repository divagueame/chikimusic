"""Deezer's public catalogue: no key needed, no MusicBrainz ids."""

import logging
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.client import HTTPException
from urllib.parse import urlencode

from megam.domain.match import BRACKETS, match_key, without_brackets
from megam.domain.models import Album, Artist, Track

from .musicbrainz import MetadataError, http_json

API = "https://api.deezer.com/"
KNOWN = 1000  # fans: below it, what the list leaves out is mostly cheap collections
FAMOUS_SONG = 700_000  # of a million, which is how Deezer ranks them
QUOTA = 4  # Deezer's error code for too many requests
_HEADERS = {"User-Agent": "megam/0.1", "Accept": "application/json"}
_COLLECTION = re.compile(r"\b(best of|greatest|hits|collection|essential|anthology|album series|selection)\b")
log = logging.getLogger(__name__)


def _id(ref: str) -> str:
    return ref.removeprefix("dz:")


def _artist(a: dict) -> Artist:
    return Artist(
        a["name"],
        disambiguation=f"Deezer, {a.get('nb_fan') or 0} fans",
        ref=f"dz:{a['id']}",
        picture=a.get("picture_medium") or "",
        fans=a.get("nb_fan") or 0,
    )


def _album(artist: Artist, a: dict) -> Album:
    return Album(
        artist,
        a["title"],
        int((a.get("release_date") or "0")[:4]) or None,
        "EP" if a["record_type"] == "ep" else "Album",
        ref=f"dz:{a['id']}",
        picture=a.get("cover_medium") or "",
        fans=a.get("fans") or 0,
        released=a.get("release_date") or "",
    )


def _by_year(album: Album) -> tuple:
    return album.year is None, album.year or 0, album.title


def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=_HEADERS), timeout=20) as response:
            return response.read()
    except HTTPException as error:  # cut short
        raise MetadataError(f"Deezer: {error}") from error


def artist_photo(name: str, catalog=None, download=_download) -> bytes:
    """The photo of the artist called exactly that; empty when Deezer has none."""
    wanted = match_key(name)
    for artist in (catalog or DeezerCatalog()).search_artists(name):
        # an address with no id in it is the grey silhouette of an artist with no photo
        if match_key(artist.name) == wanted and artist.picture and "/artist//" not in artist.picture:
            return download(artist.picture)
    return b""


class _OverLimit(MetadataError):
    pass


class DeezerCatalog:
    def __init__(self, fetch=http_json, sleep=time.sleep):
        self._fetch, self._sleep = fetch, sleep

    def _get(self, url: str) -> dict:
        for attempt in (1, 2, 3):
            try:
                status, body = self._fetch(url, _HEADERS)
            except MetadataError:  # a connection lost now and then is no news
                self._sleep(1)
                status, body = self._fetch(url, _HEADERS)
            error = body.get("error")
            if status == 200 and not error:
                return body
            if status != 429 and not (error and error.get("code") == QUOTA):
                detail = error.get("message") if error else f"HTTP {status}"
                raise MetadataError(f"Deezer: {detail}")
            if attempt < 3:
                self._sleep(5)
        raise MetadataError("Deezer is over its request limit, try again later")

    def _once(self, url: str) -> dict:
        """For what is only nice to have: the window waits, so no asking again."""
        status, body = self._fetch(url, _HEADERS)
        if status == 429 or (body.get("error") or {}).get("code") == QUOTA:
            raise _OverLimit("Deezer is over its request limit")
        if status != 200:
            raise MetadataError(f"Deezer: HTTP {status}")
        return body

    def _list(self, path: str, **params) -> list[dict]:
        url, items = f"{API}{path}?{urlencode(params | {'limit': 100})}", []
        while url:
            body = self._get(url)
            items += body.get("data", [])
            url = body.get("next")
        return items

    def search_artists(self, query: str) -> list[Artist]:
        body = self._get(f"{API}search/artist?{urlencode({'q': query, 'limit': 10})}")
        # empty namesakes would only make a choice ambiguous
        return [_artist(a) for a in body.get("data", []) if a.get("nb_album", 1) and a["name"]]

    def artists_of_album(self, text: str) -> list[Artist]:
        """Those with an album, or a famous song, whose artist and title have every word of `text`.
        The note is the album, or the one the song is on."""
        words = set(match_key(text).split()) - {"by"} or {"by"}

        def known(song: dict) -> bool:
            """Famous, or typed with its artist's name."""
            least = 100_000 if set(match_key(song["artist"]["name"]).split()) - {"by"} < words else FAMOUS_SONG
            return (song.get("rank") or 0) >= least

        def search(what: str, get) -> list[dict]:
            rows = get(f"{API}search/{what}?{urlencode({'q': text, 'limit': 25})}").get("data", [])
            return [
                r for r in rows
                if match_key(r["artist"]["name"]) != "various artists"
                and words <= set(match_key(f"{r['artist']['name']} {r['title']}").split())
            ]

        albums = search("album", self._get)
        rows = [(a["artist"], a["title"]) for a in albums]
        try:
            if song := next(filter(known, search("track", self._once)), None):
                row = song["artist"], song["album"]["title"]
                # an album of theirs called so is what was typed; not a single or an EP of the song
                row = next(((a["artist"], a["title"]) for a in albums
                            if a["artist"]["id"] == row[0]["id"] and a.get("record_type") == "album"), row)
                # Smells Like Teen Spirit is a single of many, and Nevermind an album
                rows.insert(int(bool(albums) and albums[0].get("record_type") != "single"), row)
        except Exception as error:  # the albums will do
            log.warning("cannot search for songs: %s", error)
        found = {}
        for artist, title in rows:
            found.setdefault(artist["id"], replace(_artist(artist), disambiguation=title))
        return list(found.values())[:4]

    def related(self, artist: Artist) -> list[Artist]:
        body = self._get(f"{API}artist/{_id(artist.ref)}/related?limit=20")
        return [_artist(a) for a in body.get("data", [])]

    def popular(self) -> list[Artist]:
        return [_artist(a) for a in self._get(f"{API}chart/0/artists?limit=30").get("data", [])]

    def albums(self, artist: Artist) -> list[Album]:
        found = self._list(f"artist/{_id(artist.ref)}/albums")
        kinds = {"album", "ep"} & {a.get("record_type") for a in found} or {"single"}
        albums = [
            _album(artist, a)
            for a in found
            if a.get("record_type") in kinds and a.get("title")
        ]
        # the same one is sometimes listed twice: the better known stays
        once = {(match_key(a.title), a.year, a.type): a for a in sorted(albums, key=lambda a: a.fans)}
        return sorted(once.values(), key=_by_year)

    def with_unlisted(self, artist: Artist, listed: list[Album]) -> list[Album]:
        """`listed`, which is what `albums` gave, and the known ones Deezer leaves out of it: of Nina Simone
        or Aretha Franklin, the main ones. Its search has them, under the same artist."""
        have, lacking, refused, more = {match_key(without_brackets(a.title)) for a in listed}, {}, [], []

        def details(a: dict) -> None:
            if refused:  # the window waits: what came already will do
                return
            try:  # the search gives neither the year nor the fans
                body = self._once(f"{API}album/{a['id']}")
                if not body.get("error"):
                    more.append(_album(artist, body))
                del lacking[match_key(without_brackets(a["title"]))]
            except MetadataError as error:
                refused.append(error)
            except Exception as error:  # an odd one
                log.warning("album %s: %s", a["id"], error)

        try:
            search = f"{API}search/album?{urlencode({'q': artist.name, 'limit': 100})}"
            try:
                body = self._once(search)
            except _OverLimit:
                self._sleep(5)
                body = self._once(search)
            # the plain title first: an edition nobody knows is no reason to leave the album out
            for a in sorted(body.get("data", []), key=lambda a: bool(BRACKETS.search(a.get("title") or ""))):
                key = match_key(without_brackets(a.get("title") or ""))
                if (key and key not in have and not _COLLECTION.search(key) and a["record_type"] in ("album", "ep")
                        and str(a["artist"]["id"]) == _id(artist.ref)):
                    lacking.setdefault(key, a)
        except Exception as error:  # the list will do
            log.warning("cannot search for albums of %s: %s", artist.name, error)
        ask = list(lacking)[:40]  # it answers 50 in five seconds
        for last in (False, True):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(details, [lacking[key] for key in ask if key in lacking]))
            if last or not refused or not isinstance(refused[0], _OverLimit):
                break
            refused.clear()
            self._sleep(5)
        if refused:
            log.warning("some albums of %s are not shown: %s", artist.name, refused[0])
        return sorted([*listed, *(a for a in more if a.fans >= KNOWN)], key=_by_year)

    def tracks(self, album: Album) -> list[Track]:
        listed = [
            Track(t["title"], t.get("track_position") or n, t.get("disk_number") or 1, t.get("duration") or None)
            for n, t in enumerate(self._list(f"album/{_id(album.ref)}/tracks"), 1)
        ]
        # some albums list each song twice; it would then be missing once
        once: dict[tuple, Track] = {}
        for track in listed:
            once.setdefault((track.disc, track.number, match_key(track.title)), track)
        listed = list(once.values())
        found: dict[tuple[int, int], Track] = {}
        for track in listed:
            if (track.disc, track.number) in found:
                last = max(t.number for t in listed if t.disc == track.disc)
                track = replace(track, number=max(last, *(n for d, n in found if d == track.disc)) + 1)
            found[track.disc, track.number] = track
        return list(found.values())
