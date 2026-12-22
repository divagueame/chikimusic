import random

from megam.domain.models import Artist
from megam.usecases.discover import from_country, suggest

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


class Places:
    """Stands in for MusicBrainz: what it knows of artists, and who is from where."""

    def __init__(self, home=""):
        self.home, self.asked = home, None

    def about(self, names):
        self.names = names
        return self.home, {"indie": 2}

    def from_country(self, country, genres):
        self.asked = country, genres
        return ["Small", "Big", "Not on Deezer"]


class Named:
    def search_artists(self, name):
        return [Artist("Somebody else", ref="dz:9", fans=999)] + [
            Artist(n, ref=f"dz:{f}", fans=f) for n, f in (("Small", 1), ("Big", 5)) if n == name]


def test_artists_of_the_same_kind_come_from_the_country_asked_for_best_known_first():
    places = Places(home="ES")
    country, found = from_country(Named(), places, ["Izal", "Dorian"], "FR")
    assert (country, [a.name for a in found]) == ("FR", ["Big", "Small"])
    assert places.asked == ("FR", {"indie": 2}) and places.names == ["Izal", "Dorian"]
    assert from_country(Named(), places, ["Izal"], "same")[0] == "ES"


def test_an_artist_from_nowhere_known_has_no_countrymen():
    places = Places()
    assert from_country(Named(), places, ["Izal"], "same") == ("", []) and not places.asked
