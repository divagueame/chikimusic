import base64

import mutagen
import pytest
from mutagen.flac import FLAC, Picture

from megam.adapters.tags import TagError, audio_info, audio_length, has_cover, read_cover, read_tags, write_tags
from megam.domain.models import Tags

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200
TAGS = Tags("Beyoncé", "4", "Love On Top", 3, 2)


@pytest.mark.parametrize("name", ["a.m4a", "a.mp3", "a.opus"])
def test_round_trip_with_cover(make_audio, name):
    path = make_audio(name)
    write_tags(path, TAGS, JPEG)
    assert read_tags(path) == TAGS and has_cover(path)
    assert audio_info(path)[0] in ("aac", "mp3", "opus")


def test_empty_values_are_left_alone(make_audio):
    path = make_audio("a.m4a")
    write_tags(path, TAGS)
    write_tags(path, Tags(title="New"))
    assert read_tags(path) == Tags("Beyoncé", "4", "New", 3, 2)
    assert not has_cover(path)


def test_not_audio(tmp_path):
    path = tmp_path / "x.mp3"
    path.write_bytes(b"nope")
    with pytest.raises(TagError):
        read_tags(path)
    assert mutagen  # the library under test


def test_a_flac_keeps_its_cover_where_players_look_for_it(make_audio):
    path = make_audio("a.flac")
    picture = Picture()
    picture.data, picture.mime, picture.type = b"\xff\xd8\xffown", "image/jpeg", 3
    audio = FLAC(path)
    audio.add_picture(picture)
    audio.save()
    assert has_cover(path) and read_cover(path) == b"\xff\xd8\xffown"
    write_tags(path, Tags("A", "B", "T", 1, 1), b"\xff\xd8\xffnew")
    assert [p.data for p in FLAC(path).pictures] == [b"\xff\xd8\xffnew"] and read_cover(path) == b"\xff\xd8\xffnew"


@pytest.mark.parametrize("text", ["???", "ñ", base64.b64encode(b"\0\0\0\3\0\0\0\xffx").decode()])
def test_a_damaged_cover_is_a_tag_error(make_audio, text):
    path = make_audio("a.opus")
    audio = mutagen.File(path)
    audio["metadata_block_picture"] = [text]
    audio.save()
    with pytest.raises(TagError):
        read_cover(path)


def test_a_file_the_reader_stumbles_on_is_a_tag_error(make_audio, monkeypatch):
    def stumbles(*args, **options):
        raise IndexError("list index out of range")

    path = make_audio("a.m4a")
    monkeypatch.setattr("megam.adapters.tags.mutagen.File", stumbles)
    assert audio_length(path) is None
