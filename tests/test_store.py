import sqlite3

import pytest

from megam.db import store as store_module
from megam.db.store import Store
from megam.domain.models import Album, Artist, Track


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "sub" / "m.db") as s:
        yield s


def make_track(store):
    album = store.save_album(Album(Artist("Beyoncé", mbid="a1"), "4", 2011, mbid="r1"))
    return album, store.save_track(album.id, Track("Love", 1, duration=200.0))


def test_saving_twice_by_mbid_does_not_duplicate(store):
    first, track = make_track(store)
    second, again = make_track(store)
    assert (first.id, first.artist.id, track.id) == (second.id, second.artist.id, again.id)
    assert store.find_artists("BEYONCE") == [first.artist]
    assert store.find_albums(first.artist.id, "4") == [first]
    assert store.tracks(first.id) == [track]


def test_without_mbid_equal_names_are_not_merged(store):
    a, b = store.save_artist(Artist("X")), store.save_artist(Artist("X"))
    assert a.id != b.id and len(store.find_artists("x")) == 2


def test_delete_keeps_history_and_frees_the_path(store):
    _, track = make_track(store)
    old = store.add_file("phone", "a.m4a", track_id=track.id, size=5, codec="aac")
    with pytest.raises(sqlite3.IntegrityError):
        store.add_file("phone", "a.m4a")
    store.mark_deleted(old)
    new = store.add_file("phone", "a.m4a", track_id=track.id)
    store.mark_verified(new)
    assert [f.id for f in store.files("phone")] == [new]
    assert store.files("phone")[0].verified_at
    assert [f.id for f in store.files("phone", include_deleted=True)] == [old, new]


def test_bad_location_is_rejected(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.add_file("cloud", "a")


def test_jobs(store):
    job = store.add_job("get")
    store.set_job(job, "failed", "no playlist")
    (failed,) = store.jobs("failed")
    assert (failed.id, failed.kind, failed.error) == (job, "get", "no playlist")


def test_migration_backs_up_and_keeps_data(tmp_path, monkeypatch):
    path = tmp_path / "m.db"
    with Store(path) as s:
        s.save_artist(Artist("X"))
    monkeypatch.setattr(
        store_module,
        "MIGRATIONS",
        [*store_module.MIGRATIONS, "ALTER TABLE artist ADD COLUMN note TEXT;"],
    )
    with Store(path) as s:
        assert len(s.find_artists("X")) == 1
    assert (tmp_path / f"m.db.v{len(store_module.MIGRATIONS) - 1}.bak").exists()


def test_failed_migration_changes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "m.db"
    Store(path).close()
    good = store_module.MIGRATIONS
    monkeypatch.setattr(
        store_module, "MIGRATIONS", [*good, "CREATE TABLE x (a); SELECT nope;"]
    )
    with pytest.raises(sqlite3.Error):
        Store(path)
    monkeypatch.setattr(store_module, "MIGRATIONS", good)
    Store(path).close()
    with sqlite3.connect(path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'x'").fetchone()


def test_newer_database_is_refused(tmp_path):
    path = tmp_path / "m.db"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="newer"):
        Store(path)


def test_an_old_database_gains_the_new_columns(tmp_path, monkeypatch):
    path = tmp_path / "m.db"
    everything = store_module.MIGRATIONS
    monkeypatch.setattr(store_module, "MIGRATIONS", everything[:1])
    with sqlite3.connect(path) as db:
        db.executescript(everything[0])
        db.execute("INSERT INTO job (kind, state) VALUES ('get', 'running')")
        db.execute("PRAGMA user_version = 1")
    monkeypatch.setattr(store_module, "MIGRATIONS", everything)
    with Store(path) as s:
        (job,) = s.jobs()
    assert (job.state, job.error) == ("failed", "interrupted")


def test_only_jobs_of_dead_processes_are_swept(tmp_path):
    path = tmp_path / "m.db"
    with Store(path) as s:
        mine, crashed = s.add_job("get", source_url="u"), s.add_job("get")
        s.set_job(mine, "running")
        s.set_job(crashed, "running")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE job SET pid = 2147483646 WHERE id = ?", (crashed,))
    with Store(path) as s:
        assert [(j.state, j.source_url) for j in s.jobs()] == [("running", "u"), ("failed", None)]


def test_database_allows_a_reader_while_writing(store):
    assert store._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_restoring_a_record_whose_path_is_taken_changes_nothing(tmp_path):
    with Store(tmp_path / "m.db") as store:
        old = store.add_file("mac", "A/one.m4a")
        store.mark_deleted(old)
        new = store.add_file("mac", "A/one.m4a")
        store.restore(old)
        assert [f.id for f in store.files("mac")] == [new]
        store.mark_deleted(new)
        store.restore(old)
        assert [f.id for f in store.files("mac")] == [old]
