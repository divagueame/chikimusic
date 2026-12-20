from megam import cli
from megam.cli import common
from megam.db.store import Store
from megam.domain.models import Candidate, SourceTrack
from megam.usecases.batch import parse_album_list

from tests.test_get import app, playlist  # noqa: F401  (fixture)


def test_parse_album_list():
    entries, bad = parse_album_list(
        "\ufeff# note\nA - B\n\na - b\nC\tD - E\nF - G - H\njunk\n"
    )
    assert entries == [("A", "B"), ("C", "D - E")]
    assert bad == ["F - G - H", "junk"]


def test_list_downloads_only_exact_matches_and_skips_owned(app, tmp_path, monkeypatch, capsys):
    listing = tmp_path / "list.txt"
    listing.write_text("AC/DC - Powerage\nAC/DC - Nope\n")
    monkeypatch.setattr(common, "make_source", lambda c: app.source)
    assert cli.main(["get", "list", str(listing)]) == 1
    assert app.source.downloaded == ["One", "Two"]  # from the exact playlist
    assert "Nope" in capsys.readouterr().out

    listing.write_text("AC/DC - Powerage\n")
    app.source.candidates = []
    assert cli.main(["get", "list", str(listing)]) == 0
    assert "already have" in capsys.readouterr().out


def test_list_names_the_songs_it_cannot_find(app, tmp_path, monkeypatch, capsys):
    listing = tmp_path / "list.txt"
    listing.write_text("AC/DC - Powerage\n")
    app.source.candidates = [playlist("half", "One")]
    monkeypatch.setattr(common, "make_source", lambda c: app.source)
    assert cli.main(["get", "list", str(listing)]) == 1
    assert app.source.downloaded == ["One"]  # half the album is enough to trust it
    assert "missing Two" in capsys.readouterr().out


def test_list_finds_a_song_on_its_own(app, tmp_path, monkeypatch, capsys):
    listing = tmp_path / "list.txt"
    listing.write_text("AC/DC - Powerage\n")
    app.source.candidates = [playlist("half", "One")]
    app.source.videos = [Candidate("v", "AC/DC - Two", "x", (SourceTrack("v", "AC/DC - Two"),))]
    monkeypatch.setattr(common, "make_source", lambda c: app.source)
    assert cli.main(["get", "list", str(listing)]) == 0
    assert app.source.downloaded == ["One", "AC/DC - Two"]


def test_playlists_by_name(app, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(common, "make_source", lambda c: app.source)
    assert cli.main(["get", "playlist", "mix"]) == 1
    assert app.source.downloaded == [] and "half" in capsys.readouterr().out

    assert cli.main(["get", "playlist", "mix", "--pick", "1,2"]) == 0
    assert (app.music / "mix" / "full" / "02 - Two.m4a").is_file()
    assert (app.music / "mix" / "half" / "01 - One.m4a").is_file()
    cli.main(["get", "playlist", "mix", "--pick", "2"])
    assert len(app.source.downloaded) == 3
    with Store(tmp_path / "m.db") as store:
        assert {a.type for a in store.albums()} == {"Playlist"}


def test_list_again_downloads_what_the_phone_has_once(app, tmp_path, monkeypatch, capsys):
    listing = tmp_path / "list.txt"
    listing.write_text("AC/DC - Powerage\n")
    monkeypatch.setattr(common, "make_source", lambda c: app.source)
    assert cli.main(["get", "list", str(listing)]) == 0
    with Store(tmp_path / "m.db") as store:  # as if moved to the phone
        for record in store.files("mac"):
            store.add_file("phone", record.path, track_id=record.track_id, size=record.size)
            (app.music / record.path).unlink()
    assert cli.main(["get", "list", str(listing)]) == 0
    assert len(app.source.downloaded) == 2

    assert cli.main(["get", "list", str(listing), "--again"]) == 0
    assert len(app.source.downloaded) == 4
    assert cli.main(["get", "list", str(listing), "--again"]) == 0  # they are on the Mac now
    assert len(app.source.downloaded) == 4
