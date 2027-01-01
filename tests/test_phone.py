import pytest

from megam import cli
from megam.adapters.tags import write_tags
from megam.adapters.vlc import DeviceError, Vlc
from megam.db.store import Store
from megam.domain.models import Album, Artist, Tags, Track
from megam.usecases import phone as use
from megam.usecases.library import scan


@pytest.fixture
def env(tmp_path, make_audio, vlc, monkeypatch):
    class Env:
        library = tmp_path / "library"
        store = Store(tmp_path / "m.db")
        device = Vlc(vlc.host)
        server = vlc

        def mac(self, *titles, artist="A", album="B"):
            for number, title in enumerate(titles, 1):
                path = make_audio(f"library/{artist}/{album}/{number:02} - {title}.m4a")
                write_tags(path, Tags(artist, album, title, number, 1))
            scan(self.store, self.library)

        def phone(self, name, tags):
            path = make_audio(f"made/{name}")
            write_tags(path, tags)
            vlc.add(name, path.read_bytes())

        def mac_files(self):
            return sorted(p.name for p in self.library.rglob("*.m4a"))

        def upload(self, **options):
            return use.upload(self.store, self.device, self.library, "A", None, **options)

    monkeypatch.setattr(use.time, "sleep", lambda seconds: None)
    env = Env()
    env.library.mkdir()
    yield env
    env.store.close()


def test_index_reads_each_file_once(env):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    env.phone("untracked.m4a", Tags("C", "D"))
    env.server.add("junk.vlc", b"x")
    first = use.refresh(env.store, env.device)
    assert (first.added, first.unidentified) == (2, 1)
    reads = env.server.reads
    again = use.refresh(env.store, env.device)
    assert (again.added, again.gone, env.server.reads) == (0, 0, reads)
    assert use.album_list(env.store) == ["A - B", "C - D"]
    assert env.store.album_locations(Album(Artist("c"), "d"))[1] == {"phone"}


def test_index_notices_removals_but_an_empty_answer_is_distrusted(env):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    env.phone("two.m4a", Tags("A", "B", "Two", 2))
    use.refresh(env.store, env.device)
    saved = dict(env.server.files)
    env.server.files.clear()
    assert use.refresh(env.store, env.device).gone == 0
    env.server.files.update(list(saved.items())[:1])
    assert use.refresh(env.store, env.device).gone == 1


def test_upload_previews_by_default(env):
    env.mac("One")
    report = env.upload()
    assert report.planned == ["A - B - 01 - One.m4a"]
    assert env.server.files == {} and env.mac_files() == ["01 - One.m4a"]


def test_upload_verifies_then_deletes_only_what_arrived(env):
    env.mac("One", "Two")
    report = env.upload(apply=True)
    assert len(report.verified) == 2 and report.kept == []
    assert sorted(env.server.files) == ["A - B - 01 - One.m4a", "A - B - 02 - Two.m4a"]
    assert env.mac_files() == [] and env.store.files("mac") == []
    assert all(f.verified_at for f in env.store.files("phone"))


@pytest.mark.parametrize("fault", ["truncate_uploads", "lose_uploads"])
def test_a_bad_upload_keeps_the_local_file(env, fault):
    env.mac("One")
    setattr(env.server, fault, True)
    report = env.upload(apply=True)
    assert report.verified == [] and len(report.kept) == 1
    assert env.mac_files() == ["01 - One.m4a"] and len(env.store.files("mac")) == 1


def test_unknown_size_keeps_the_local_file(env, monkeypatch):
    env.mac("One")
    monkeypatch.setattr(env.device, "size", lambda file: None)
    assert env.upload(apply=True).verified == []
    assert env.mac_files() == ["01 - One.m4a"]


def test_keep_and_no_second_copy(env):
    env.mac("One")
    env.upload(apply=True, keep=True)
    env.upload(apply=True, keep=True)
    assert len(env.server.files) == 1 and env.mac_files() == ["01 - One.m4a"]


def test_a_different_file_with_the_same_name_is_left_alone(env):
    env.mac("One")
    env.server.add("A - B - 01 - One.m4a", b"someone else's")
    report = env.upload(apply=True)
    assert len(report.verified) == 1 and len(env.server.files) == 2
    assert env.server.files["A - B - 01 - One.m4a"] == b"someone else's"


