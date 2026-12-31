import sqlite3
from dataclasses import replace

import pytest

from megam import cli
from megam.adapters.tags import has_cover, read_tags
from megam.cli import common
from megam.db.store import Store
from megam.domain.models import Album, Artist, Candidate, Downloaded, SourceTrack, Tags, Track

from tests.fakes import FakeCover, FakeMetadata, FakeSource

ARTIST = Artist("AC/DC", mbid="a1")
ALBUM = Album(ARTIST, "Powerage", 1978, mbid="r1")
TRACKS = [Track("One", 1, duration=100), Track("Two", 2, duration=200)]
JPEG = b"\xff\xd8\xff" + b"0" * 100


class Source(FakeSource):
    """Downloads real audio files; `broken` titles fail."""

    def __init__(self, template, candidates, broken=()):
        super().__init__(candidates)
        self.template, self.broken, self.downloaded = template, set(broken), []

    def download(self, track, folder, cancelled):
        if track.title in self.broken:
            raise OSError("no network")
        self.downloaded.append(track.title)
        path = folder / f"{len(self.downloaded)}.m4a"
        path.write_bytes(self.template.read_bytes())
        return Downloaded(path, track.url, "aac", 128)


def playlist(name, *titles):
    seconds = {"One": 100, "Two": 200}
    tracks = tuple(SourceTrack(f"{name}/{t}", t, seconds.get(t)) for t in titles)
    return Candidate(f"https://p/{name}", name, tracks=tracks)


@pytest.fixture
def app(tmp_path, monkeypatch, capsys, make_audio):
    (tmp_path / "c.toml").write_text(
        f'db_path = "{tmp_path.as_posix()}/m.db"\nlibrary_dir = "{tmp_path.as_posix()}/music"\n'
    )
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "c.toml"))
    monkeypatch.setattr(common, "make_metadata", lambda c, **_: FakeMetadata([ARTIST], [ALBUM], TRACKS))
    monkeypatch.setattr(common, "make_cover", lambda c: FakeCover(JPEG))
    template = make_audio("template.m4a")

    class App:
        music = tmp_path / "music"
        source = Source(template, [playlist("half", "One"), playlist("full", "One", "Two")])

        def run(self, *argv):
            monkeypatch.setattr(common, "make_source", lambda c: self.source)
            code = cli.main(["get", "album", "AC/DC", "powerage", *argv])
            return code, capsys.readouterr().out

        def jobs(self):
            with Store(tmp_path / "m.db") as store:
                return [(j.state, j.error) for j in store.jobs()]

    return App()


def test_nothing_is_chosen_for_you(app):
    code, out = app.run()
    assert code == 1 and "full" in out and "--pick" in out
    assert app.source.downloaded == []


def test_download_tags_and_records(app):
    code, out = app.run("--pick", "1")
    assert code == 0, out
    first = app.music / "AC-DC" / "Powerage (1978)" / "01 - One.m4a"
    assert read_tags(first) == Tags("AC/DC", "Powerage", "One", 1, 1) and has_cover(first)
    assert app.jobs() == [("done", None)]
    assert list((app.music / ".tmp").glob("*.m4a")) == []


def test_running_again_downloads_nothing(app):
    app.run("--pick", "1")
    code, out = app.run("--pick", "1")
    assert code == 0 and app.source.downloaded == ["One", "Two"] and "already" in out


def test_missing_and_failed_tracks_are_reported_and_retried(app):
    app.source.broken = {"Two"}
    code, out = app.run("--pick", "1")
    assert code == 1 and "failed: 02 Two" in out
    assert app.jobs()[0][0] == "failed" and "no network" in app.jobs()[0][1]
    app.source.broken = set()
    code, _ = app.run("--pick", "1")
    assert code == 0 and app.source.downloaded == ["One", "Two"]

    code, out = app.run("--pick", "2")  # the half playlist; all owned by now
    assert code == 0


def test_partial_playlist_names_what_is_missing(app):
    code, out = app.run("--pick", "2")
    assert code == 1 and "missing: 02 Two" in out


def test_an_existing_file_is_never_overwritten(app):
    folder = app.music / "AC-DC" / "Powerage (1978)"
    folder.mkdir(parents=True)
    (folder / "01 - One.m4a").write_bytes(b"mine")
    code, _ = app.run("--pick", "1")
    assert code == 0 and (folder / "01 - One.m4a").read_bytes() == b"mine"
    assert len(list(folder.glob("01 - One*.m4a"))) == 2


