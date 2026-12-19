import pytest

from megam.domain.models import Tags
from megam.domain.parsing import parse_filename


@pytest.mark.parametrize(
    "name, tags",
    [
        ("A - B - 01 - C.m4a", Tags("A", "B", "C", 1)),
        ("A - B - 2-03 - C - part 2.mp3", Tags("A", "B", "C - part 2", 3, 2)),
        ("Adele - 21 - 01 - Rumour.m4a", Tags("Adele", "21", "Rumour", 1)),
        ("A - B - 01 - C [a1b2].m4a", Tags("A", "B", "C", 1)),
    ],
)
def test_parsed(name, tags):
    result = parse_filename(name)
    assert result.tags == tags and not result.ambiguous


@pytest.mark.parametrize("name", ["1 - 01 Song.mp3", "A - B - C.mp3", "song.mp3"])
def test_unidentified(name):
    result = parse_filename(name)
    assert result.tags is None and not result.ambiguous


@pytest.mark.parametrize("name", ["A - B - C - 01 - D.mp3", "A - B - 01 - 02 - D.mp3"])
def test_ambiguous(name):
    result = parse_filename(name)
    assert result.tags is None and result.ambiguous