def test_download_the_named_album_only(env):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    env.phone("other.m4a", Tags("A", "Z", "Other", 1))
    use.refresh(env.store, env.device)
    preview = use.download(env.store, env.device, env.library, "a", "b")
    assert [str(p) for p in preview.planned] == ["A/B/01 - One.m4a"] and env.mac_files() == []
    done = use.download(env.store, env.device, env.library, "a", "b", apply=True)
    assert len(done.verified) == 1 and env.mac_files() == ["01 - One.m4a"]
    assert use.download(env.store, env.device, env.library, "a", "b", apply=True).verified == []


def test_an_interrupted_download_leaves_nothing_that_looks_complete(env, monkeypatch):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    use.refresh(env.store, env.device)
    real = env.device.size
    monkeypatch.setattr(env.device, "size", lambda file: real(file) + 1)
    report = use.download(env.store, env.device, env.library, "A", "B", apply=True)
    assert len(report.kept) == 1 and env.mac_files() == [] and env.store.files("mac") == []


def test_duplicates_are_listed_for_removal_by_hand(env):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    env.server.add("one.m4a", env.server.files["one.m4a"])
    env.phone("two.m4a", Tags("A", "B", "Two", 2))
    use.refresh(env.store, env.device)
    assert use.duplicates(env.store) == [["one.m4a", "one-1.m4a"]]


def test_a_track_already_on_the_phone_is_not_sent_again(env):
    env.phone("old name.m4a", Tags("A", "B", "One", 1, 1))
    use.refresh(env.store, env.device)
    use.download(env.store, env.device, env.library, "A", "B", apply=True)
    preview = env.upload()
    assert preview.present == ["old name.m4a"] and preview.planned == []
    env.upload(apply=True)
    assert list(env.server.files) == ["old name.m4a"] and env.mac_files() == []


def test_another_version_on_the_phone_keeps_the_local_file(env):
    env.mac("One")
    env.phone("x.m4a", Tags("A", "B", "One", 1, 1))
    env.server.files["x.m4a"] += b"different"
    use.refresh(env.store, env.device)
    report = env.upload(apply=True)
    assert "different file" in report.kept[0][1]
    assert env.mac_files() == ["01 - One.m4a"] and list(env.server.files) == ["x.m4a"]


def test_the_phone_is_given_time_to_list_an_upload(env):
    env.mac("One")
    env.server.listing_lag = 3
    assert len(env.upload(apply=True).verified) == 1 and env.mac_files() == []


def test_old_files_without_title_tags_are_named_by_their_filename(env):
    env.phone("07 - OUTRUN MYSELF.m4a", Tags("Jack", "Call"))
    report = use.refresh(env.store, env.device)
    assert (report.added, report.unidentified) == (1, 0)
    (album,) = env.store.albums()
    assert [(t.number, t.title) for t in env.store.tracks(album.id)] == [(7, "OUTRUN MYSELF")]


def test_files_indexed_before_are_linked_without_reading_them_again(env):
    env.phone("03 - Three.m4a", Tags("A", "B"))
    use.refresh(env.store, env.device)
    record = env.store.files("phone")[0]
    env.store._write("UPDATE file SET track_id = NULL WHERE id = ?", record.id)
    env.store._write("DELETE FROM track")
    reads = env.server.reads
    report = use.refresh(env.store, env.device)
    assert report.linked == 1 and env.server.reads == reads
    assert env.store.files("phone")[0].track_id


def test_an_unlinked_phone_copy_is_linked_before_the_local_file_goes(env):
    env.mac("One")
    env.upload(apply=True, keep=True)
    env.store._write("UPDATE file SET track_id = NULL WHERE location = 'phone'")
    env.upload(apply=True)
    assert env.mac_files() == [] and env.store.files("phone")[0].track_id


def test_a_phone_copy_of_another_track_never_releases_the_local_file(env):
    env.mac("One", "Two")
    env.upload(apply=True, keep=True)
    first, second = env.store.files("phone")
    env.store.set_file_track(first.id, second.track_id)
    env.store.set_file_track(second.id, first.track_id)
    for name in env.server.files:  # sizes now disagree with the swapped links too
        env.server.files[name] += b"x"
    report = env.upload(apply=True)
    assert env.mac_files() == ["01 - One.m4a", "02 - Two.m4a"] and report.kept


