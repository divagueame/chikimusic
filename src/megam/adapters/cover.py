"""Cover art. There is always one: the album's if it can be found, else a stand-in."""

import hashlib
import json
import logging
import struct
import urllib.request
import zlib
from http.client import HTTPException
from urllib.parse import parse_qs, urlencode, urlparse

from megam.domain.match import match_key
from megam.domain.models import Album, Artist

DEEZER = "https://api.deezer.com/search/"
NONE = "/cover//"  # in the address of the grey picture Deezer has for an album without a cover
log = logging.getLogger(__name__)


def http_bytes(url: str) -> bytes | None:
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "megam/0.1"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read(10 * 1024 * 1024)
            return None if response.length else data  # some of it never came, or it is far too large
    except (OSError, HTTPException):
        return None


def _image(data: bytes | None) -> bytes | None:
    return data if data and data.startswith((b"\xff\xd8\xff", b"\x89PNG")) else None


class Chosen:
    """The cover that was on screen when the album was chosen, larger."""

    kind = "album"

    def __init__(self, fetch=http_bytes):
        self._fetch = fetch

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        if not album.picture or NONE in album.picture:
            return None
        return _image(self._fetch(album.picture.replace("/250x250-", "/500x500-")))


class CoverArtArchive:
    kind = "album"

    def __init__(self, fetch=http_bytes):
        self._fetch = fetch

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        if not album.mbid:
            return None
        return _image(
            self._fetch(f"https://coverartarchive.org/release-group/{album.mbid}/front-500")
        )


class Deezer:
    """The album's cover, or with `artist_picture` a photo of the artist. Names must match."""

    def __init__(self, fetch=http_bytes, artist_picture: bool = False):
        self._fetch, self._artist_picture = fetch, artist_picture
        self.kind = "artist picture" if artist_picture else "album"

    def _search(self, what: str, query: str) -> list[dict]:
        body = self._fetch(f"{DEEZER}{what}?{urlencode({'q': query, 'limit': 10})}")
        try:
            return json.loads(body or b"{}").get("data", [])
        except (ValueError, AttributeError):
            return []

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        artist = match_key(album.artist.name)
        if self._artist_picture:
            urls = [
                found.get("picture_big")
                for found in self._search("artist", album.artist.name)
                if match_key(found.get("name", "")) == artist
            ]
        else:
            urls = [
                found.get("cover_big")
                # artist:"" album:"" would be stricter, but it finds few of the albums they have
                for found in self._search("album", f"{album.artist.name} {album.title}")
                if match_key(found.get("title", "")) == match_key(album.title)
                and match_key(found.get("artist", {}).get("name", "")) == artist
                and NONE not in (found.get("cover_big") or "")
            ]
        return _image(self._fetch(urls[0])) if urls and urls[0] else None


def album_cover(artist: str, album: str, fetch=http_bytes) -> bytes | None:
    """Deezer's. OSError when it does not answer, which is not to have none."""
    def answer(url: str) -> bytes:
        data = fetch(url)
        if data is None or data.startswith(b'{"error"'):  # too many questions, say
            raise OSError("no answer from Deezer")
        return data

    return Deezer(answer).cover(Album(Artist(artist), album))


class Thumbnail:
    kind = "video thumbnail"

    def __init__(self, fetch=http_bytes):
        self._fetch = fetch

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        video = parse_qs(urlparse(source_url or "").query).get("v")
        if not video:
            return None
        return _image(self._fetch(f"https://i.ytimg.com/vi/{video[0]}/hqdefault.jpg"))


class Placeholder:
    """A plain square, its colour taken from the album's name."""

    kind = "plain image"

    def cover(self, album: Album, source_url: str | None = None) -> bytes:
        seed = f"{match_key(album.artist.name)}/{match_key(album.title)}".encode()
        colour = bytes(40 + byte % 160 for byte in hashlib.sha1(seed).digest()[:3])
        size = 500

        def chunk(name: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

        header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
        rows = (b"\x00" + colour * size) * size
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b"")
        )


class CoverChain:
    """The first provider with something wins; `used` says what kind it gave."""

    def __init__(self, providers):
        self._providers = providers
        self.used: str | None = None

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        self.used = None
        for provider in self._providers:
            try:
                data = provider.cover(album, source_url)
            except Exception as error:  # an odd answer; a song is not lost for its cover
                log.warning("no cover from %s: %s", provider.kind, error)
                continue
            if data:
                self.used = provider.kind
                return data
        return None


def chain(fetch=http_bytes) -> CoverChain:
    return CoverChain(
        [
            Chosen(fetch),
            CoverArtArchive(fetch),
            Deezer(fetch),
            Deezer(fetch, artist_picture=True),
            Thumbnail(fetch),
            Placeholder(),
        ]
    )
