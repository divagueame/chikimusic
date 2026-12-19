"""Cover art: the Cover Art Archive first, then the video's thumbnail."""

import urllib.request
from urllib.parse import parse_qs, urlparse

from megam.domain.models import Album


def http_bytes(url: str) -> bytes | None:
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "megam/0.1"})
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read(10 * 1024 * 1024)
    except OSError:
        return None


def _image(data: bytes | None) -> bytes | None:
    return data if data and data.startswith((b"\xff\xd8\xff", b"\x89PNG")) else None


class CoverArtArchive:
    def __init__(self, fetch=http_bytes):
        self._fetch = fetch

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        if not album.mbid:
            return None
        return _image(
            self._fetch(f"https://coverartarchive.org/release-group/{album.mbid}/front-500")
        )


class Thumbnail:
    def __init__(self, fetch=http_bytes):
        self._fetch = fetch

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        video = parse_qs(urlparse(source_url or "").query).get("v")
        if not video:
            return None
        return _image(self._fetch(f"https://i.ytimg.com/vi/{video[0]}/hqdefault.jpg"))


class CoverChain:
    def __init__(self, providers):
        self._providers = providers

    def cover(self, album: Album, source_url: str | None = None) -> bytes | None:
        for provider in self._providers:
            if data := provider.cover(album, source_url):
                return data
        return None
