import random

from megam.domain.models import Artist
from megam.usecases.discover import suggest

from .fakes import FakeMetadata


def test_suggests_new_artists_and_says_why():
    a, b = Artist("A", ref="dz:1"), Artist("B", ref="dz:2")
    shared, one, mine = Artist("Shared", ref="dz:3"), Artist("One", ref="dz:4"), Artist("b", ref="dz:2")
    catalog = FakeMetadata([a, b], related={"A": [one, shared, mine], "B": [shared]})
    found = suggest(catalog, ["A", "B"], random.Random(1))
    assert [(x.name, why) for x, why in found] == [("Shared", "Like A and B"), ("One", "Like A")]


def test_an_empty_library_gets_what_is_popular():
    catalog = FakeMetadata(popular=[Artist("Big", ref="dz:9")])
    assert [(x.name, why) for x, why in suggest(catalog, [])] == [("Big", "Popular now")]