def test_a_file_that_drops_out_of_one_listing_keeps_its_record(env):
    env.mac("One", "Two")
    env.upload(apply=True)
    before = env.store.files("phone")
    name, data = next(iter(env.server.files.items()))
    del env.server.files[name]
    use.refresh(env.store, env.device)
    env.server.files[name] = data
    use.refresh(env.store, env.device)
    after = env.store.files("phone")
    assert {(f.id, f.track_id, f.verified_at) for f in after} == {
        (f.id, f.track_id, f.verified_at) for f in before
    }


def test_only_one_local_copy_of_a_track_is_sent(env):
    env.mac("One")
    copy = env.library / "A" / "B" / "01 - One (1).m4a"
    copy.write_bytes((env.library / "A" / "B" / "01 - One.m4a").read_bytes() + b"x")
    scan(env.store, env.library)
    report = env.upload(apply=True)
    assert len(env.server.files) == 1 and len(env.mac_files()) == 1 and report.kept


def test_copying_an_unknown_name_says_so(tmp_path, monkeypatch, capsys, vlc):
    monkeypatch.setenv("MEGAM_DB_PATH", str(tmp_path / "m.db"))
    monkeypatch.setenv("MEGAM_PHONE_HOST", vlc.host)
    assert cli.main(["phone", "upload", "Nobody"]) == 1
    assert "nothing by that artist" in capsys.readouterr().err


def test_a_stopped_copy_finishes_the_song_it_is_on(env):
    env.mac("One", "Two", "Three")
    seen = []
    report = env.upload(
        apply=True, progress=lambda done, total: seen.append((done, total)), cancelled=lambda: len(seen) == 1
    )
    assert seen == [(0, 3)] and len(report.verified) == 1
    assert len(env.mac_files()) == 2 and not report.kept


def test_a_copy_from_the_phone_counts_its_songs_and_can_be_stopped(env):
    for number, title in enumerate(("One", "Two", "Three"), 1):
        env.phone(f"{title}.m4a", Tags("A", "B", title, number))
    use.refresh(env.store, env.device)
    seen = []
    copy = lambda **options: use.download(
        env.store, env.device, env.library, "A", "B", apply=True,
        progress=lambda done, total: seen.append((done, total)), **options
    )
    assert len(copy(cancelled=lambda: len(seen) == 2).verified) == 2
    assert seen == [(0, 3), (1, 3)]
    assert len(copy().verified) == 1 and len(env.mac_files()) == 3


def test_a_file_there_without_a_record_is_taken_note_of(env):
    """It was put back by hand, say: the Library would go on saying it is only on the phone."""
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    use.refresh(env.store, env.device)
    use.download(env.store, env.device, env.library, "A", "B", apply=True)
    (record,) = env.store.files("mac")
    env.store.mark_deleted(record.id)
    report = use.download(env.store, env.device, env.library, "A", "B", apply=True)
    assert [f.path for f in env.store.files("mac")] == [record.path] and len(report.verified) == 1
    assert env.mac_files() == ["01 - One.m4a"]


def test_a_file_of_no_known_album_there_already_does_not_hide_the_others(env):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    env.phone("two.m4a", Tags("A", "B", "Two", 2))
    use.refresh(env.store, env.device)
    for f in env.store.files("phone"):
        env.store.set_file_track(f.id, None)
    use.download(env.store, env.device, env.library, "A", "B", apply=True)
    first, second = env.store.files("mac")
    env.store.mark_deleted(first.id)
    env.store.mark_deleted(second.id)
    (env.library / second.path).unlink()
    report = use.download(env.store, env.device, env.library, "A", "B", apply=True)
    assert len(report.verified) == 2 and len(env.mac_files()) == 2


