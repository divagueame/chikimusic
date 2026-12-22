import random
from datetime import date

import pytest

from megam.domain.models import Album, Artist
from megam.usecases.discover import from_country, new_albums, suggest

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


class Releases:
    """A catalogue of {artist ref: (name, fans, [(title, released)])}."""

    def __init__(self, **artists):
        self.artists = artists

    def search_artists(self, name):
        if name == "Broken":
            raise OSError("no network")
        return [Artist(n, ref=ref, fans=fans) for ref, (n, fans, _) in self.artists.items()]

    def albums(self, artist):
        return [Album(artist, title, int(day[:4]), released=day) for title, day in self.artists[artist.ref][2]]


def new(catalog, **owned):
    return [(a.artist.ref, a.title) for a in new_albums(catalog, owned, date(2026, 12, 22))]


def test_new_albums_are_those_of_the_last_year_not_owned_newest_first():
    catalog = Releases(a=("Ana", 1, [
        ("Old", "2024-01-01"), ("Mine", "2026-02-01"), ("Mine (Deluxe Edition)", "2026-03-01"), ("Spring", "2026-04-01"),
        ("Autumn", "2026-10-01"), ("Autumn", "2026-09-30"), ("Not out yet", "2027-02-19")]))
    assert new(catalog, Ana={"Mine"}) == [("a", "Autumn"), ("a", "Spring")]


def test_of_namesakes_the_one_whose_albums_you_have_counts():
    famous, mine = ("Deluxe", 900, [("Hit", "2026-05-01")]), ("Deluxe", 5, [("Reconstrucción", "2005-01-01"), ("Vuelta", "2026-05-01")])
    assert new(Releases(a=famous, b=mine), Deluxe={"Reconstrucción"}) == [("b", "Vuelta")]
    assert new(Releases(a=mine, b=famous), Deluxe={"Neither"}) == [("b", "Hit")]  # else the best known


def test_an_old_catalogue_put_online_in_one_day_is_not_new():
    songs = [(f"Reissue {n}", "2026-01-28") for n in range(4)]
    assert new(Releases(a=("Ana", 1, [*songs, ("New", "2026-06-01")])), Ana={"Mine"}) == [("a", "New")]


def test_one_artist_failing_hides_no_other_but_all_failing_is_said():
    catalog = Releases(a=("Ana", 1, [("New", "2026-06-01")]))
    assert new(catalog, Ana=set(), Broken=set()) == [("a", "New")]
    with pytest.raises(OSError):
        new(catalog, Broken=set())
