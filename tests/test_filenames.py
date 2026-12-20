import pytest

from megam.domain.filenames import mac_path, phone_name, sanitize, unique_name
from megam.domain.models import Album, Artist, Track

ALBUM = Album(Artist("AC/DC"), "Who?", year=1990)


@pytest.mark.parametrize(
    "raw, clean",
    [
        ('a/b\\c:d*e?f"g<h>i|j', "a-b-c-d-e-f-g-h-i-j"),
        ("  ..hidden.. ", "hidden"),
        ("..", "_"),
        ("a\x00b\nc", "abc"),
        ("canc\u0327o", "canço"),
    ],
)
def test_sanitize(raw, clean):
    assert sanitize(raw) == clean


def test_long_names_are_cut_on_a_character_and_keep_the_extension():
    name = phone_name(ALBUM, Track("é" * 300, 1), "m4a")
    assert name.endswith("é.m4a") and len(name.encode()) <= 200
    assert len(unique_name(name[:-4], {name}, "seed", ".m4a").encode()) <= 200


def test_paths():
    track = Track("T.N.T.", 3, disc=2)
    assert str(mac_path(ALBUM, track, "m4a")) == "AC-DC/Who- (1990)/03 - T.N.T.m4a"
    assert str(mac_path(ALBUM, track, "m4a", multi_disc=True)).endswith("/2-03 - T.N.T.m4a")
    assert phone_name(ALBUM, track, "m4a") == "AC-DC - Who- - 03 - T.N.T.m4a"


def test_unique_name_never_returns_a_taken_one():
    assert unique_name("Song", set(), "1", ".m4a") == "Song.m4a"
    second = unique_name("song", {"Song.m4a"}, "1", ".m4a")
    assert second.startswith("song [") and second.endswith("].m4a")
    third = unique_name("song", {"Song.m4a", second.upper()}, "1", ".m4a")
    assert third not in {"song.m4a", second}


def test_the_short_id_is_the_same_every_time():
    assert unique_name("a", {"a"}, "seed") == unique_name("a", {"a"}, "seed")


def test_windows_device_names_are_not_used():
    assert sanitize("Con") == "_Con" and sanitize("nul.mp3") == "_nul.mp3"
    assert sanitize("Contact") == "Contact"
