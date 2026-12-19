import mutagen
import pytest

from megam.adapters.tags import TagError, audio_info, has_cover, read_tags, write_tags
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