def test_a_file_deleted_by_hand_is_downloaded_again(app):
    app.run("--pick", "1")
    (app.music / "AC-DC" / "Powerage (1978)" / "01 - One.m4a").unlink()
    app.run("--pick", "1")
    assert app.source.downloaded == ["One", "Two", "One"]


def test_cancel_marks_the_job(app, monkeypatch):
    def interrupted(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(app.source, "download", interrupted)
    code, _ = app.run("--pick", "1")
    assert code == 130 and app.jobs() == [("failed", "cancelled")]


def test_the_playlist_is_recorded_and_shown_after_a_failure(app, capsys):
    app.source.broken = {"Two"}
    app.run("--pick", "1")
    assert cli.main(["status"]) == 0
    assert "https://p/full" in capsys.readouterr().out


def test_a_stand_in_cover_is_said_once(app, monkeypatch):
    asked = []

    class Stand(FakeCover):
        used = "artist picture"

        def cover(self, album, source_url=None):
            asked.append(album)
            return JPEG

    monkeypatch.setattr(common, "make_cover", lambda c: Stand())
    code, out = app.run("--pick", "1")
    assert code == 0 and "cover: artist picture" in out and len(asked) == 1


def test_the_same_album_from_another_catalogue_is_one_record(tmp_path):
    from megam.db.store import Store
    from megam.domain.models import Album, Artist, Track
    from megam.usecases.get import save

    tracks = [Track("One", 1), Track("Two", 2)]
    from_deezer = Album(Artist("A", ref="dz:1"), "B", 2000, ref="dz:2")
    from_mb = Album(Artist("A", mbid="a-1"), "B", 2000, mbid="g-1")
    with Store(tmp_path / "m.db") as store:
        for first, then in ((from_deezer, from_mb), (from_mb, from_deezer)):
            album, saved = save(store, first, tracks)
            assert save(store, replace(first, picture="p"), tracks)[0].picture == "p"  # for the cover
            again, resaved = save(store, then, tracks)
            assert (again.id, [t.id for t in resaved]) == (album.id, [t.id for t in saved])
            assert save(store, from_mb, tracks)[0].mbid == "g-1"
            assert len(store.albums()) == 1 and len(store.find_artists("A")) == 1
            store._write("DELETE FROM track")
            store._write("DELETE FROM album")
            store._write("DELETE FROM artist")

        save(store, from_deezer, tracks)
        save(store, from_mb, [Track("Other", 1)])  # different tracks: not the same album
        assert len(store.albums()) == 2


def test_says_when_you_had_an_album_before(tmp_path):
    from megam.db.store import Store
    from megam.domain.models import Album, Artist, Track
    from megam.usecases.get import had_before, save

    library = tmp_path / "music"
    library.mkdir()
    (library / "one.m4a").write_bytes(b"x")
    wanted = Album(Artist("a"), "b")
    with Store(tmp_path / "m.db") as store:
        assert had_before(store, library, wanted) is None
        _, (one, two) = save(store, Album(Artist("A"), "B"), [Track("One", 1), Track("Two", 2)])
        store.add_file("mac", "one.m4a", track_id=one.id, downloaded_at="2026-01-02T10:00:00")
        store.add_file("phone", "p/two", artist="A", album="B")
        assert had_before(store, library, wanted) is None  # both still there
        (library / "one.m4a").unlink()
        for record in store.files("phone"):
            store.mark_deleted(record.id)
        note = had_before(store, library, wanted)
        assert "2 tracks" in note and "downloaded 2026-01-02" in note and "gone by 2" in note
        store.add_file("phone", "p/one", track_id=one.id)  # moved, not gone
        assert "1 track" in had_before(store, library, wanted)


def test_old_names_with_noise_are_still_the_same_album(tmp_path):
    from megam.db.store import Store
    from megam.domain.models import Album, Artist, Track
    from megam.usecases.get import save

    old = ["AROUND THE WORLD (Official Video)", "Two [Remastered]", "Three", "Four", "Fuor"]
    new = ["Around the World", "Two", "Three", "Four", "Five"]
    with Store(tmp_path / "m.db") as store:
        first, _ = save(store, Album(Artist("A"), "B"), [Track(t, n) for n, t in enumerate(old, 1)])
        again, _ = save(
            store, Album(Artist("A", mbid="a"), "B", mbid="g"), [Track(t, n) for n, t in enumerate(new, 1)]
        )
        assert again.id == first.id
        other, _ = save(store, Album(Artist("A"), "B"), [Track("Uno", 1), Track("Dos", 2)])
        assert other.id != first.id


def test_again_downloads_what_is_only_on_the_phone(tmp_path):
    from megam.db.store import Store
    from megam.domain.matching import Matching, Pair
    from megam.domain.models import Album, Artist, SourceTrack, Track
    from megam.usecases.get import download_album, save
    from tests.fakes import FakeCover, FakeSource

    with Store(tmp_path / "m.db") as store:
        album, (one,) = save(store, Album(Artist("A"), "B"), [Track("One", 1)])
        store.add_file("phone", "p/one", track_id=one.id)
        matching = Matching([Pair(one, SourceTrack("u", "One"), 1.0)], [], [])
        args = (FakeSource(), FakeCover(), store, tmp_path / "music", album, [one], matching)
        assert download_album(*args).owned == [one]
        report = download_album(*args, again=True)
        assert report.owned == [] and len(report.downloaded) + len(report.failed) == 1


def test_a_file_whose_title_disagrees_does_not_count_after_a_merge(tmp_path):
    from megam.db.store import Store
    from megam.domain.models import Album, Artist, Track
    from megam.usecases.get import save

    with Store(tmp_path / "m.db") as store:
        _, old = save(store, Album(Artist("A"), "B"), [Track(t, n) for n, t in enumerate("abcd", 1)] + [Track("Wrong", 5)])
        for track in old:
            store.add_file("mac", f"{track.number}.m4a", track_id=track.id)
        new = [Track(t, n) for n, t in enumerate("abcd", 1)] + [Track("Five", 5)]
        save(store, Album(Artist("A", mbid="a"), "B", mbid="g"), new)
        linked = {f.path: f.track_id for f in store.files("mac")}
        assert linked["5.m4a"] is None and all(linked[f"{n}.m4a"] for n in range(1, 5))


def test_folders_differing_only_in_case_or_accent_form_are_not_shared(tmp_path):
    import unicodedata

    from megam.db.store import Store
    from megam.domain.models import Album, Artist, Track
    from megam.usecases.get import _destination, save

    with Store(tmp_path / "m.db") as store:
        _, (old,) = save(store, Album(Artist("A"), "Other"), [Track("x", 1)])
        store.add_file("mac", unicodedata.normalize("NFD", "a/CAFÉ/1.m4a"), track_id=old.id)
        album, (track,) = save(store, Album(Artist("A"), "Café"), [Track("y", 1)])
        assert _destination(store, tmp_path, album, track, "m4a", False).parent.name != "Café"


def test_album_size_is_unknown_when_the_tracklist_cannot_be_read():
    from megam.usecases.search import album_size

    class Broken:
        def tracks(self, album):
            raise OSError("busy")

    class Partial:
        def tracks(self, album):
            return [Track("a", 1, duration=60), Track("b", 2)]

    album = Album(Artist("A"), "B")
    assert album_size(Broken(), album) == (None, None)
    assert album_size(Partial(), album) == (2, None)


def test_another_song_in_the_place_of_an_unwanted_one_is_wanted(tmp_path):
    from megam.usecases.get import save

    with Store(tmp_path / "m.db") as store:
        album, (track,) = save(store, Album(Artist("A"), "B", mbid="m"), [Track("Skit", 1)])
        store.set_unwanted([track.id], True)
        save(store, album, [Track("Skit", 1)])
        assert store.unwanted() == {track.id}
        save(store, album, [Track("Hit", 1)])
        assert not store.unwanted()


def test_a_song_that_cannot_be_noted_leaves_no_file(app, monkeypatch):
    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(Store, "add_file", full)
        app.run("--pick", "1")
    assert list(app.music.rglob("*.m4a")) == []
    app.run("--pick", "1")
    assert sorted(p.name for p in app.music.rglob("*.m4a")) == ["01 - One.m4a", "02 - Two.m4a"]
