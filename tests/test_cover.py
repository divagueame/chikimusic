import json
import struct

from megam.adapters.cover import CoverArtArchive, CoverChain, Deezer, Placeholder, Thumbnail, chain
from megam.domain.models import Album, Artist
from megam.domain.ports import CoverProvider

ALBUM = Album(Artist("Beyoncé"), "4", mbid="m1")
JPEG = b"\xff\xd8\xff" + b"0" * 100
VIDEO = "https://www.youtube.com/watch?v=abc123"


def web(**answers):
    """Serve the first answer whose key is part of the URL; record what was asked."""
    asked = []

    def fetch(url):
        asked.append(url)
        return next((v for k, v in answers.items() if k in url), None)

    return fetch, asked


def deezer_album(artist, title):
    body = {"data": [{"title": title, "artist": {"name": artist}, "cover_big": "https://img/album"}]}
    return json.dumps(body).encode()


ARTIST = json.dumps({"data": [{"name": "Beyonce", "picture_big": "https://img/artist"}]}).encode()


def covers(**answers):
    fetch, asked = web(**answers)
    return chain(fetch), asked


def test_archive_first():
    provider, asked = covers(coverartarchive=JPEG)
    assert isinstance(provider, CoverProvider)
    assert provider.cover(ALBUM, VIDEO) == JPEG and provider.used == "album"
    assert len(asked) == 1


def test_deezer_album_must_match():
    provider, _ = covers(**{"search/album": deezer_album("Beyonce", "4"), "img/album": JPEG})
    assert provider.cover(ALBUM) == JPEG and provider.used == "album"
    provider, asked = covers(**{"search/album": deezer_album("Other", "4"), "img/album": JPEG})
    provider.cover(ALBUM)
    assert "https://img/album" not in asked


def test_then_artist_picture_then_thumbnail():
    provider, _ = covers(**{"search/artist": ARTIST, "img/artist": JPEG, "ytimg": JPEG})
    assert provider.cover(ALBUM, VIDEO) == JPEG and provider.used == "artist picture"
    provider, asked = covers(ytimg=JPEG)
    assert provider.cover(ALBUM, VIDEO) == JPEG and provider.used == "video thumbnail"
    assert "abc123/hqdefault.jpg" in asked[-1]


def test_there_is_always_a_cover():
    provider, _ = covers(coverartarchive=b"<html>", deezer=b"not json")
    data = provider.cover(ALBUM)
    assert data.startswith(b"\x89PNG") and provider.used == "plain image"
    assert struct.unpack(">II", data[16:24]) == (500, 500)
    assert Placeholder().cover(ALBUM) == data  # the same album keeps its colour
    assert CoverChain([CoverArtArchive(lambda url: None), Thumbnail(), Deezer(lambda url: None)]).cover(ALBUM) is None
