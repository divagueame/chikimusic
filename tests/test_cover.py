from megam.adapters.cover import CoverArtArchive, CoverChain, Thumbnail
from megam.domain.models import Album, Artist
from megam.domain.ports import CoverProvider

ALBUM = Album(Artist("A"), "B", mbid="m1")
JPEG = b"\xff\xd8\xff" + b"0" * 100
VIDEO = "https://www.youtube.com/watch?v=abc123"


def chain(answers):
    asked = []

    def fetch(url):
        asked.append(url)
        return next((v for k, v in answers.items() if k in url), None)

    return CoverChain([CoverArtArchive(fetch), Thumbnail(fetch)]), asked


def test_archive_first():
    covers, asked = chain({"coverartarchive": JPEG})
    assert isinstance(covers, CoverProvider)
    assert covers.cover(ALBUM, VIDEO) == JPEG and len(asked) == 1


def test_thumbnail_when_archive_has_nothing_or_junk():
    covers, asked = chain({"coverartarchive": b"<html>", "ytimg": JPEG})
    assert covers.cover(ALBUM, VIDEO) == JPEG
    assert "abc123/hqdefault.jpg" in asked[-1]


def test_nothing():
    covers, _ = chain({})
    assert covers.cover(ALBUM) is None
