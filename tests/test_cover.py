import json
import struct
from dataclasses import replace

import pytest

from megam.adapters.cover import album_cover, CoverArtArchive, CoverChain, Deezer, Placeholder, Thumbnail, chain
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


def test_a_picture_or_photo_cut_short_by_the_network_is_not_taken():
    import socket
    import threading

    import pytest

    from megam.adapters import cover, deezer
    from megam.adapters.musicbrainz import MetadataError

    with socket.create_server(("127.0.0.1", 0)) as server:
        def answer():
            for _ in range(2):
                client, _ = server.accept()
                with client:
                    client.recv(4096)
                    client.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n\xff\xd8\xffhalf")

        threading.Thread(target=answer, daemon=True).start()
        url = f"http://127.0.0.1:{server.getsockname()[1]}/"
        assert cover.http_bytes(url) is None
        with pytest.raises(MetadataError):
            deezer._download(url)


def test_deezer_is_asked_as_a_person_would():
    """Its artist:"" album:"" search finds few of the albums it has."""
    fetch, asked = web()
    Deezer(fetch).cover(Album(Artist("Neil Young"), "Landing On Water"))
    assert "q=Neil+Young+Landing+On+Water&" in asked[0]


def test_the_cover_of_the_album_chosen_is_taken_without_searching():
    chosen = replace(ALBUM, mbid=None, picture="https://cdn/cover/abc/250x250-000000-80-0-0.jpg")
    provider, asked = covers(**{"abc/500x500": JPEG})
    assert provider.cover(chosen) == JPEG and provider.used == "album" and len(asked) == 1
    provider, _ = covers(**{"search/album": deezer_album("Beyonce", "4"), "img/album": JPEG})
    assert provider.cover(chosen) == JPEG  # that one does not load: looked for


def test_the_grey_picture_deezer_has_for_no_cover_is_not_a_cover():
    grey = "https://cdn/images/cover//250x250-000000-80-0-0.jpg"
    body = json.dumps({"data": [{"title": "4", "artist": {"name": "Beyonce"}, "cover_big": grey}]}).encode()
    provider, _ = covers(**{"cover//": JPEG, "search/album": body})
    provider.cover(replace(ALBUM, mbid=None, picture=grey))
    assert provider.used == "plain image"


def test_the_cover_chosen_on_screen_wins_over_the_archive():
    provider, asked = covers(**{"coverartarchive": JPEG, "abc/500x500": JPEG + b"chosen"})
    chosen = replace(ALBUM, picture="https://cdn/cover/abc/250x250-000000-80-0-0.jpg")
    assert provider.cover(chosen).endswith(b"chosen")
    assert covers(coverartarchive=JPEG)[0].cover(chosen) == JPEG  # it does not load


def test_the_cover_of_an_album_is_asked_by_its_names():
    asked = []

    def fetch(url):
        asked.append(url)
        found = {"title": "Two", "artist": {"name": "Ana"}, "cover_big": "https://img/two"}
        return b"\x89PNG" if url == "https://img/two" else json.dumps({"data": [found]}).encode()

    assert album_cover("Ana", "Two", fetch) == b"\x89PNG" and "q=Ana+Two" in asked[0]
    assert album_cover("Bob", "Two", fetch) is None
    for silence in (None, b'{"error":{"type":"Exception","message":"Quota limit exceeded","code":4}}'):
        with pytest.raises(OSError):  # no answer is not "there is none"
            album_cover("Ana", "Two", lambda url: silence)


def test_an_odd_answer_from_one_place_leaves_the_cover_to_the_next():
    odd = b'{"data":[{"title":"Two","artist":null,"cover_big":"u"}]}'
    album = Album(Artist("Ana"), "Two")
    with pytest.raises(AttributeError):
        Deezer(lambda url: odd).cover(album)
    covers = CoverChain([Deezer(lambda url: odd), Placeholder()])
    assert covers.cover(album).startswith(b"\x89PNG") and covers.used == "plain image"
