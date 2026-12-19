from megam.adapters.cover import CoverArtArchive
from megam.domain.models import Album, Artist
from megam.domain.ports import CoverProvider

ALBUM = Album(Artist("A"), "B", mbid="m1")
JPEG = b"\xff\xd8\xff" + b"0" * 100


def test_archive_cover():
    covers = CoverArtArchive(lambda url: JPEG)
    assert isinstance(covers, CoverProvider)
    assert covers.cover(ALBUM) == JPEG


def test_junk_or_no_id_gives_nothing():
    assert CoverArtArchive(lambda url: b"<html>").cover(ALBUM) is None
    assert CoverArtArchive(lambda url: JPEG).cover(Album(Artist("A"), "B")) is None
