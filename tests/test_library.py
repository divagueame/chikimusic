import os
import time
from pathlib import Path

import pytest

from megam.adapters.tags import TagError, has_cover, read_tags, write_tags
from megam.db.store import Store
from megam.domain.models import Album, Artist, Tags, Track
from megam.usecases import library
from megam.usecases.library import import_folder, scan, status

from tests.fakes import FakeCover


@pytest.fixture
def env(tmp_path, make_audio):
    class Env:
        library = tmp_path / "library"
        old = tmp_path / "old"
        store = Store(tmp_path / "m.db")

        def audio(self, relative, tags=None):
            path = make_audio(relative)
            if tags:
                write_tags(path, tags)
            return path

        def snapshot(self):
            return sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*.m*"))

    env = Env()
    env.library.mkdir()
    yield env
    env.store.close()


def test_scan_registers_then_changes_nothing(env):
    env.audio("library/A/B/01 - One.m4a", Tags("A", "B", "One", 1))
    env.audio("library/loose.mp3")
    env.audio("library/.tmp/half.m4a")
    first = scan(env.store, env.library)
    assert first.added == ["A/B/01 - One.m4a"] and first.unidentified == ["loose.mp3"]
    second = scan(env.store, env.library)
    assert (second.added, second.unidentified, second.removed) == ([], ["loose.mp3"], [])
    assert len(env.store.files("mac")) == 2


def test_scan_notices_removed_files_but_not_a_missing_disk(env):
    path = env.audio("library/A/B/01 - One.m4a", Tags("A", "B", "One", 1))
    scan(env.store, env.library)
    assert scan(env.store, env.library.parent / "unplugged").removed == []
    path.unlink()
    assert scan(env.store, env.library).removed == ["A/B/01 - One.m4a"]


def test_import_previews_then_copies_once(env):
    # the old app's layout: number only in the file name, no title tag
    env.audio("old/A/B/1 - One.mp3", Tags("A", "B"))
    env.audio("old/A/B/2 - Two.mp3", Tags("A", "B"))
    env.audio("old/mystery.mp3")
    before = env.snapshot()

    preview = import_folder(env.store, env.library, env.old)
    assert env.snapshot() == before and env.store.files("mac") == []
    assert [str(p) for _, p in preview.copies] == ["A/B/01 - One.mp3", "A/B/02 - Two.mp3"]
    assert [reason for _, reason in preview.skipped] == ["cannot identify"]

    import_folder(env.store, env.library, env.old, apply=True)
    assert read_tags(env.library / "A/B/02 - Two.mp3") == Tags("A", "B", "Two", 2, 1)
    assert set(before) <= set(env.snapshot())  # originals stay

    again = import_folder(env.store, env.library, env.old, apply=True)
    assert again.copies == [] and len(env.store.files("mac")) == 2
    assert scan(env.store, env.library).added == []


def test_a_match_with_a_catalogued_album_must_be_accepted(env):
    album = env.store.save_album(Album(Artist("A", mbid="a"), "B", 2000, mbid="r"))
    env.store.save_track(album.id, Track("One", 1))
    env.audio("old/x.mp3", Tags("a", "b", "one", 1))
    assert "accept" in import_folder(env.store, env.library, env.old).skipped[0][1]
    done = import_folder(env.store, env.library, env.old, apply=True, accept=True)
    assert [str(p) for _, p in done.copies] == ["A/B (2000)/01 - One.mp3"]
    assert [a.id for a in env.store.albums()] == [album.id]


def test_a_different_title_in_the_same_slot_is_not_merged(env):
    env.audio("old/1.mp3", Tags("A", "B", "One", 1))
    env.audio("old/2.mp3", Tags("A", "B", "Other", 1))
    result = import_folder(env.store, env.library, env.old, apply=True)
    assert len(result.copies) == 1 and "track 1" in result.skipped[0][1]


def test_status(env):
    album = env.store.save_album(Album(Artist("A"), "B"))
    one = env.store.save_track(album.id, Track("One", 1))
    env.store.save_track(album.id, Track("Two", 2))
    env.store.add_file("phone", "x", track_id=one.id, codec="aac", bitrate=128)
    env.store.set_job(env.store.add_job("get", album.id), "failed", "no playlist")
    (row,) = status(env.store, "a")
    assert (row.tracks, row.phone, row.mac, row.missing) == (2, 1, 0, ["02 Two"])
    assert row.quality == ["aac 128k"] and row.error == "no playlist"
    assert status(env.store, "nobody") == []


def test_import_adds_a_cover_where_there_is_none(env):
    env.audio("old/a.mp3", Tags("A", "B", "One", 1))
    jpeg = b"\xff\xd8\xff" + b"0" * 100
    import_folder(env.store, env.library, env.old, apply=True, cover=FakeCover(jpeg))
    assert has_cover(env.library / "A/B/01 - One.mp3")
    assert not has_cover(env.old / "a.mp3")


