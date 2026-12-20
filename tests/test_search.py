import json

import pytest

from megam import cli
from megam.cli import common
from megam.db.store import Store
from megam.domain.models import Album, Artist, Track

from tests.fakes import FakeMetadata

ARTIST = Artist("Beyoncé", mbid="a1")
ALBUMS = [Album(ARTIST, "4", 2011, mbid="r1"), Album(ARTIST, "Lemonade", 2016, mbid="r2")]


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "c.toml"))
    (tmp_path / "c.toml").write_text(f'db_path = "{(tmp_path / "m.db").as_posix()}"\n')

    def run(metadata, *argv):
        monkeypatch.setattr(common, "make_metadata", lambda config, **_: metadata)
        code = cli.main(list(argv))
        return code, capsys.readouterr()

    return run


def own(tmp_path, album, location):
    with Store(tmp_path / "m.db") as store:
        saved = store.save_album(album)
        track = store.save_track(saved.id, Track("t", 1))
        store.add_file(location, f"{saved.id}.m4a", track_id=track.id)


def test_albums_json_marks_owned_and_possible(tmp_path, run):
    own(tmp_path, ALBUMS[0], "phone")
    own(tmp_path, Album(Artist("beyonce"), "LEMONADE"), "mac")  # no ids: only a candidate
    code, out = run(FakeMetadata([ARTIST], ALBUMS), "search", "albums", "beyonce", "--json")
    assert code == 0
    assert [(a["title"], a["owned"], a["maybe"]) for a in json.loads(out.out)] == [
        ("4", ["phone"], []),
        ("Lemonade", [], ["mac"]),
    ]


def test_ambiguous_artist_is_not_guessed(run):
    other = Artist("Beyoncé", mbid="a2", disambiguation="tribute")
    code, out = run(FakeMetadata([ARTIST, other], ALBUMS), "search", "albums", "Beyonce")
    assert code == 1
    assert "a2" in out.err and "tribute" in out.err and "Lemonade" not in out.out


def test_mbid_picks_the_artist(run):
    code, out = run(
        FakeMetadata([ARTIST], ALBUMS), "search", "albums", "Beyonce", "--mbid", "a1"
    )
    assert code == 0 and "Lemonade" in out.out


def test_search_artists(run):
    code, out = run(FakeMetadata([ARTIST]), "search", "artist", "bey")
    assert code == 0 and "Beyoncé" in out.out and "a1" in out.out


def test_an_id_from_the_other_catalogue_falls_back_to_the_only_name_match():
    from megam.usecases import search

    deezer = FakeMetadata([Artist("A", ref="dz:1"), Artist("Abba", ref="dz:2")])
    assert search.resolve_artist(deezer, "A", "a-mbid").ref == "dz:1"
    brainz = FakeMetadata([Artist("A", mbid="a-mbid")])
    assert search.resolve_artist(brainz, "A", "dz:1").mbid == "a-mbid"
    with pytest.raises(search.ArtistNotResolved):  # a wrong id of the same catalogue
        search.resolve_artist(brainz, "A", "other-mbid")
