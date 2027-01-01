import unicodedata

import pytest

from megam.cli import main
from megam.db.store import Store
from megam.domain.models import Album, Artist, Tags, Track
from megam.domain.parsing import strip_copy_suffix
from megam.usecases import library


@pytest.mark.parametrize(
    ("title", "clean"),
    [
        ("Mozas-1", "Mozas"),
        ("Joven poeta (2012)-2", "Joven poeta (2012)"),
        ("Blink-182", "Blink-182"),
        ("Suite, Part-1", "Suite, Part-1"),
        ("Vol.-2", "Vol.-2"),
        ("Take - 1", "Take - 1"),
        ("-1", "-1"),
    ],
)
def test_copy_suffix(title, clean):
    assert strip_copy_suffix(title) == clean


def test_a_title_taken_from_a_file_name_has_no_copy_suffix():
    assert library.fill_from_name(Tags("A", "B"), "03 - Mozas-1.mp3").title == "Mozas"


def record(store, album, titles, artist="A", on_phone=True):
    found = store.find_artists(artist)
    saved = store.save_album(Album(found[0] if found else store.save_artist(Artist(artist)), album))
    for number, title in enumerate(titles, 1):
        track = store.save_track(saved.id, Track(title, number))
        if on_phone:
            store.add_file("phone", f"/d/{album}/{number:02} - {title}.mp3", track_id=track.id)
    return saved


def test_only_titles_that_came_from_a_phone_file_are_cleaned(tmp_path):
    with Store(tmp_path / "m.db") as store:
        record(store, "Heard", ["Mozas-1", "Alentejo"])
        record(store, "Catalogue", ["Opus-1"], on_phone=False)
        assert [(t.title, new) for _, t, new in library.title_fixes(store)] == [("Mozas-1", "Mozas")]


def test_titles_command_previews_then_applies_with_a_copy(tmp_path, monkeypatch, capsys):
    db = tmp_path / "m.db"
    monkeypatch.setenv("MEGAM_DB_PATH", str(db))
    with Store(db) as store:
        album = record(store, "Heard", ["Mozas-1"])
    assert main(["titles"]) == 0
    assert "Mozas-1  ->  Mozas" in capsys.readouterr().out
    with Store(db) as store:
        assert store.tracks(album.id)[0].title == "Mozas-1"
    assert main(["titles", "--apply"]) == 0
    with Store(db) as store:
        assert store.tracks(album.id)[0].title == "Mozas"
    with Store(tmp_path / "m.db.before-titles.bak") as copy:
        assert copy.tracks(album.id)[0].title == "Mozas-1"


def test_albums_with_the_same_songs_are_suspects(tmp_path):
    songs = ["One", "Two", "Three", "Four"]
    with Store(tmp_path / "m.db") as store:
        record(store, "First", songs)
        record(store, "Second", [f"{s}-1" for s in songs])
        record(store, "Other", ["Five", "Six", "Seven", "Eight"])
        record(store, "Single", ["One"])
        record(store, "Single again", ["One"])
        record(store, "Someone else", songs, artist="B")
        ((artist, titles, count),) = library.suspects(store)
    assert (artist, titles, count) == ("A", ["First", "Second"], 4)


def test_a_wrong_album_that_was_replaced_is_no_longer_a_suspect(tmp_path):
    songs = ["One", "Two", "Three", "Four"]
    with Store(tmp_path / "m.db") as store:
        record(store, "First", songs)
        record(store, "Second", songs, on_phone=False)  # known, and its files are gone
        assert library.suspects(store) == []


def test_accents_stored_differently_on_the_phone_still_match(tmp_path):
    with Store(tmp_path / "m.db") as store:
        album = record(store, "Heard", ["Canción-1"], on_phone=False)
        (track,) = store.tracks(album.id)
        decomposed = unicodedata.normalize("NFD", "/d/01 - Canción-1.mp3")
        store.add_file("phone", decomposed, track_id=track.id)
        assert [new for _, _, new in library.title_fixes(store)] == ["Canción"]