def test_a_file_that_is_another_track_is_not_called_copied(env):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    use.refresh(env.store, env.device)
    use.download(env.store, env.device, env.library, "A", "B", apply=True)
    (record,) = env.store.files("mac")
    album = env.store.save_album(Album(Artist("A"), "B"))
    env.store.set_file_track(record.id, env.store.save_track(album.id, Track("One", 1)).id)
    report = use.download(env.store, env.device, env.library, "A", "B", apply=True)
    assert report.verified == [] and len(report.kept) == 1


def test_a_song_downloaded_meanwhile_is_not_copied_from_the_phone_too(env, monkeypatch):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    use.refresh(env.store, env.device)
    (there,) = env.store.files("phone")
    size = env.device.size

    def meanwhile(file):  # a download ends while this copy is on its way
        if not env.store.files("mac"):
            (env.library / "new.m4a").write_bytes(b"x")
            env.store.add_file("mac", "new.m4a", track_id=there.track_id, size=1)
        return size(file)

    monkeypatch.setattr(env.device, "size", meanwhile)
    report = use.download(env.store, env.device, env.library, "A", "B", apply=True)
    assert len(report.verified) == 1  # it is here, as asked
    assert env.mac_files() == ["new.m4a"] and len(env.store.files("mac")) == 1
    assert not list((env.library / ".tmp").iterdir())


@pytest.mark.parametrize("read_again", [True, False])
def test_vlc_in_a_new_folder_after_an_update_is_the_same_phone(env, read_again):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    env.phone("two.m4a", Tags("A", "B", "Two", 2))
    use.refresh(env.store, env.device, accept=True)
    before = {f.id: f.track_id for f in env.store.files("phone")}
    env.server.root = env.server.root.replace("F9C5149D", "0A1B2C3D")
    del env.server.files["two.m4a"]
    if read_again:
        reads = env.server.reads
        report = use.refresh(env.store, env.device)
        assert (report.added, report.gone, env.server.reads) == (0, 1, reads)
        [file] = env.store.files("phone")
        assert "0A1B2C3D" in file.path and before[file.id] == file.track_id
    else:
        assert len(use.download(env.store, env.device, env.library, "A", apply=True).verified) == 1


def test_another_phone_is_not_taken_for_a_moved_vlc(env, make_audio):
    env.phone("01 Intro.m4a", Tags("Old", "Album", "Intro", 1))
    use.refresh(env.store, env.device)
    env.server.root = env.server.root.replace("F9C5149D", "0A1B2C3D")
    env.server.files.clear()
    env.phone("01 Intro.m4a", Tags("Another", "Album with a longer name" * 200, "Intro", 1))  # of another size
    use.refresh(env.store, env.device)
    assert [f.artist for f in env.store.files("phone")] == ["Another"]


def test_a_moved_file_that_does_not_answer_does_not_stop_the_reading(env, monkeypatch):
    env.phone("one.m4a", Tags("A", "B", "One", 1))
    use.refresh(env.store, env.device)
    env.server.root = env.server.root.replace("F9C5149D", "0A1B2C3D")

    def fails(file):
        raise DeviceError("404")

    monkeypatch.setattr(env.device, "size", fails)
    report = use.refresh(env.store, env.device)
    assert (report.gone, report.unreadable) == (1, 1)


def test_a_file_that_cannot_be_removed_here_does_not_stop_the_rest(env, monkeypatch):
    env.mac("One", "Two")
    unlink = use.Path.unlink

    def held(path, *args, **kwargs):  # open in another program, on Windows
        if path.name == "01 - One.m4a":
            raise PermissionError("used by another process")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(use.Path, "unlink", held)
    report = env.upload(apply=True)
    assert len(report.verified) == 2 and len(env.server.files) == 2
    assert env.mac_files() == ["01 - One.m4a"]
    monkeypatch.undo()
    monkeypatch.setattr(use.time, "sleep", lambda seconds: None)
    again = env.upload(apply=True)  # it goes the next time, without being sent twice
    assert len(again.verified) == 1 and len(env.server.files) == 2 and env.mac_files() == []


def test_a_song_open_elsewhere_while_it_is_copied(env):
    env.mac("One", "Two")
    with next(env.library.rglob("01 - One.m4a")).open("rb"):  # Windows really refuses to remove it
        assert len(env.upload(apply=True).verified) == 2
    env.upload(apply=True)
    assert len(env.server.files) == 2 and env.mac_files() == []