def test_a_file_that_cannot_be_copied_does_not_stop_the_import(env, monkeypatch):
    env.audio("old/1.mp3", Tags("A", "B", "One", 1))
    env.audio("old/2.mp3", Tags("A", "B", "Two", 2))
    real = library.write_tags

    def write(path, tags, art):
        if tags.title == "One":
            raise TagError("damaged")
        real(path, tags, art)

    monkeypatch.setattr(library, "write_tags", write)
    report = import_folder(env.store, env.library, env.old, apply=True)
    assert [str(p) for _, p in report.copies] == ["A/B/02 - Two.mp3"]
    assert [(f.name, why) for f, why in report.skipped] == [("1.mp3", "damaged")]
    assert not list((env.library / ".tmp").iterdir())


def test_quality_is_shown_as_a_range():
    from megam.cli.library import _quality_range

    assert _quality_range(["mp3 80k", "mp3 48k", "aac"]) == "aac, mp3 48-80k"
    assert _quality_range(["aac 128k"]) == "aac 128k"


def test_a_good_copy_takes_the_place_of_a_damaged_one(env, monkeypatch):
    env.audio("old/a/1.mp3", Tags("A", "B", "One", 1))
    env.audio("old/b/1.mp3", Tags("A", "B", "One", 1))
    real, seen = library.write_tags, []

    def write(path, tags, art):
        seen.append(path)
        if len(seen) == 1:
            raise TagError("damaged")
        real(path, tags, art)

    monkeypatch.setattr(library, "write_tags", write)
    report = import_folder(env.store, env.library, env.old, apply=True)
    assert (len(report.copies), len(report.skipped), report.owned) == (1, 1, [])


def test_a_file_that_may_not_be_written_is_imported_all_the_same(env):
    env.audio("old/1.mp3", Tags("A", "B", "One", 1)).chmod(0o444)  # from a CD, say
    report = import_folder(env.store, env.library, env.old, apply=True)
    assert len(report.copies) == 1 and not report.skipped


@pytest.mark.parametrize("breaks", ["copy", "record"])
def test_a_failed_copy_leaves_nothing_behind(env, monkeypatch, breaks):
    env.audio("old/1.mp3", Tags("A", "B", "One", 1))

    def cut_short(source, target):
        target.write_bytes(b"half")
        raise OSError("No space left on device")

    def fails(path):
        raise TagError("unreadable")

    monkeypatch.setattr(library.shutil, "copy2", cut_short) if breaks == "copy" else monkeypatch.setattr(library, "audio_info", fails)
    report = import_folder(env.store, env.library, env.old, apply=True)
    assert len(report.skipped) == 1 and not report.copies
    assert not [p for p in env.library.rglob("*") if p.is_file()]


def test_albums_named_with_a_symbol_are_not_mixed_up(tmp_path):
    artist, music = Artist("Ed Sheeran"), tmp_path / "music"
    music.mkdir()
    with Store(tmp_path / "db") as store:
        artist = store.save_artist(artist)
        for title in ("÷ (Deluxe)", "- (Deluxe)"):
            album = store.save_album(Album(artist, title))
            (music / f"{title[0]}.m4a").write_bytes(b"song")
            store.add_file("mac", f"{title[0]}.m4a", track_id=store.save_track(album.id, Track("One", 1)).id)
        band = store.save_artist(Artist("!!! (Chk Chk Chk)"))
        store._write("UPDATE album SET match_key = 'deluxe'")  # as the versions before wrote them
        store._write("UPDATE artist SET match_key = 'chk chk chk' WHERE id = ?", band.id)
        assert store.find_artists("!!! (Chk Chk Chk)") == [band]
        assert [h.album for h in library.holdings(store)] == ["- (Deluxe)", "÷ (Deluxe)"]
        assert [a.title for a in store.find_albums(artist.id, "÷ (Deluxe)")] == ["÷ (Deluxe)"]
        assert store.album_locations(Album(artist, "= (Deluxe)")) == (set(), set())
        library.remove(store, music, [("Ed Sheeran", "÷ (Deluxe)")])
        assert [f.path for f in store.files("mac")] == ["-.m4a"] and (music / "-.m4a").is_file()


def test_old_half_downloads_are_removed_and_recent_ones_kept(env):
    parts = env.library / ".tmp" / ".part"
    for name in ("old", "new"):
        (parts / name).mkdir(parents=True)
        (parts / name / "x.m4a.part").write_bytes(b"half")
    (parts / "empty").mkdir()
    importing = env.library / ".tmp" / "9-song.m4a"  # keeps the date of the song it is a copy of
    importing.write_bytes(b"song")
    long_ago = (time.time() - 8 * 86400,) * 2
    for path in (parts / "old" / "x.m4a.part", parts / "old", parts / "empty", importing):
        os.utime(path, long_ago)
    library.tidy(env.store, env.library)
    library.tidy(env.store, env.library / "unplugged")
    left = {str(p.relative_to(parts)) for p in parts.rglob("*") if p.is_file()}
    assert left == {str(Path("new") / "x.m4a.part")} and not (parts / "empty").exists() and importing.exists()
