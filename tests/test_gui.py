import json
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing, suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from megam import config as settings
from megam.adapters.musicbrainz import MetadataError
from megam.adapters.vlc import Vlc
from megam.config import Config
from megam.db.store import Store
from megam.domain.models import Album, Artist, Candidate, SourceBlocked, SourceTrack
from megam.gui import api as gui_api
from megam.gui.api import Api
from megam.gui.app import page
from megam.gui.i18n import Translator
from megam.usecases import phone
from tests.fakes import FakeCover, FakeDevice, FakeMetadata
from tests.test_tui import ALBUM, ARTIST, Source, Track


def make(tmp_path, make_audio, vlc=None, opened=None, tracks=("One",), told=None):
    config = Config(
        library_dir=tmp_path / "music",
        db_path=tmp_path / "m.db",
        phone_host=vlc.host if vlc else None,
    )
    source = Source(make_audio("a.m4a"))
    wanted = [Track(title, n, duration=1) for n, title in enumerate(tracks, 1)]
    return Api(
        config,
        metadata=lambda c: FakeMetadata([ARTIST], [ALBUM], wanted),
        source=lambda c: source,
        cover=lambda c: FakeCover(),
        device=lambda c: Vlc(vlc.host),
        open_folder=(opened if opened is not None else []).append,
        notify=(told if told is not None else []).append,  # no real notifications in tests
    )


def missing_of(api, ident):
    return [s for s in api.songs(ident) if s["state"] == "missing"]


@pytest.fixture(autouse=True)
def no_covers_from_the_internet(monkeypatch):
    monkeypatch.setattr(gui_api, "album_cover", lambda artist, album: None)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Saving the settings tries the music folder, which is in the home folder unless said."""
    monkeypatch.setenv("USERPROFILE" if sys.platform == "win32" else "HOME", str(tmp_path / "home"))


def finish(api):
    """Wait for the background threads."""
    for name in ("_worker", "_copier"):  # the one may start the other
        thread = getattr(api, name)
        if thread:
            thread.join(30)


def test_search_download_open_and_copy(tmp_path, make_audio, vlc):
    opened = []
    api = make(tmp_path, make_audio, vlc, opened)
    assert api.artists("A")[0]["name"] == "A"
    assert {k: api.albums(0)[0][k] for k in ("have", "fans")} == {"have": [], "fans": 0}
    assert api.album_size(0) == 1
    assert api.download([0], False) == 1
    finish(api)
    (item,) = api.status()["items"]
    assert (item["state"], item["done"], item["total"]) == ("done", 1, 1)
    api.open_folder()
    assert opened == [tmp_path / "music"]
    assert [p.name for p in opened[0].rglob("*.m4a")] == ["01 - One.m4a"]
    opened[0] = next(opened[0].rglob("*.m4a")).parent
    row = api.library()[0]  # what a copy would take, before making it
    assert row["computer_size"] > 0 and row["phone_size"] == 0
    api.to_phone([["A", "B [Deluxe]"]], True)
    finish(api)
    assert api.status()["copy"]["result"] == {"copied": 1, "failed": []}
    assert len(vlc.files) == 1 and list(opened[0].iterdir())
    row = api.library()[0]
    assert row.pop("phone_size") > 0
    assert row == {"artist": "A", "album": "B [Deluxe]", "liked": False, "computer": 1, "phone": 1, "both": 1, "missing": 0, "songs": 1, "computer_size": 0,
                   "computer_total": opened[0].joinpath("01 - One.m4a").stat().st_size}
    assert api.albums(0)[0]["have"] == ["computer", "phone"]


def test_searching_and_adding_do_not_wait_for_a_download(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    release, inside = threading.Event(), threading.Event()
    source = api._make_source(None)
    download = source.download

    def slow(*args):
        inside.set()
        release.wait(30)
        return download(*args)

    source.download = slow
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    assert inside.wait(30)
    assert api.artists("A") and api.albums(0)  # while it is still downloading
    assert api.download([0], False) == 0  # already queued
    api.remove(api.status()["items"][0]["id"])
    release.set()
    finish(api)
    assert api.status()["items"] == []


def test_only_one_lookup_at_a_time(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._busy.acquire()
    with pytest.raises(RuntimeError, match="wait"):
        api.artists("A")
    with pytest.raises(RuntimeError, match="wait"):
        api.save_settings("", "", False)


def test_settings_are_saved_beside_the_others(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    path.write_text('contact = "me"\nphone_host = "old"\n')
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    folder = "My music" if sys.platform == "win32" else 'My "music"'
    shown = api.save_settings(f"~/{folder}", "", True)
    assert shown["small"] and shown["phone_host"] == ""
    saved = settings.load({"MEGAM_CONFIG": str(path)})
    assert saved.contact == "me" and saved.phone_host is None
    assert saved.library_dir == tmp_path / "home" / folder


def test_the_theme_is_kept_and_an_unknown_one_ignored(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    assert api.save_settings("", "", False, False, "", "forest")["theme"] == "forest"
    assert settings.load({"MEGAM_CONFIG": str(path)}).theme == "forest"
    assert api.save_settings("", "", False, False, "", "neon")["theme"] == ""
    for theme in gui_api.THEMES:  # "cover" and "custom" are painted by the page itself
        assert theme in ("", "cover", "custom") or f"[data-theme={theme}]" in page()


def test_the_colours_of_the_custom_theme_are_kept_and_bad_ones_ignored(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    shown = api.save_look("#112233", "#AABBCC")
    assert shown["theme"] == "custom"
    assert shown["look"] == {"accent": "#112233", "accent2": "#AABBCC", "blur": 3, "veil": 70, "picture": ""}
    assert settings.load({"MEGAM_CONFIG": str(path)}).accent == "#112233"
    # the settings dialog keeps them
    assert api.save_settings("", "", False, False, "", "custom")["look"]["accent2"] == "#AABBCC"
    wrong = api.save_look("red", "url(x)", "much", 500)["look"]
    assert wrong == {"accent": "", "accent2": "", "blur": 3, "veil": 95, "picture": ""}


def test_favourites_and_the_column_are_off_until_chosen(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    assert not api.settings()["favourites"] and not api.settings()["side_column"]
    shown = api.save_settings("", "", False, False, "", "", True, True, True)
    assert shown["favourites"] and shown["side_column"]
    kept = settings.load({"MEGAM_CONFIG": str(path)})
    assert (kept.favourites, kept.side_column) == ("yes", "yes")


def test_light_or_dark_is_kept_and_anything_else_follows_the_computer(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    api.set_appearance("dark")
    assert api.settings()["appearance"] == "dark"
    assert settings.load({"MEGAM_CONFIG": str(path)}).appearance == "dark"
    api.set_appearance("neon")
    assert api.settings()["appearance"] == ""


def test_the_background_picture_is_kept_until_removed(tmp_path, make_audio, monkeypatch):
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "c.toml"))
    api = make(tmp_path, make_audio)
    picture = "data:image/jpeg;base64,/9j/2Q=="
    look = api.save_look("#112233", "#445566", 0, 40, picture)["look"]
    assert (look["picture"], look["blur"], look["veil"]) == (picture, 0, 40)
    assert (tmp_path / "m.background.jpg").read_bytes() == b"\xff\xd8\xff\xd9"
    assert api.save_look("#112233", "#445566")["look"]["picture"] == picture  # not sent: unchanged
    with pytest.raises(ValueError):
        api.save_look("#112233", "#445566", 3, 70, "file:///etc/passwd")
    assert api.settings()["look"]["picture"] == picture
    assert api.save_look("#112233", "#445566", 3, 70, "")["look"]["picture"] == ""
    assert not (tmp_path / "m.background.jpg").exists()


def test_the_page_is_self_contained():
    text = page()
    assert "/*CSS*/" not in text and "//JS" not in text and "<!--LOGO-->" not in text and "pywebviewready" in text


def video(title, channel, seconds=1):
    url = f"v:{title}:{channel}"
    return Candidate(url, title, channel, (SourceTrack(url, title, seconds),))


def fetch_two_songs(tmp_path, make_audio, videos):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))  # the playlist has only One
    api._make_source(None).videos = videos
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    return api, api.status()["items"][0]


@pytest.fixture
def undecided(monkeypatch):
    """Missing songs stay for the user, as when half the album is missing."""
    monkeypatch.setattr(gui_api.repair, "good_enough", lambda *a: [])
    monkeypatch.setattr(Api, "_give_up", lambda *a: None)


def test_a_likely_video_is_taken_without_asking(tmp_path, make_audio):
    _, item = fetch_two_songs(tmp_path, make_audio, [video("Something else", "A"), video("A - Two (live)", "A")])
    assert (item["state"], item["note"]) == ("done", "2 songs")


def test_a_song_youtube_does_not_have_is_left_out_without_asking(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Something else", "A")])
    assert (item["state"], item["note"]) == ("done", "1 song. Not on YouTube: Two")
    assert api.library()[0]["missing"] == 0
    song = api.songs(item["id"])[1]
    assert song["state"] == "unwanted" and [c["action"] for c in choices(tmp_path)] == ["skip"]
    api.videos(item["id"], song["id"])  # and can still be chosen by hand
    api.pick_video(item["id"], song["id"], 0)
    finish(api)
    assert [s["state"] for s in api.songs(item["id"])] == ["have", "have"]


def test_songs_are_not_given_up_when_the_search_fails_or_finds_nothing_at_all(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [])
    assert item["state"] == "partial"

    def offline(query):
        raise OSError("no network")

    api._make_source(None).search_videos = offline
    api.retry(item["id"])
    finish(api)
    assert api.status()["items"][0]["state"] == "partial" and len(missing_of(api, item["id"])) == 1


def test_songs_are_not_given_up_when_their_download_fails(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))
    source = api._make_source(None)
    source.videos, download = [video("Two", "A - Topic")], source.download

    def failing(track, *args):
        if track.title == "Two":
            raise OSError("not in your country")
        return download(track, *args)

    source.download = failing
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    item = api.status()["items"][0]
    assert item["state"] == "partial" and "not in your country" in item["note"]


def test_a_song_whose_playlist_download_failed_is_not_said_to_be_missing_from_youtube(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))
    source = api._make_source(None)
    source.candidates = [Candidate("p", "B", tracks=(SourceTrack("1", "One", 1), SourceTrack("2", "Two", 1)))]
    source.videos, download = [video("Something else", "A")], source.download

    def failing(track, *args):
        if track.title == "Two":
            raise OSError("403")
        return download(track, *args)

    source.download = failing
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    item = api.status()["items"][0]
    assert item["state"] == "partial" and [s["title"] for s in missing_of(api, item["id"])] == ["Two"]


def test_half_a_search_is_no_proof_that_a_song_is_missing(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))
    asked = []

    def search(query):
        asked.append(query)
        if len(asked) > 1:
            raise OSError("no network")
        return [video("Something else", "A")]

    api._make_source(None).search_videos = search
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert len(asked) == 2 and api.status()["items"][0]["state"] == "partial"


def test_an_album_missing_more_than_half_is_for_the_user_to_decide(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two", "Three"))
    api._make_source(None).videos = [video("Something else", "A")]
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    item = api.status()["items"][0]
    assert item["state"] == "partial" and len(missing_of(api, item["id"])) >= 2


def test_a_song_the_playlist_lacks_is_found_on_its_own(tmp_path, make_audio):
    _, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "A - Topic")])
    assert (item["state"], item["note"]) == ("done", "2 songs")
    assert len(list((tmp_path / "music").rglob("*.m4a"))) == 2


def test_an_unsure_video_is_left_for_the_user_to_pick(tmp_path, make_audio, undecided):
    # no sign that it is this artist playing
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "somebody abroad", 6)])  # 5 seconds off
    assert item["state"] == "partial"
    (song,) = missing_of(api, item["id"])
    assert api.videos(item["id"], song["id"])[0]["channel"] == "somebody abroad"
    api.pick_video(item["id"], song["id"], 0)
    finish(api)
    assert api.status()["items"][0]["state"] == "done"
    assert sorted(p.name for p in (tmp_path / "music").rglob("*.m4a")) == ["01 - One.m4a", "02 - Two.m4a"]


def test_a_playlist_with_most_of_the_album_is_taken_and_completed(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two", "Three", "Four"))
    source = api._make_source(None)
    source.candidates = [
        Candidate("p", "B", tracks=tuple(SourceTrack(t, t, 1) for t in ("One", "Two", "Three")))
    ]
    source.videos = [video("Four", "A")]
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    item = api.status()["items"][0]
    assert (item["state"], item["note"]) == ("done", "4 songs")


def reopen(api):
    """The window closed and opened again."""
    return Api(api._config, api._make_metadata, api._make_source, api._make_cover,
               notify=api._notify)


def test_an_unfinished_download_resumes_when_the_window_reopens(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api._start_worker = lambda: None  # closed before anything happened
    api.download([0], False)
    again = reopen(api)
    finish(again)
    (item,) = again.status()["items"]
    assert (item["title"], item["state"]) == ("B [Deluxe]", "done")
    assert reopen(again).status()["items"] == []  # finished ones are not kept


def test_missing_songs_can_still_be_fixed_after_reopening(tmp_path, make_audio, undecided):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "somebody abroad", 6)])  # 5 seconds off
    again = reopen(api)
    assert again.status()["items"][0]["note"] == item["note"]
    (song,) = missing_of(again, item["id"])
    assert again.videos(item["id"], song["id"])
    again.pick_video(item["id"], song["id"], 0)
    finish(again)
    assert again.status()["items"][0]["state"] == "done"


def test_a_damaged_queue_file_is_ignored(tmp_path, make_audio):
    (tmp_path / "m.queue.json").write_text("{not json")
    assert make(tmp_path, make_audio).status()["items"] == []


def test_a_notification_says_when_the_queue_is_done(tmp_path, make_audio):
    told = []
    api = make(tmp_path, make_audio, told=told)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert told == ["1 album ready"]


def test_playlists_without_the_songs_are_not_offered(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))
    source = api._make_source(None)
    source.candidates = [Candidate("p", "B", tracks=(SourceTrack("x", "Something else", 99),))]
    source.videos = [video("One", "A - Topic"), video("Two", "A - Topic")]
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert api.status()["items"][0]["state"] in ("done", "partial")


def test_an_album_with_no_song_found_can_still_be_fixed_by_hand(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))
    api._make_source(None).candidates = []
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    item = api.status()["items"][0]
    assert item["state"] == "partial" and len(missing_of(api, item["id"])) == 2


def test_the_closest_video_is_taken_without_asking(tmp_path, make_audio):
    remastered = Candidate(
        "r", "A - Two (2011 Remaster)", "x", (SourceTrack("r", "A - Two (2011 Remaster)", 9),)
    )  # not the exact length
    _, item = fetch_two_songs(tmp_path, make_audio, [remastered])
    assert (item["state"], item["note"]) == ("done", "2 songs")


def test_discover_opens_like_a_search(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._make_metadata = lambda c: FakeMetadata(albums=[ALBUM], popular=[ARTIST])
    assert api.discover() == [{"name": "A", "note": "Popular now", "picture": ""}]
    assert api.albums(0)[0]["title"] == ALBUM.title



def test_more_like_an_artist_keeps_the_search_behind_it_working(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    like = [Artist("C", disambiguation="Deezer, 9 fans"), Artist("A", mbid="a")]
    api._make_metadata = lambda c: FakeMetadata([ARTIST], [ALBUM], [Track("One", 1, duration=1)], related={"A": like})
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)  # now A is in the library
    assert api.similar(0) == [
        {"name": "C", "note": "Deezer, 9 fans", "picture": "", "index": 1},
        {"name": "A", "note": "✓ In your library", "picture": "", "index": 2},
    ]
    assert api.albums(0)[0]["title"] == ALBUM.title  # back on the search, A is still A
    assert api._artists[1].name == "C"


class Process:
    """Stands in for the sound: runs until killed or `over` is set."""

    def __init__(self, path, start=0, volume=1):
        self.name, self.start, self.volume = path.name, start, volume
        self.over, self.failed, self.signals = False, False, []

    def poll(self):
        return int(self.failed) if self.over else None

    def kill(self):
        self.over = True

    def send_signal(self, number):
        self.signals.append(number)


def test_an_album_shows_its_songs_and_plays_them(tmp_path, make_audio, monkeypatch):
    for name, number in (("SIGSTOP", 19), ("SIGCONT", 18)):  # Windows has neither
        monkeypatch.setattr(signal, name, getattr(signal, name, number), raising=False)
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "A - Topic")])
    first, second = (s["id"] for s in api.songs(item["id"]))
    played = []
    api._start_player = lambda *a: played.append(Process(*a)) or played[-1]
    api.play(first)
    assert api.status()["playing"] == first and api.status()["player"]["title"] == "One"
    assert api.status()["player"]["album"] == api.playlist()["album"]
    api.play(first)  # again: pause
    assert api.status()["player"]["paused"] and played[0].signals == [signal.SIGSTOP]
    api.pause()
    assert not api.status()["player"]["paused"]
    played[0].over = True  # the song ends
    assert api.status()["playing"] == second and played[1].name == "02 - Two.m4a"
    api.skip(1)  # after the last, the first again
    assert api.status()["playing"] == first
    api.skip(-1)
    assert api.status()["playing"] == second
    played[-1].over = True  # so does a song that ends
    assert api.status()["playing"] == first
    listed = api.playlist()
    assert listed["album"] and [s["id"] for s in listed["songs"]] == [first, second]
    api._songs[0] = (*api._songs[0][:3], 100, api._songs[0][4])  # long enough to jump in
    api.seek(0.5)
    assert played[-1].start == 50 and api.status()["player"]["elapsed"] == 50
    api.pause()
    api.seek(0.2)  # paused stays paused
    assert played[-1].start == 20 and api.status()["player"]["paused"]
    api.stop()
    assert api.status()["player"] is None and all(p.over for p in played)


def playing_two_songs(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "A - Topic")])
    first, second = (s["id"] for s in api.songs(item["id"]))
    played = []
    api._start_player = lambda *a: played.append(Process(*a)) or played[-1]
    api.play(first)
    return api, played, first, second


def test_a_song_whose_file_has_left_for_the_phone_plays_on(tmp_path, make_audio):
    """On the Mac the volume and another point take a new player, which needs the file."""
    api, played, first, _ = playing_two_songs(tmp_path, make_audio)
    api._songs[0] = (*api._songs[0][:3], 100, api._songs[0][4])
    api._since -= 20
    api._songs[0][4].unlink()
    api.set_volume(50)
    api.seek(0.5)
    assert len(played) == 1 and not played[0].over
    assert api.status()["playing"] == first and api.status()["player"]["elapsed"] == 20
    api.skip(1)
    assert played[-1].volume == 0.5  # the next one takes it


def test_songs_are_back_with_the_music_folder_they_are_in(tmp_path, make_audio, monkeypatch):
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "config.toml"))
    api = make(tmp_path, make_audio)
    second = replace(ALBUM, title="Another", mbid="another", ref="another")
    api._make_metadata = lambda c: FakeMetadata([ARTIST], [ALBUM, second], [Track("One", 1, duration=1)])
    api.artists("A")
    index = {row["title"]: row["index"] for row in api.albums(0)}
    music, other = tmp_path / "music", tmp_path / "other"
    other.mkdir()

    def here():
        return [row["album"] for row in api.library() if row["computer"]]

    api.download([index[ALBUM.title]], False)
    finish(api)
    api.save_settings(str(other), "", False)
    assert here() == []
    api.download([index["Another"]], False)  # which looks at what is in this folder
    finish(api)
    assert here() == ["Another"]
    api.save_settings(str(music), "", False)
    assert here() == [ALBUM.title]
    api.save_settings(str(other), "", False)
    assert here() == ["Another"]


def test_songs_of_no_known_album_are_told_apart(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    assert api.strays() == {"songs": 0, "folders": []}
    folder = api._config.library_dir / "Future" / "Pluto"
    folder.mkdir(parents=True)
    with Store(api._config.db_path) as store:
        for name in ("1.m4a", "2.m4a", "gone.m4a"):
            store.add_file("mac", f"Future/Pluto/{name}", size=1)
            if name != "gone.m4a":
                (folder / name).write_bytes(b"x")
        (folder / "old.m4a").write_bytes(b"x")  # the phone has the same video, under another record
        store.add_file("mac", "Future/Pluto/old.m4a", size=1, source_url="https://y/1")
        store.add_file("phone", "/Pluto.m4a", size=2, source_url="https://y/1")
    assert api.strays() == {"songs": 2, "folders": ["Future/Pluto"]}


def test_the_mode_button_repeats_all_or_one_or_shuffles(tmp_path, make_audio):
    api, played, first, second = playing_two_songs(tmp_path, make_audio)
    assert api.status()["player"]["mode"] == "all"

    api.change_mode()
    assert api.status()["player"]["mode"] == "one"
    played[-1].over = True
    assert api.status()["playing"] == first
    api.skip(1)  # asked for, the next one still comes
    assert api.status()["playing"] == second

    api.change_mode()
    assert api.status()["player"]["mode"] == "shuffle"
    heard = []
    for _ in range(6):
        played[-1].over = True
        heard.append(api.status()["playing"])
    assert heard == [first, second] * 3  # two songs: never the same twice in a row
    api.change_mode()
    assert api.status()["player"]["mode"] == "all"


def test_songs_that_will_not_play_are_not_tried_for_ever(tmp_path, make_audio):
    api, played, _, _ = playing_two_songs(tmp_path, make_audio)
    for _ in range(2):
        played[-1].over = played[-1].failed = True
        api.status()
    assert api.status()["player"] is None and len(played) == 2


def test_the_volume_and_the_mode_are_remembered(tmp_path, make_audio):
    api, played, _, _ = playing_two_songs(tmp_path, make_audio)
    api.change_mode()
    api.set_volume(40, False)  # still moving: the Mac's player is left alone
    assert len(played) == 1
    api.set_volume(30)  # let go: it starts again from there, at that volume
    assert len(played) == 2 and played[-1].volume == 0.3
    api.pause()
    api.set_volume(250)
    assert api.status()["player"]["volume"] == 100 and api.status()["player"]["paused"]
    api.set_volume(20)

    again = Api(api._config)
    assert (again._mode, again._volume) == ("one", 20)


def test_the_last_song_comes_back_paused_where_it_was(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    api, played, first, second = playing_two_songs(tmp_path, make_audio)
    api.skip(1)
    api._songs[1] = (*api._songs[1][:3], 100, api._songs[1][4])
    api.seek(0.4)
    api.quit_player()  # the window closes
    assert played[-1].over

    def opened():
        again = Api(api._config)
        again._start_player = lambda *a: played.append(Process(*a)) or played[-1]
        return again

    again, sounded = opened(), len(played)
    state = again.status()
    assert state["playing"] == second and state["player"]["paused"] and state["player"]["elapsed"] == 40
    assert len(played) == sounded  # nothing sounds until asked
    again.pause()
    assert played[-1].start == pytest.approx(40, abs=2) and not again.status()["player"]["paused"]
    again.skip(1)
    assert again.status()["playing"] == first

    again.stop()  # the cross: that song is forgotten, another one is ready next time
    assert again.status()["player"] is None
    assert opened().status()["player"]["elapsed"] == 0


def test_closing_the_window_does_not_wait_for_a_busy_bar(tmp_path, make_audio):
    """On Windows the busy bar may itself be waiting for the window."""
    api, _, _, second = playing_two_songs(tmp_path, make_audio)
    held, let_go = threading.Event(), threading.Event()

    def busy():
        with api._player_lock:
            held.set()
            let_go.wait(10)

    threading.Thread(target=busy, daemon=True).start()
    held.wait(5)
    closing = threading.Thread(target=api.note_player, daemon=True)
    closing.start()
    closing.join(2)
    stuck = closing.is_alive()
    let_go.set()
    assert not stuck
    api.skip(1)
    api._player_file.unlink()
    api.note_player()  # with nothing in the way, the song is kept
    assert json.loads(api._player_file.read_text(encoding="utf-8"))["last"]["track"] == second


def test_with_no_last_song_one_by_chance_is_ready(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    api, _, first, second = playing_two_songs(tmp_path, make_audio)
    api.stop()
    state = Api(api._config).status()
    assert state["playing"] in (first, second) and state["player"]["paused"] and state["player"]["elapsed"] == 0

    api.play(first)
    api.quit_player()
    api._songs[0][4].unlink()  # the last one is gone meanwhile
    assert Api(api._config).status()["playing"] == second
    api._songs[1][4].unlink()  # and no music at all
    assert Api(api._config).status()["player"] is None


def test_favourite_songs_and_albums_are_kept_and_play_as_a_list(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    api, played, first, second = playing_two_songs(tmp_path, make_audio)
    api._config = replace(api._config, favourites="yes")
    assert api.favourite_songs() == [] and not api.status()["player"]["liked"]
    api.like_song(first)
    api.like_song(second)
    assert [s["id"] for s in api.favourite_songs()] == [second, first]  # the last liked first
    assert api.status()["player"]["liked"] and all(s["liked"] for s in api.playlist()["songs"])

    api.play(first, True)  # playing already: it goes on, and the favourites follow it
    assert len(played) == 1 and api.status()["player"]["favourites"] and not api.status()["player"]["paused"]
    assert [s["id"] for s in api.playlist()["songs"]] == [second, first]
    assert api.status()["player"]["album"] != api.playlist()["album"] == "Favourites"  # its own album, for the cover
    api.skip(1)
    assert api.status()["playing"] == second

    row = api.library()[0]
    assert not row["liked"] and api.like_album(row["artist"], row["album"])
    api.quit_player()
    again = Api(api._config)  # the window opens again
    again._start_player = lambda *a: Process(*a)
    assert again.library()[0]["liked"] and again.status()["player"]["favourites"]
    off = Api(replace(api._config, favourites="no"))  # turned off: nothing shows, nothing is lost
    assert not off.library()[0]["liked"] and not off.status()["player"]["favourites"]
    assert [s["id"] for s in again.favourite_songs()] == [second, first]
    again.like_song(second)
    assert not again.like_album(row["artist"], row["album"]) and not again.library()[0]["liked"]
    api._songs[1][4].unlink()  # gone from the computer: not listed
    assert again.favourite_songs() == []


def test_the_column_chosen_in_the_play_bar_is_kept(tmp_path, make_audio, monkeypatch):
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "config.toml"))
    api = make(tmp_path, make_audio)
    api.set_side_column(True)
    assert api.settings()["side_column"] and settings.load().side_column == "yes"
    api.set_side_column(False)
    assert not api.settings()["side_column"] and settings.load().side_column == "no"


def test_playlists_keep_their_order_and_play_as_a_list(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    api, played, first, second = playing_two_songs(tmp_path, make_audio)
    api._config = replace(api._config, playlists="yes")
    assert api.create_playlist("  ") is None and api.playlists() == []
    road = api.create_playlist(" Road ", [second])
    calm = api.create_playlist("Calm")
    assert api.add_to_playlist(road, [first, second, first]) == 1  # no song twice
    assert [s["id"] for s in api.playlist_songs(road)] == [second, first]
    assert [(p["name"], p["count"]) for p in api.playlists()] == [("Road", 2), ("Calm", 0)]
    assert [p["colour"] for p in api.playlists()] == [0, 1]

    api.play(first, False, road)  # playing already: it goes on, and the playlist follows it
    assert len(played) == 1 and api.status()["player"]["playlist"] == road and not api.status()["player"]["paused"]
    shown = api.playlist()
    assert shown["album"] == "Road" and shown["mixed"] and [s["id"] for s in shown["songs"]] == [second, first]
    api.move_in_playlist(road, first, second)  # the list playing follows the new order
    assert [s["id"] for s in api.playlist()["songs"]] == [first, second] and len(played) == 1
    api.skip(1)
    assert api.status()["playing"] == second
    api.move_in_playlist(road, first)  # to the end
    api.remove_from_playlist(road, second)  # the song playing goes on
    assert [s["id"] for s in api.playlist_songs(road)] == [first] and api.status()["playing"] == second
    api.add_to_playlist(road, [second])

    api.rename_playlist(road, "Trip")
    api.rename_playlist(calm, " ")
    api.quit_player()
    again = Api(api._config)  # the window opens again
    again._start_player = lambda *a: Process(*a)
    assert [p["name"] for p in again.playlists()] == ["Trip", "Calm"]
    assert again.status()["player"]["playlist"] == road and again.playlist()["album"] == "Trip"
    off = Api(replace(api._config, playlists="no"))  # turned off: its album plays, nothing is lost
    assert off.status()["player"]["playlist"] is None

    again.delete_playlist(road)
    assert again.status()["player"]["playlist"] is None and again.playlist()["album"] == "Trip"
    assert [p["name"] for p in again.playlists()] == ["Calm"]
    assert api._songs[0][4].is_file()  # only the list went
    again.add_to_playlist(calm, [first, second])
    api._songs[[s[0] for s in api._songs].index(first)][4].unlink()  # gone from the computer: not listed
    assert [s["id"] for s in Api(api._config).playlist_songs(calm)] == [second]


def sound(path, tone, silence):
    """A file with `tone` seconds of sound and `silence` seconds of nothing after it."""
    source = f"sine=frequency=440:duration={tone}" if tone else "anullsrc"
    command = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", source, "-af", f"apad=pad_dur={silence}"]
    subprocess.run([*command, "-t", str(tone + silence), path], check=True)
    return path


def test_only_a_long_silence_at_the_end_is_found(tmp_path, make_audio):
    make_audio("needs-ffmpeg.m4a")
    assert 3.5 < gui_api._sound_end(sound(tmp_path / "tail.m4a", 3, 5)) < 4.5  # a second after the sound
    assert 63.5 < gui_api._sound_end(sound(tmp_path / "long.m4a", 63, 5)) < 64.5  # only the end is read
    assert gui_api._sound_end(sound(tmp_path / "short.m4a", 3, 1)) is None
    assert gui_api._sound_end(sound(tmp_path / "silent.m4a", 0, 5)) is None


def test_looking_for_the_silence_opens_no_console(tmp_path, make_audio, monkeypatch):
    path, seen = make_audio("a.m4a"), {}
    monkeypatch.setattr(gui_api.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)  # Windows only
    monkeypatch.setattr(gui_api.subprocess, "run", lambda *a, **k: seen.update(k) or SimpleNamespace(stderr=""))
    gui_api._sound_end(path)
    assert seen["creationflags"] == 0x08000000


def test_the_next_song_does_not_wait_for_a_silent_end(tmp_path, make_audio):
    api, played, first, second = playing_two_songs(tmp_path, make_audio)
    sound(api._songs[0][4], 3, 5)
    api.play(second)
    api.play(first)  # the file is read as the song starts
    assert api.status()["playing"] == first
    api.pause()
    api._since -= 6
    api._paused_at -= 6  # paused in the silence, it stays there
    assert api.status()["playing"] == first
    api._quiet_from, api._paused_at = 4, None
    assert api.status()["playing"] == second


def test_the_length_of_a_song_is_the_one_of_its_file(tmp_path, make_audio):
    api, _, first, _ = playing_two_songs(tmp_path, make_audio)
    sound(api._songs[0][4], 3, 0)  # the catalogue said 1 second
    api.stop()
    api.play(first)
    assert 2.5 < api.status()["player"]["seconds"] < 3.5


def test_a_song_with_no_recorded_length_still_has_a_progress_line(tmp_path, make_audio):
    """`scan` and `import` record no length, so it comes from the file."""
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "A - Topic")])
    with closing(sqlite3.connect(tmp_path / "m.db")) as db, db:
        db.execute("UPDATE track SET duration = NULL")
    played = []
    api._start_player = lambda *a: played.append(Process(*a)) or played[-1]
    api.play(api.songs(item["id"])[0]["id"])
    assert api.status()["player"]["seconds"] > 0
    api.seek(0.5)
    assert played[-1].start > 0


def test_the_cover_of_a_song_outlives_the_file(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._make_cover = lambda c: FakeCover(b"\x89PNG-sleeve")
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    (row,) = api.library()
    shown = api.cover(row["artist"], row["album"])
    assert shown.startswith("data:image/png;base64,")
    (file,) = (tmp_path / "music").rglob("*.m4a")
    file.unlink()  # moved to the phone
    assert api.cover(row["artist"], row["album"]) == shown
    assert api.cover("A", "Nothing") == ""


def test_albums_without_a_picture_of_their_own_get_it_from_the_internet(tmp_path, make_audio, monkeypatch):
    api, asked, own = make(tmp_path, make_audio), [], {}
    picture = lambda text: b"\xff\xd8\xff" + text.encode()

    def found(artist, album):
        asked.append(album)
        return None if album == "Lost" else picture(album)

    monkeypatch.setattr(gui_api, "album_cover", found)
    api.library = lambda: [{"artist": "A", "album": name} for name in ("Own", "One", "Two", "None", "Lost")]

    def has(album, text):
        place, _ = api._own_cover("A", album)
        gui_api._write_bytes(place, picture(text))

    has("Own", "its own")
    has("One", "photo")  # of the artist, say, when nothing better was found
    has("Two", "photo")
    shown = lambda album: api.cover("A", album)
    assert shown("One") == gui_api._picture_url(picture("photo"))
    api._look_for_covers(0)
    assert asked == ["One", "Two", "None", "Lost"]
    assert shown("Own") == gui_api._picture_url(picture("its own")) and shown("Lost") == ""
    assert [shown(a) for a in ("One", "Two", "None")] == [gui_api._picture_url(picture(a)) for a in ("One", "Two", "None")]
    api._look_for_covers(0)
    assert asked[4:] == ["Lost"]  # only what was not found
    has("One", "put there by hand")
    assert shown("One") == gui_api._picture_url(picture("put there by hand"))


def test_the_photo_of_an_artist_is_asked_once_and_kept(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    asked = []

    def photo(name):
        asked.append(name)
        if name == "Offline":
            raise OSError("no network")
        return b"\x89PNG-face" if name == "A" else b""

    api._photo = photo
    assert api.artist_picture("A") == api.artist_picture("a")
    assert api.artist_picture("A").startswith("data:image/png;base64,")
    assert api.artist_picture("Nobody") == api.artist_picture("Nobody") == ""
    assert api.artist_picture("Offline") == api.artist_picture("Offline") == ""
    assert asked == ["A", "Nobody", "Offline", "Offline"]


def test_starting_in_the_middle_plays_a_cut_of_the_song(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(gui_api.tempfile, "tempdir", str(tmp_path))  # not the file a real window may be playing
    song = make_audio("song.m4a")
    cut = gui_api._from(song, 0.1)
    assert cut != song and cut.stat().st_size > 0 and song.exists()


def test_a_broken_downloader_says_why_and_everything_can_be_tried_again(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    source = api._make_source(None)
    good = source.download

    def broken(track, folder, cancelled):
        raise RuntimeError("ERROR: HTTP Error 403: Forbidden")

    source.download = broken
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    item = api.status()["items"][0]
    assert item["state"] == "partial" and "HTTP Error 403" in item["note"]
    source.download = good
    api.retry_all()
    finish(api)
    assert api.status()["items"][0]["state"] == "done"


def test_updating_the_downloader_reports_the_versions(tmp_path, make_audio):
    lock = tmp_path / "uv.lock"
    lock.write_text('name = "yt-dlp"\nversion = "1.0"\n')
    ran = []

    def run(command, **_):
        ran.append(command[1:])
        lock.write_text('name = "yt-dlp"\nversion = "2.0"\n')

    api = make(tmp_path, make_audio)
    api._project, api._run = tmp_path, run
    assert "1.0 to 2.0" in api.update_downloader()
    assert ran == [["lock", "--upgrade-package", "yt-dlp"], ["sync"]]


def test_asking_again_never_lists_an_album_twice(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api.download([0], True)
    finish(api)
    assert len(api.status()["items"]) == 1


def test_the_queue_waits_when_youtube_blocks_and_carries_on(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    source = api._make_source(None)
    good, calls = source.download, []

    def blocked_once(track, folder, cancelled):
        calls.append(1)
        if len(calls) == 1:
            raise SourceBlocked("HTTP Error 429")
        return good(track, folder, cancelled)

    source.download = blocked_once
    api._pause = 30  # not waited for: "resume" cuts it short
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    for _ in range(500):
        if api.status()["blocked"]:
            break
        time.sleep(0.01)
    assert api.status()["blocked"] and api.status()["items"][0]["state"] == "waiting"
    api.resume()
    finish(api)
    assert api.status()["items"][0]["state"] == "done" and not api.status()["blocked"]


def test_the_header_says_whether_the_phone_is_there(tmp_path, make_audio, vlc):
    assert make(tmp_path, make_audio).phone_online() is None  # no phone set up
    assert make(tmp_path, make_audio, vlc).phone_online() is True


def downloaded_one(tmp_path, make_audio):
    """An album of one song, then the window reopened: only the Library knows it."""
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    again = reopen(api)
    ident = again.open_album("a", "b [deluxe]")
    (song,) = again.songs(ident)
    (old,) = (tmp_path / "music").rglob("*.m4a")
    again._make_source(None).videos = [video("One", "Other upload")]
    assert again.videos(ident, song["id"])
    return again, ident, song, old


def test_a_wrong_song_is_replaced_from_the_library(tmp_path, make_audio):
    api, ident, song, old = downloaded_one(tmp_path, make_audio)
    api.pick_video(ident, song["id"], 0)
    finish(api)
    (new,) = (tmp_path / "music").rglob("*.m4a")
    assert new != old and api.status()["items"][0]["state"] == "done"
    assert api.status()["items"][0]["note"] == "Replaced One"
    assert [s["state"] for s in api.songs(ident)] == ["have"]


def test_a_wrong_song_that_is_in_use_counts_no_more_once_replaced(tmp_path, make_audio, monkeypatch):
    api, ident, song, old = downloaded_one(tmp_path, make_audio)
    unlink = Path.unlink

    def held(path, *args, **kwargs):  # open in another program, on Windows
        if path == old:
            raise PermissionError("used by another process")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", held)
    api.pick_video(ident, song["id"], 0)
    finish(api)
    assert api.status()["items"][0]["note"] == "Replaced One"
    api.library()  # looks at what is on the disk
    with Store(tmp_path / "m.db") as store:
        (new,) = [f for f in store.files("mac") if f.track_id]
        assert tmp_path / "music" / new.path != old
        assert store._db.execute("SELECT error FROM job ORDER BY id DESC").fetchone()[0] is None


def test_a_replaced_song_that_was_in_use_never_comes_back_as_the_right_one(tmp_path, make_audio, monkeypatch):
    api, ident, song, old = downloaded_one(tmp_path, make_audio)
    unlink = Path.unlink
    monkeypatch.setattr(Path, "unlink", lambda path, **options: (_ for _ in ()).throw(PermissionError()) if path == old else unlink(path, **options))
    api.pick_video(ident, song["id"], 0)
    finish(api)
    (new,) = [p for p in (tmp_path / "music").rglob("*.m4a") if p != old]
    (row,) = [r for r in api.library() if r["computer"]]
    assert api.remove_files([[row["artist"], row["album"]]]) == 1
    assert not any(r["computer"] for r in api.library())  # the wrong one does not take its place
    api.undo_remove_files()
    assert new.is_file() and [s["state"] for s in api.songs(ident)] == ["have"]
    assert api.strays()["songs"] == 1 and old.is_file()  # it is said to be there, for nobody else knows


def test_the_old_song_stays_if_the_new_one_fails(tmp_path, make_audio):
    api, ident, song, old = downloaded_one(tmp_path, make_audio)

    def broken(*args):
        raise OSError("no network")

    api._make_source(None).download = broken
    api.pick_video(ident, song["id"], 0)
    finish(api)
    assert old.is_file()
    assert "old file is kept" in api.status()["items"][0]["note"]


def test_albums_shown_earlier_can_still_be_downloaded(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    first, second = Artist("A"), Artist("Z")
    catalogue = FakeMetadata([first, second], [], [Track("One", 1, duration=1)])
    catalogue.albums = lambda artist: [replace(ALBUM, artist=artist, title=f"By {artist.name}", mbid=artist.name)]
    api._make_metadata = lambda config: catalogue
    api.artists("A")
    a, z = api.albums(0)[0], api.albums(1)[0]  # A's albums, then on to Z's, then back
    api._start_worker = lambda: None
    api.download([a["index"]], True)
    assert [i["title"] for i in api.status()["items"]] == ["By A"]
    assert a["index"] != z["index"]


def test_copying_back_runs_in_the_background_and_says_where_to(tmp_path, make_audio, vlc):
    api = make(tmp_path, make_audio, vlc)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    pairs = [["A", "B [Deluxe]"]]
    api.to_phone(pairs, False)
    finish(api)
    assert api.status()["copy"]["to"] == "phone" and api.library()[0]["computer"] == 0
    assert api.to_computer(pairs) is None
    finish(api)
    copy = api.status()["copy"]
    assert (copy["to"], copy["result"]) == ("computer", {"copied": 1, "failed": []})
    assert api.library()[0]["computer"] == 1


def test_a_search_does_not_undo_stopping_a_copy(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.cancel()
    api.artists("A")
    assert api._cancel.is_set()


def test_a_copy_tells_which_album_of_how_many_it_is_on(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    seen = []

    def one(store, device, artist, album, progress):
        progress(1, 3)
        seen.append(dict(api._copy_status))
        return phone.CopyReport()

    api._make_device = lambda config: None
    api._ahead = [["A", "B"], ["A", "C"]]
    api._copy(one)
    assert [(s["text"], s["album"], s["albums"], s["done"], s["total"]) for s in seen] == [
        ("A - B", 1, 2, 1, 3), ("A - C", 2, 2, 1, 3)]


@pytest.mark.parametrize("setting, on_computer", [("no", 1), ("yes", 0)])
def test_a_finished_album_goes_to_the_phone_only_if_asked(tmp_path, make_audio, vlc, setting, on_computer):
    api = make(tmp_path, make_audio, vlc)
    api._config = replace(api._config, auto_copy=setting)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert len(vlc.files) == 1 - on_computer
    assert len(list((tmp_path / "music").rglob("*.m4a"))) == on_computer


def test_the_count_moves_song_by_song(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two", "Three"))
    source = api._make_source(None)
    source.candidates = [
        Candidate("p", "B [full]", tracks=tuple(SourceTrack(f"u{n}", t, 1) for n, t in enumerate(("One", "Two", "Three"))))
    ]
    seen, download = [], source.download
    source.download = lambda *a: seen.append(api.status()["items"][0]["done"]) or download(*a)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert seen == [0, 1, 2]
    assert api.status()["items"][0]["done"] == 3


def test_the_count_includes_the_songs_already_had(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [])  # One is had, Two is not found
    source = api._make_source(None)
    source.candidates = [Candidate("p", "B [full]", tracks=(SourceTrack("u1", "One", 1), SourceTrack("u2", "Two", 1)))]
    seen, download = [], source.download
    source.download = lambda *a: seen.append(api.status()["items"][0]["done"]) or download(*a)
    api.retry(item["id"])
    finish(api)
    assert seen == [1]
    shown = api.status()["items"][0]
    assert (shown["done"], shown["total"], shown["state"]) == (2, 2, "done")


def test_a_phone_lost_half_way_does_not_hide_what_was_copied(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._make_device = lambda config: None
    tried = []

    def one(store, device, artist, album, progress):
        tried.append(album)
        if album == "C":
            raise OSError("phone gone")
        return phone.CopyReport(verified=["x", "y"])

    api._ahead = [["A", "B"], ["A", "C"], ["A", "D"]]
    result = api._copy(one)
    assert result == {"copied": 2, "failed": ["phone gone"]} and tried == ["B", "C"]


def test_a_song_taken_off_the_queue_can_be_picked_again(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "x", 1)])
    api._queue.clear()
    ident = api.open_album("A", "B [Deluxe]")
    song = api.songs(ident)[0]
    api._make_source(None).videos = [video("One", "x", 1)]
    start, api._start_worker = api._start_worker, lambda: None
    api.videos(ident, song["id"])
    api.pick_video(ident, song["id"], 0)
    api.remove(ident)
    api.remove(ident)  # a second click
    api._start_worker = start
    api.pick_video(ident, song["id"], 0)
    finish(api)
    assert [(i["state"], i["total"]) for i in api.status()["items"]] == [("done", 1)]


def copies(api, broken=()):
    """Let `api` copy without a phone; albums in `broken` find it gone."""
    done = []

    def upload(store, device, library, artist, album, keep, **_):
        if album in broken:
            raise OSError("phone gone")
        done.append((album, keep))
        return phone.CopyReport(verified=[album])

    api._make_device = lambda config: FakeDevice()
    return done, upload


def test_a_copy_cut_short_can_be_continued_after_reopening(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    done, upload = copies(api, broken={"Two"})
    monkeypatch.setattr(phone, "upload", upload)
    api.to_phone([["A", "One"], ["A", "Two"], ["A", "Three"]], False)
    finish(api)
    assert api.status()["copy"]["left"] == 2
    again = reopen(api)
    assert (again.status()["copy"]["left"], again.status()["copy"]["to"]) == (2, "phone")
    done, upload = copies(again)
    monkeypatch.setattr(phone, "upload", upload)
    again.resume_copy()
    finish(again)
    assert done == [("Two", False), ("Three", False)]  # what was asked: not to keep them
    assert again.status()["copy"]["left"] == 0 and reopen(again).status()["copy"]["left"] == 0


def test_a_stopped_or_dismissed_copy_is_not_offered_again(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    _, upload = copies(api, broken={"One"})
    monkeypatch.setattr(phone, "upload", upload)
    api.to_phone([["A", "One"]], True)
    finish(api)
    assert api.status()["copy"]["left"] == 1
    api.forget_copy()
    assert reopen(api).status()["copy"]["left"] == 0

    def stopped(*args, **_):
        api.cancel()
        return phone.CopyReport()

    monkeypatch.setattr(phone, "upload", stopped)
    api.to_phone([["A", "One"], ["A", "Two"]], True)
    finish(api)
    assert api.status()["copy"]["left"] == 0


def test_an_album_the_phone_left_in_the_middle_of_is_continued_too(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._make_device = lambda config: SimpleNamespace(is_online=lambda: False)
    tried = []

    def one(store, device, artist, album, progress):
        tried.append(album)
        return phone.CopyReport(verified=["x"], kept=[("y", "timed out")])

    api._phone_busy.acquire()
    api._run_copy("phone", [["A", "One"], ["A", "Two"]], True, one)
    assert tried == ["One"] and api.status()["copy"]["left"] == 2
    assert api.status()["copy"]["result"] == {
        "copied": 1, "failed": ["Phone not reachable: open VLC and turn on WiFi Sharing"]}  # not song by song


def test_an_automatic_copy_does_not_forget_the_unfinished_one(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    done, upload = copies(api)
    monkeypatch.setattr(phone, "upload", upload)
    api._remember("phone", [["A", "Old"]], False)
    api.to_phone([["A", "New"]], False)
    finish(api)
    assert done == [("New", False)] and api.status()["copy"]["left"] == 1


def test_the_missing_songs_of_a_library_album_are_found_together(tmp_path, make_audio):
    api, _ = fetch_two_songs(tmp_path, make_audio, [])
    assert api.library()[0]["missing"] == 1
    api._queue.clear()
    ident = api.open_album("A", "B [Deluxe]")
    source = api._make_source(None)
    source.videos = [video("Two", "A - Topic")]
    start, api._start_worker = api._start_worker, lambda: None
    api.find_missing(ident)
    again = reopen(api)  # closed before it began
    finish(again)
    assert [s["state"] for s in again.songs(again.open_album("A", "B [Deluxe]"))] == ["have", "have"]
    assert again.library()[0]["missing"] == 0


def test_a_picked_song_survives_closing_the_window(tmp_path, make_audio, undecided):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Two", "somebody abroad", 6)])
    (song,) = missing_of(api, item["id"])
    api.videos(item["id"], song["id"])
    api._start_worker = lambda: None
    api.pick_video(item["id"], song["id"], 0)
    again = reopen(api)
    finish(again)
    assert again.library()[0]["missing"] == 0


def test_trying_again_leaves_alone_the_songs_already_on_the_phone(tmp_path, make_audio, vlc):
    api = make(tmp_path, make_audio, vlc, tracks=("One", "Two"))
    api._make_source(None).videos = []
    api.artists("A")
    api.albums(0)
    api.download([0], True)
    finish(api)
    (item,) = api.status()["items"]
    api.to_phone([["A", "B [Deluxe]"]], False)
    finish(api)
    assert item["state"] == "partial" and api.library()[0]["computer"] == 0
    api.retry(item["id"])
    finish(api)
    assert api.library()[0]["computer"] == 0


def test_removing_an_album_while_its_songs_are_looked_for_keeps_them_missing(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two", "Three"))
    api._make_source(None).videos = []
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api._queue.clear()
    ident = api.open_album("A", "B [Deluxe]")
    api._make_source(None).search_videos = lambda *a, **k: api.remove(ident) or []
    api.find_missing(ident)
    finish(api)
    assert len(missing_of(api, ident)) == 3


def test_sent_music_leaves_the_computer_unless_the_setting_says_no(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    done, upload = copies(api)
    monkeypatch.setattr(phone, "upload", upload)
    assert api.settings()["remove_sent"]
    api.to_phone([["A", "One"]])
    finish(api)
    assert not api.save_settings("", "", False, False, "", "", False)["remove_sent"]
    assert settings.load({"MEGAM_CONFIG": str(path)}).remove_sent == "no"
    api.to_phone([["A", "Two"]])
    finish(api)
    assert done == [("One", False), ("Two", True)]
    assert api.save_settings("", "", False, False, "", "", True)["remove_sent"]


def test_automatic_copies_follow_the_same_setting(tmp_path, make_audio, vlc):
    api = make(tmp_path, make_audio, vlc)
    api._config = replace(api._config, auto_copy="yes", remove_sent="no")
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert len(vlc.files) == 1 and api.library()[0]["computer"] == 1


def test_a_removed_album_comes_back_where_it_was_and_downloads(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    release, inside = threading.Event(), threading.Event()
    source = api._make_source(None)
    download = source.download

    def slow(*args):
        inside.set()
        release.wait(30)
        return download(*args)

    source.download = slow
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    assert inside.wait(30)
    ident = api.status()["items"][0]["id"]
    api.remove(ident)  # in the middle of its download
    api.undo_remove()
    api.undo_remove()  # a second click
    assert [(i["id"], i["state"]) for i in api.status()["items"]] == [(ident, "waiting")]
    assert api._queue_file.read_text() != "[]"  # also after a restart
    release.set()
    finish(api)
    assert [(i["id"], i["state"]) for i in api.status()["items"]] == [(ident, "done")]


def test_undoing_a_removal_does_not_double_an_album_added_again(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._start_worker = lambda: None
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    api.remove(api.status()["items"][0]["id"])
    api.download([0], False)
    api.undo_remove()
    assert len(api.status()["items"]) == 1


def test_bringing_back_one_edition_of_two_with_the_same_name(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._start_worker = lambda: None
    api._albums = [replace(ALBUM, ref="clean"), replace(ALBUM, ref="explicit")]
    api.download([0, 1], False)
    first, second = (i["id"] for i in api.status()["items"])
    api.remove(first)
    assert api.status()["removed"] == ALBUM.title
    api.undo_remove()
    assert [i["id"] for i in api.status()["items"]] == [first, second] and not api.status()["removed"]


def test_an_album_brought_back_and_opened_from_the_library_is_one_row(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api.remove(api.status()["items"][0]["id"])
    opened = api.open_album("A", "B [Deluxe]")
    api.undo_remove()
    api.find_missing(opened)
    finish(api)
    assert len(api.status()["items"]) == 1


def test_an_album_brought_back_mid_download_is_still_copied_to_the_phone(tmp_path, make_audio, vlc):
    api = make(tmp_path, make_audio, vlc)
    api._config = replace(api._config, auto_copy="yes")
    source = api._make_source(None)
    download = source.download

    def interrupted(*args):
        ident = api.status()["items"][0]["id"]
        api.remove(ident)
        api.undo_remove()
        source.download = download
        return download(*args)

    source.download = interrupted
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert api.status()["items"][0]["state"] == "done" and len(vlc.files) == 1


def incomplete(tmp_path, make_audio, vlc=None):
    """One album of two songs, one of them never found; nothing left in the queue."""
    api = make(tmp_path, make_audio, vlc, tracks=("One", "Two"))
    api._make_source(None).videos = []
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    return api


def test_the_missing_songs_of_several_albums_are_found_in_one_go(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api._queue.clear()
    assert [(r["missing"], r["songs"]) for r in api.library()] == [(1, 2)]
    api._make_source(None).videos = [video("Two", "A - Topic")]
    assert api.find_all_missing([["A", "B [Deluxe]"], ["Nobody", "Nothing"]]) == 1
    finish(api)
    assert api.library()[0]["missing"] == 0


def test_an_unfinished_download_is_tried_again_not_added_twice(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api._make_source(None).videos = [video("Two", "A - Topic")]
    assert api.find_all_missing([["A", "B [Deluxe]"]]) == 1
    finish(api)
    assert [i["state"] for i in api.status()["items"]] == ["done"] and api.library()[0]["missing"] == 0


def test_an_album_removed_from_the_computer_can_be_brought_back(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    (song,) = (tmp_path / "music").rglob("*.m4a")
    assert api.remove_files([["A", "B [Deluxe]"]]) == 1
    assert not song.exists() and api.library() == [] and api.status()["removed_files"] == "B [Deluxe]"
    api.undo_remove_files()
    assert song.is_file() and api.library()[0]["computer"] == 1 and not api.status()["removed_files"]


def test_what_was_removed_is_gone_for_good_at_the_next_start(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api.remove_files([["A", "B [Deluxe]"]])
    reopen(api)
    assert not [p for p in (tmp_path / "music").rglob("*") if p.is_file()]


def test_bringing_back_does_not_double_a_song_downloaded_again(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api.remove_files([["A", "B [Deluxe]"]])
    api.download([0], False)
    finish(api)
    api.undo_remove_files()
    assert api.library()[0]["computer"] == 1


def test_the_songs_of_a_removed_album_are_missing_again(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api._queue.clear()
    ident = api.open_album("A", "B [Deluxe]")
    api.remove_files([["A", "B [Deluxe]"]])
    assert len(missing_of(api, ident)) == 2


def test_nothing_is_removed_while_it_is_downloading_copying_or_unplugged(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    pairs = [["A", "B [Deluxe]"]]
    api._queue[0].state = "downloading"
    with pytest.raises(RuntimeError):
        api.remove_files(pairs)
    api._queue[0].state = "partial"
    with api._phone_busy, pytest.raises(RuntimeError):
        api.remove_files(pairs)
    (tmp_path / "music").rename(tmp_path / "away")
    with pytest.raises(OSError):
        api.remove_files(pairs)
    assert api.library()[0]["computer"] == 1


PAIRS = [["A", "B [Deluxe]"]]


def test_removing_again_with_nothing_left_keeps_the_way_back(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    assert (api.remove_files(PAIRS), api.remove_files(PAIRS)) == (1, 0)
    api.undo_remove_files()
    assert api.library()[0]["computer"] == 1


def test_bringing_back_can_be_tried_again_after_it_failed(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api.remove_files(PAIRS)
    (tmp_path / "music").rename(tmp_path / "away")
    with pytest.raises(OSError):
        api.undo_remove_files()
    (tmp_path / "away").rename(tmp_path / "music")
    with api._phone_busy, pytest.raises(RuntimeError):  # nor in the middle of a copy
        api.undo_remove_files()
    api.undo_remove_files()
    assert api.library()[0]["computer"] == 1 and not api.status()["removed_files"]


def test_a_removed_album_is_not_downloaded_by_trying_all_again(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    ident = api.status()["items"][0]["id"]
    api.remove_files(PAIRS)
    api.retry_all()
    finish(api)
    assert api.library() == [] and api.status()["items"] == [] and reopen(api)._queue == []
    assert len(missing_of(api, ident)) == 2  # a screen still open on it makes sense


def test_a_song_that_cannot_be_moved_or_noted_stays(tmp_path, make_audio, monkeypatch):
    api = incomplete(tmp_path, make_audio)

    def refuse(*args):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", refuse)
        assert api.remove_files(PAIRS) == 0
    with monkeypatch.context() as patch:
        patch.setattr(gui_api.Store, "mark_deleted", refuse)
        with pytest.raises(OSError):
            api.remove_files(PAIRS)
    assert api.library()[0]["computer"] == 1 and len(list((tmp_path / "music").rglob("*.m4a"))) == 1
    assert not (tmp_path / "music" / ".removed").exists() or not list((tmp_path / "music" / ".removed").rglob("*.m4a"))


def test_what_was_sent_is_removed_only_if_the_phone_still_has_it(tmp_path, make_audio, vlc):
    api = incomplete(tmp_path, make_audio, vlc)
    api.to_phone(PAIRS, True)
    finish(api)
    files = dict(vlc.files)
    vlc.files.clear()  # deleted in VLC, and the phone not read again
    with pytest.raises(RuntimeError):
        api.remove_files(PAIRS, True)
    assert api.library()[0]["computer"] == 1
    vlc.files.update(files)
    assert api.remove_files(PAIRS, True) == 1


def test_a_finished_download_that_lost_a_song_can_be_completed(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    next((tmp_path / "music").rglob("*.m4a")).unlink()
    api._make_source(None).videos = [video("One", "A - Topic")]
    ident = api.status()["items"][0]["id"]
    assert len(missing_of(api, ident)) == 1
    assert api.find_all_missing(PAIRS) == 1
    finish(api)
    assert not missing_of(api, ident)


def test_stopping_all_keeps_what_can_be_tried_again(tmp_path, make_audio):
    api = incomplete(tmp_path, make_audio)
    api._queue.clear()
    library_album = api.open_album("A", "B [Deluxe]")
    release, inside = threading.Event(), threading.Event()
    source = api._make_source(None)
    source.search_videos = lambda *a, **k: inside.set() or release.wait(10) and []
    api.find_missing(library_album)
    assert inside.wait(10)  # one under way, one waiting behind it
    api._queue.append(gui_api.Item(99, ALBUM, False))
    api.stop_all()
    release.set()
    finish(api)
    # the Library knows what its albums lack; the other one would be forgotten
    assert [(i["id"], i["state"], i["note"]) for i in api.status()["items"]] == [(99, "failed", "cancelled")]
    assert len(missing_of(api, library_album)) == 1
    source.search_videos = lambda *a, **k: [video("Two", "A - Topic")]
    assert api.find_all_missing(PAIRS) == 1
    finish(api)
    assert api.library()[0]["missing"] == 0


@pytest.mark.parametrize("refused", [False, True])
def test_stopping_all_while_searching_or_refused_does_not_hang(tmp_path, make_audio, refused):
    api = make(tmp_path, make_audio)
    source = api._make_source(None)

    def search(*args, **kwargs):
        api.stop_all()
        if refused:
            raise SourceBlocked("no")
        return []

    source.search_playlists = search
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert [(i["state"], i["note"]) for i in api.status()["items"]] == [("failed", "cancelled")] and not api.status()["blocked"]


def test_folders_the_music_left_are_cleaned_up_and_no_others(tmp_path, make_audio, vlc):
    opened = []
    api = make(tmp_path, make_audio, vlc, opened)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    music = tmp_path / "music"
    (album,) = {p.parent for p in music.rglob("*.m4a")}
    (music / "Mine" / "Empty").mkdir(parents=True)  # not made here
    api.open_folder()
    assert list(album.glob("*.m4a"))
    api.to_phone(PAIRS, False)
    finish(api)
    (album / ".DS_Store").write_bytes(b"x")  # what Finder leaves is nobody's music
    (album.parent / "cover.jpg").write_bytes(b"x")
    api.open_folder()
    assert not album.exists() and (album.parent / "cover.jpg").exists() and (music / "Mine" / "Empty").is_dir()
    (album.parent / "cover.jpg").unlink()
    reopen(api)  # also at the start
    assert not album.parent.exists() and music.is_dir()


def test_a_missing_song_comes_with_the_best_video_found(tmp_path, make_audio, undecided):
    good, bad = video("A - Two (live)", "A", 1), video("Something else", "A", 1)
    api, item = fetch_two_songs(tmp_path, make_audio, [bad, good])
    (song,) = missing_of(api, item["id"])
    assert song["found"] == {"title": "A - Two (live)", "channel": "A", "seconds": 1, "number": 1,
                             "own": True, "versions": ["live"]}
    assert [(v["number"], v["likely"]) for v in api.videos(item["id"], song["id"])] == [(1, True), (0, False)]
    opened = []
    api._open_web = opened.append
    api.listen(item["id"], song["id"], 1)
    assert opened == [good.url]
    api.pick_video(item["id"], song["id"], 1)
    finish(api)
    assert not missing_of(api, item["id"])


def test_a_song_nothing_good_was_found_for_says_so(tmp_path, make_audio, undecided):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Something else", "A", 1)])
    assert missing_of(api, item["id"])[0]["found"] is None
    api._queue.clear()  # not looked for yet, as far as this one knows
    assert "found" not in missing_of(api, api.open_album("A", "B [Deluxe]"))[0]


def test_doing_without_a_song_completes_the_album_and_can_be_undone(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [])
    (song,) = missing_of(api, item["id"])
    api.do_without(item["id"], [song["id"]])
    assert api.library()[0]["missing"] == 0 and api.status()["items"][0]["state"] == "done"
    assert [s["state"] for s in api.songs(item["id"])] == ["have", "unwanted"]
    again = reopen(api)
    ident = again.open_album("A", "B [Deluxe]")
    asked, source = [], again._make_source(None)
    source.search_videos = lambda query: asked.append(query) or []
    again.find_missing(ident)
    finish(again)
    assert not asked and not missing_of(again, ident)  # not looked for either
    again.do_without(ident, [song["id"]], False)
    assert again.library()[0]["missing"] == 1 and len(missing_of(again, ident)) == 1


def test_picking_a_video_for_a_song_done_without_wants_it_again(tmp_path, make_audio, undecided):
    api, item = fetch_two_songs(tmp_path, make_audio, [video("Something else", "A", 1)])
    (song,) = missing_of(api, item["id"])
    api.do_without(item["id"], [song["id"]])
    api.videos(item["id"], song["id"])
    api.pick_video(item["id"], song["id"], 0)
    finish(api)
    assert [s["state"] for s in api.songs(item["id"])] == ["have", "have"]
    assert api.status()["items"][0]["state"] == "done"


def test_stopping_after_picking_a_video_forgets_no_other_missing_song(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two", "Three"))
    api._make_source(None).videos = [video("Something else", "A", 1)]
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    (item,) = api.status()["items"]
    _, two, three = missing_of(api, item["id"])
    start, api._start_worker = api._start_worker, lambda: None
    api.pick_video(item["id"], two["id"], 0)
    api.stop_all()
    api._start_worker = start
    api.retry_all()
    finish(api)
    assert api.status()["items"][0]["state"] == "partial" and api.library()[0]["missing"] == 2
    api._queue[0].cancel.set()  # as Stop all leaves it
    api.pick_video(item["id"], three["id"], 0)  # is not stopped by the stop of before
    finish(api)
    assert api.library()[0]["missing"] == 1


def test_a_stopped_download_does_not_start_again_after_closing(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._start_worker = lambda: None
    api._queue = [gui_api.Item(1, ALBUM, False, "downloading"), gui_api.Item(2, ALBUM, False, "downloading", saved=ALBUM, local=True)]
    api.stop_all()
    assert [(i.state, i.local) for i in reopen(api)._queue] == [("failed", False)]


def test_a_database_that_cannot_be_opened_does_not_stop_the_window(tmp_path, make_audio, monkeypatch):
    opened = []

    def refuse(*args):
        raise RuntimeError("written by a newer megam")

    monkeypatch.setattr(gui_api.library, "tidy", refuse)
    make(tmp_path, make_audio, opened=opened).open_folder()
    assert opened


def test_folders_are_left_alone_while_the_phone_copies(tmp_path, make_audio, monkeypatch):
    api, tidied = make(tmp_path, make_audio), []
    monkeypatch.setattr(gui_api.library, "tidy", lambda *args: tidied.append(1))
    with api._phone_busy:
        api.open_folder()
    assert not tidied
    api.open_folder()
    assert tidied


def test_a_video_keeps_its_number_when_the_song_is_looked_for_again(tmp_path, make_audio, undecided):
    first, second = video("A - Two (live)", "A", 1), video("A - Two (demo)", "A", 1)
    api, item = fetch_two_songs(tmp_path, make_audio, [first])
    (song,) = missing_of(api, item["id"])
    api._make_source(None).videos = [second, first]
    api.retry(item["id"])
    finish(api)
    opened = []
    api._open_web = opened.append
    api.listen(item["id"], song["id"], song["found"]["number"])
    assert opened == [first.url] and len(api.videos(item["id"], song["id"])) == 2


def test_after_a_refusal_the_songs_already_looked_for_are_not_again(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two", "Three"))
    api._pause, asked = 0, []

    def search(query):
        asked.append(query)
        if len(asked) == 3:  # One took two searches; now it is the turn of Two
            raise SourceBlocked("no")
        return []

    api._make_source(None).search_videos = search
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert asked.count("A One") == 1 and asked.count("A Two") == 2 and api.status()["items"][0]["state"] == "partial"


def with_new_album(tmp_path, make_audio):
    """An artist of the Library who has released something today."""
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    fresh = replace(ALBUM, title="Fresh", mbid=None, ref="dz:7", released=time.strftime("%Y-%m-%d"))
    asked = []

    def catalogue(config):
        asked.append(1)
        return FakeMetadata([ARTIST], [ALBUM, fresh], [Track("One", 1, duration=1)])

    api._make_metadata = catalogue
    return api, asked


def test_new_albums_of_your_artists_are_found_once_a_day_and_downloaded(tmp_path, make_audio):
    api, asked = with_new_album(tmp_path, make_audio)
    assert api.status()["new"] == 0
    api.look_for_new()
    api._looker.join(30)
    assert api.status()["new"] == 1
    (row,) = api.new_albums()
    assert (row["artist"], row["title"], row["have"], row["unseen"]) == ("A", "Fresh", [], False)  # all are, the first time
    assert api.status()["new"] == 0
    before = len(asked)
    api.look_for_new()
    again = Api(api._config, api._make_metadata, api._make_source, api._make_cover, notify=api._notify)
    again.look_for_new()
    assert len(asked) == before and again.status()["new"] == 0 and not again._looker
    (row,) = again.new_albums()
    assert again.album_size(row["index"]) == 1
    assert again.download([row["index"]], False) == 1
    finish(again)
    assert again.new_albums()[0]["have"] == ["computer"]


def test_new_albums_wait_for_the_first_look_and_mark_later_ones(tmp_path, make_audio):
    api, _ = with_new_album(tmp_path, make_audio)
    assert [a["title"] for a in api.new_albums()] == ["Fresh"]
    api._new["date"], api._new["seen"] = "2020-01-01", ["dz:1"]
    api.look_for_new()
    api._looker.join(30)
    assert api.status()["new"] == 1 and api.new_albums()[0]["unseen"]


def test_a_look_for_new_albums_that_fails_says_why_and_keeps_the_last(tmp_path, make_audio):
    api, _ = with_new_album(tmp_path, make_audio)
    good = api._make_metadata

    def offline(config):
        raise OSError("no network")

    api._make_metadata = offline
    with pytest.raises(OSError, match="no network"):
        api.new_albums()
    api._make_metadata = good
    assert len(api.new_albums()) == 1
    api._new["date"], api._make_metadata = "2020-01-01", offline
    api.look_for_new()
    api._looker.join(30)
    assert len(api.new_albums()) == 1


def choices(tmp_path):
    lines = (tmp_path / "m.choices.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_how_songs_are_resolved_is_written_down(tmp_path, make_audio, undecided):
    good, bad = video("A - Two (live)", "A", 1), video("Something else", "Ї", 1)
    api, item = fetch_two_songs(tmp_path, make_audio, [bad, good])
    (song,) = missing_of(api, item["id"])
    api.do_without(item["id"], [song["id"]])
    api.do_without(item["id"], [song["id"]], False)
    api.pick_video(item["id"], song["id"], 1)
    finish(api)
    api.pick_video(item["id"], song["id"], 0)  # wrong after all
    finish(api)
    without, again, used, swapped = choices(tmp_path)
    assert [c["action"] for c in (without, again, used, swapped)] == ["without", "again", "use", "swap"]
    assert (without["artist"], without["title"], without["seconds"], without["chosen"]) == ("A", "Two", 1, None)
    assert [(v["url"], v["likely"], v["versions"]) for v in without["offered"]] == [(good.url, True, ["live"]), (bad.url, False, [])]
    assert used["chosen"] == good.url and used["had"] is None
    assert swapped["chosen"] == bad.url and swapped["had"]


def test_songs_the_app_chose_itself_are_written_down_too(tmp_path, make_audio):
    fetch_two_songs(tmp_path, make_audio, [video("A - Two", "A", 1)])
    (auto,) = choices(tmp_path)
    assert (auto["action"], auto["title"], auto["had"]) == ("auto", "Two", None) and auto["chosen"]


def test_a_log_that_cannot_be_written_stops_nothing(tmp_path, make_audio):
    api, item = fetch_two_songs(tmp_path, make_audio, [])
    api._choices_file = tmp_path  # a folder
    api.do_without(item["id"], [missing_of(api, item["id"])[0]["id"]])
    assert api.library()[0]["missing"] == 0


def test_a_newer_release_is_told_and_leads_to_its_page(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(gui_api, "__version__", "0.1.1")
    api = make(tmp_path, make_audio)
    asked, opened = [], []
    api._latest_release = lambda: asked.append(1) or "99.0.0"
    api._open_web = opened.append
    api._look_for_update()
    api.look_for_update()  # not twice the same day
    assert asked == [1] and api.status()["update"] == "99.0.0"
    api.open_update()
    assert opened == ["https://github.com/divagueame/chikimusic/releases/tag/v99.0.0"]
    assert reopen(api).status()["update"] == "99.0.0"  # remembered


class Updater:
    def __init__(self, error=None):
        self.done, self.error = [], error

    def place(self):
        return Path("/Applications/ChikiMusic.app")

    def prepare(self, version, app, tell):
        tell(1, 2)
        self.done.append(version)
        if self.error:
            raise self.error

    def swap(self, app):
        self.done.append("swap")


def updating(tmp_path, make_audio, monkeypatch, error=None):
    monkeypatch.setattr(gui_api, "__version__", "0.1.1")
    api = make(tmp_path, make_audio)
    api._update["version"], api._updater = "99.0.0", Updater(error)
    api._close = lambda: api._updater.done.append("close")
    api._latest_release = lambda: api._update["version"]

    def click():
        api.update()
        for thread in threading.enumerate():
            if thread.name.endswith("(_get_update)"):
                thread.join(10)
        return api._updater.done

    return api, click


def test_an_update_restarts_the_app_when_nothing_is_under_way(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)
    assert click() == ["99.0.0", "swap", "close"]
    api.restart()
    assert click() == ["99.0.0", "swap", "close"]  # once


def test_an_update_gets_what_came_out_since_the_morning(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)
    api._latest_release = lambda: "99.0.1"
    assert click() == ["99.0.1", "swap", "close"]
    assert api._update["version"] == "99.0.1"


def test_an_update_does_not_need_to_look_again(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)

    def refused():
        raise MetadataError("over the limit")

    api._latest_release = refused
    assert click() == ["99.0.0", "swap", "close"]


def test_two_restarts_at_once_swap_only_once(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)
    api._copy_status["running"] = True
    click()
    place = api._updater.place
    api._updater.place = lambda: time.sleep(0.05) or place()
    both = [threading.Thread(target=api.restart) for _ in range(2)]
    for thread in both:
        thread.start()
    for thread in both:
        thread.join()
    assert api._updater.done == ["99.0.0", "swap", "close"]


def test_a_swap_that_cannot_start_leaves_the_app_open_and_says_so(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)

    def swap(app):
        raise OSError("not allowed")

    api._updater.swap = swap
    assert click() == ["99.0.0"] and api.status()["updating"]["error"] == "not allowed"


def test_an_update_that_did_not_take_leads_to_the_download_page(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)
    click()
    again = reopen(api)  # as the same version
    assert again.status()["updating"]["error"]
    monkeypatch.setattr(gui_api, "__version__", "99.0.0")
    assert reopen(api).status()["updating"] is None


@pytest.mark.parametrize("busy", ["music", "copy", "phone", "download"])
def test_an_update_never_interrupts_what_is_under_way(tmp_path, make_audio, monkeypatch, busy):
    api, click = updating(tmp_path, make_audio, monkeypatch)
    if busy == "music":
        api._songs, api._player = [(1, "One", "A", 60, Path("x"))], Process(Path("x"))
        api._album_names, api._since = {1: "B"}, time.monotonic()
    elif busy == "copy":
        api._copy_status["running"] = True
    elif busy == "phone":
        api._phone_busy.acquire()
    else:
        api._start_worker = lambda: None
        api.artists("A")
        api.albums(0)
        api.download([0], False)
    assert click() == ["99.0.0"] and api.status()["updating"]["ready"]
    api.restart()
    assert api._updater.done == ["99.0.0", "swap", "close"]


def test_an_update_that_fails_says_why_and_can_be_tried_again(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch, OSError("disk full"))
    assert click() == ["99.0.0"] and api.status()["updating"]["error"] == "disk full"
    api.restart()
    assert click() == ["99.0.0", "99.0.0"]


def test_from_the_source_there_is_nothing_to_update(tmp_path, make_audio, monkeypatch):
    api, click = updating(tmp_path, make_audio, monkeypatch)
    api._updater.place = lambda: None
    assert click() == [] and api.status()["updating"] is None and not api.settings()["updates_itself"]


def test_nothing_is_said_when_the_release_is_not_newer_or_cannot_be_read(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(gui_api, "__version__", "0.1.1")
    api = make(tmp_path, make_audio)
    opened = []
    api._open_web = opened.append

    def offline():
        raise OSError("no network")

    api._latest_release = offline
    api._look_for_update()
    api._latest_release = lambda: "0.0.1"
    api._look_for_update()
    api.open_update()
    assert api.status()["update"] == "" and not opened


def test_the_library_sees_what_was_deleted_or_put_back_by_hand(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    song = next((tmp_path / "music").rglob("01*.m4a"))
    song.rename(tmp_path / "in the Trash")
    assert api.library() == []
    (tmp_path / "in the Trash").rename(song)
    assert [(r["computer"], r["missing"]) for r in api.library()] == [(1, 0)]


def test_an_unplugged_disk_changes_nothing_in_the_library(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    (tmp_path / "music").rename(tmp_path / "elsewhere")
    assert [r["computer"] for r in api.library()] == [1]


def test_play_sounds_a_silent_song_taken_from_another_list(tmp_path, make_audio, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    api, played, first, second = playing_two_songs(tmp_path, make_audio)
    api._config = replace(api._config, favourites="yes")
    api.like_song(first)
    api.pause()
    api.play(first, True)  # paused in its album, played from the favourites
    assert not api.status()["player"]["paused"] and api.status()["player"]["favourites"]

    api.play(first)
    api.quit_player()
    again, sounded = Api(api._config), []  # the window opens again: the song waits, silent
    again._start_player = lambda *a: sounded.append(a) or Process(*a)
    assert again.status()["player"]["waiting"]
    again.play(first, True)
    assert len(sounded) == 1 and not again.status()["player"]["paused"]


def test_an_emptied_music_folder_is_the_usual_one_now_and_after_a_restart(tmp_path, make_audio, monkeypatch):
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "c.toml"))
    api = make(tmp_path, make_audio)
    shown = api.save_settings("  ", "", False)["library_dir"]
    assert shown == str(settings.load(must_exist=False).library_dir) == str(Config.library_dir)


def test_songs_come_back_even_if_their_record_says_they_never_left(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert api.remove_files([["A", "B [Deluxe]"]]) == 1
    with Store(api._config.db_path) as store:  # noted as there while it was being moved
        store.restore(store.files("mac", include_deleted=True)[0].id)
    api.undo_remove_files()
    assert len(list((tmp_path / "music").rglob("*.m4a"))) == 1


def test_the_library_takes_no_notes_while_files_are_on_the_move(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    next((tmp_path / "music").rglob("*.m4a")).unlink()
    with api._phone_busy:
        assert len(api.library()) == 1
    api._worker = threading.current_thread()
    assert len(api.library()) == 1
    api._worker = None
    assert api.library() == []


def test_songs_edited_or_unknown_come_back_to_the_library_with_their_folder(tmp_path, make_audio):
    music = tmp_path / "music"
    (music / "A").mkdir(parents=True)
    api = make(tmp_path, make_audio)
    with Store(api._config.db_path) as store:
        album = store.save_album(Album(Artist("A"), "B"))
        track = store.save_track(album.id, Track("One", 1))
        store.add_file("mac", "A/one.m4a", track_id=track.id, size=3)
        store.add_file("mac", "A/stray.m4a", size=3)
    (music / "A/one.m4a").write_bytes(b"longer than it was")  # its tags were edited
    (music / "A/stray.m4a").write_bytes(b"abc")
    (music / "A").rename(tmp_path / "away")
    assert api.library() == [] and api.strays()["songs"] == 0
    (tmp_path / "away").rename(music / "A")
    assert api.library()[0]["computer"] == 1 and api.strays()["songs"] == 1


def test_bringing_back_an_album_whose_newer_copy_was_deleted_by_hand(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api.remove_files([["A", "B [Deluxe]"]])
    api.download([0], True)
    finish(api)
    next(p for p in (tmp_path / "music").rglob("*.m4a") if ".removed" not in str(p) and "01 - One" in p.name and p.parent.parent.parent == tmp_path / "music").unlink()
    api.undo_remove_files()
    assert api.library()[0]["computer"] == 1


def test_a_music_folder_that_cannot_be_read_does_not_empty_the_library(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)

    def refused(*_):
        raise PermissionError("no")

    monkeypatch.setattr(gui_api.get, "owned_tracks", refused)
    assert len(api.library()) == 1


def test_no_other_version_is_looked_for_while_one_is_being_put_in_place(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    asked = []
    api._latest_release = lambda: asked.append(1) or "99.0.0"
    api._updating = {"done": 1, "total": 1, "ready": True, "error": ""}
    api.look_for_update()
    time.sleep(0.05)
    assert asked == []


def test_an_album_being_downloaded_again_is_not_brought_back_too(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api.remove_files([["A", "B [Deluxe]"]])
    source, inside, release = api._make_source(None), threading.Event(), threading.Event()
    download = source.download

    def slow(*args):
        inside.set()
        release.wait(30)
        return download(*args)

    source.download = slow
    api.download([0], True)
    assert inside.wait(30)
    with pytest.raises(RuntimeError, match="Wait for the downloads"):
        api.undo_remove_files()
    release.set()
    finish(api)
    api.undo_remove_files()  # there is nothing left to bring back, and it says so by going away
    assert api.library()[0]["computer"] == 1 and api.status()["removed_files"] in (None, "")


def test_a_song_of_an_album_no_longer_listed_can_be_left_alone(tmp_path, make_audio):
    make(tmp_path, make_audio).do_without(99, [1])


def test_a_song_that_came_from_elsewhere_during_its_download_is_there_once(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    source = api._make_source(None)
    download = source.download

    def meanwhile(*args):
        got = download(*args)
        with Store(api._config.db_path) as store:  # copied back from the phone, say
            path = tmp_path / "music" / "A" / "from the phone.m4a"
            path.parent.mkdir(parents=True)
            path.write_bytes(got.path.read_bytes())
            store.add_file("mac", "A/from the phone.m4a", track_id=store.tracks(1)[0].id, size=path.stat().st_size)
        return got

    source.download = meanwhile
    api.download([0], True)
    finish(api)
    assert api.library()[0]["computer"] == 1 and api.status()["items"][0]["state"] == "done"
    assert [p.name for p in (tmp_path / "music").rglob("*.m4a")] == ["from the phone.m4a"]


def copied_meanwhile(api, tmp_path, name="from the phone.m4a"):
    """Song 1 comes from elsewhere while something else is under way."""
    with Store(api._config.db_path) as store:
        path = tmp_path / "music" / "A" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((tmp_path / "a.m4a").read_bytes())
        store.add_file("mac", f"A/{name}", track_id=store.tracks(1)[0].id, size=path.stat().st_size)


def test_a_song_that_came_while_its_cover_was_looked_for_is_there_once(tmp_path, make_audio):
    api = make(tmp_path, make_audio)

    class Cover:
        def cover(self, *_):
            copied_meanwhile(api, tmp_path)

    api._make_cover = lambda c: Cover()
    api.artists("A")
    api.albums(0)
    api.download([0], True)
    finish(api)
    assert [p.name for p in (tmp_path / "music").rglob("*.m4a")] == ["from the phone.m4a"]


def test_a_song_that_came_while_looked_for_alone_is_not_missing(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    source = api._make_source(None)
    source.candidates = []
    source.videos = [Candidate("v", "One", "A", (SourceTrack("v", "One", 1),))]
    download = source.download
    source.download = lambda *a: (copied_meanwhile(api, tmp_path), download(*a))[1]
    api.artists("A")
    api.albums(0)
    api.download([0], True)
    finish(api)
    assert api.status()["items"][0]["state"] == "done"


def test_a_picked_video_wins_over_a_song_that_came_meanwhile(tmp_path, make_audio, undecided):
    api = make(tmp_path, make_audio)
    source = api._make_source(None)
    source.candidates = []
    source.videos = [Candidate("v", "Something else", "C", (SourceTrack("v", "Something else", 90),))]
    api.artists("A")
    api.albums(0)
    api.download([0], True)
    finish(api)
    item = api.status()["items"][0]
    song = missing_of(api, item["id"])[0]
    download = source.download
    source.download = lambda *a: (copied_meanwhile(api, tmp_path), download(*a))[1]
    api.videos(item["id"], song["id"])
    api.pick_video(item["id"], song["id"], 0)
    finish(api)
    assert [p.name for p in (tmp_path / "music").rglob("*.m4a")] == ["01 - One.m4a"]
    assert api.status()["items"][0]["state"] == "done"


def test_an_album_that_only_waits_in_the_queue_can_be_brought_back(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api.remove_files([["A", "B [Deluxe]"]])
    api._worker = threading.current_thread()  # busy with another album
    api.download([0], True)
    api.undo_remove_files()
    api._worker = None
    api._start_worker()
    finish(api)
    assert api.library()[0]["computer"] == 1


def waiting_for(api):
    """What the queue says it waits for, once it does."""
    for _ in range(500):
        if api.status()["blocked"]:
            break
        time.sleep(0.01)
    return api.status()["blocked"].split(".")[0], api.status()["items"][0]["state"]


@pytest.mark.parametrize("where", ["tracks", "search_playlists", "search_videos", "download"])
def test_without_internet_the_queue_waits_instead_of_failing(tmp_path, make_audio, monkeypatch, where):
    api = make(tmp_path, make_audio)
    source, there = api._make_source(None), []
    if where == "search_videos":
        source.candidates = []
        source.videos = [Candidate("v", "One", "A", (SourceTrack("v", "One", 1),))]
    api.artists("A")
    api.albums(0)
    owner = api._metadata if where == "tracks" else source
    good = getattr(owner, where)

    def broken(*args):
        if not there:
            raise OSError("no route to host")
        return good(*args)

    setattr(owner, where, broken)
    monkeypatch.setattr("megam.gui.api._online", lambda: bool(there))
    api.download([0], False)
    assert waiting_for(api) == ("There is no connection to YouTube", "waiting")
    there.append(1)
    api.resume()
    finish(api)
    assert api.status()["items"][0]["state"] == "done" and not api.status()["blocked"]


def test_with_a_full_disk_the_queue_waits_and_says_so_once(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    source, said, free = api._make_source(None), [], [0]
    api._notify, api._soon = said.append, 0.01
    good = source.download

    def full(*args):
        if not free[0]:
            raise OSError(28, "No space left on device")
        return good(*args)

    source.download = full
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    assert waiting_for(api) == ("The disk is full", "waiting")
    time.sleep(0.1)  # several tries more
    free[0] = 10**10
    finish(api)
    assert api.status()["items"][0]["state"] == "done"
    assert [text.split(".")[0] for text in said] == ["The disk is full", "1 album ready"]


def test_a_picked_video_is_still_picked_after_the_internet_was_gone(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    source, there = api._make_source(None), []
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    source.videos = [Candidate("v", "Something else", "C", (SourceTrack("v", "Something else", 90),))]
    good = source.download

    def broken(*args):
        if not there:
            raise OSError("no route to host")
        return good(*args)

    source.download = broken
    monkeypatch.setattr("megam.gui.api._online", lambda: bool(there))
    item = api.status()["items"][0]["id"]
    song = api.songs(item)[0]["id"]
    api.videos(item, song)
    api.pick_video(item, song, 0)
    assert waiting_for(api)[1] == "waiting"
    there.append(1)
    api.resume()
    finish(api)
    assert api.status()["items"][0]["note"] == "Replaced One"


class Songs:
    """An album of several songs whose downloads do as `act(title)` says; `asked` are their titles."""

    def __init__(self, tmp_path, make_audio, titles, **options):
        self.api = make(tmp_path, make_audio, tracks=titles, **options)
        self.source, self.asked, self.act = self.api._make_source(None), [], lambda title: None
        self.source.candidates = [Candidate("p", "B", tracks=tuple(SourceTrack(t, t, 1) for t in titles))]
        good = self.source.download

        def download(track, *args):
            self.asked.append(track.title)
            self.act(track.title)
            return good(track, *args)

        self.source.download = download
        self.api.artists("A")
        self.api.albums(0)

    def fails(self, *titles, error="Video unavailable"):
        def act(title):
            if title in titles:
                raise RuntimeError(error)

        self.act = act


def test_a_video_that_is_gone_does_not_hold_the_queue(tmp_path, make_audio):
    songs = Songs(tmp_path, make_audio, ("One", "Two", "Three"))
    songs.api._soon = 0.01
    songs.fails("Two")
    songs.api.download([0], False)
    finish(songs.api)
    assert songs.api.status()["items"][0]["state"] == "partial"


def test_the_first_song_that_fails_tells_there_is_no_internet(tmp_path, make_audio, monkeypatch):
    songs, there = Songs(tmp_path, make_audio, ("One", "Two", "Three")), []
    monkeypatch.setattr("megam.gui.api._online", lambda: bool(there))
    songs.fails("Two", "Three")
    songs.api.download([0], False)
    waiting_for(songs.api)
    assert songs.asked == ["One", "Two"]
    there.append(1)
    songs.api.resume()
    finish(songs.api)
    note = songs.api.status()["items"][0]["note"]
    assert note.startswith("1 song.") and songs.asked.count("One") == 1  # it counts, though it came before the wait


def test_trying_again_after_a_stop_looks_for_every_song(tmp_path, make_audio, monkeypatch):
    songs, there = Songs(tmp_path, make_audio, ("One", "Two")), []
    songs.source.candidates, looked = [], []

    def search(query):
        looked.append(query)
        if "Two" in query and not there:
            raise OSError("no route to host")
        return []

    songs.source.search_videos = search
    monkeypatch.setattr("megam.gui.api._online", lambda: bool(there))
    songs.api.download([0], False)
    waiting_for(songs.api)
    songs.api.stop_all()
    finish(songs.api)
    there.append(1)
    looked.clear()
    songs.api.retry_all()
    finish(songs.api)
    assert "A One" in looked and "A Two" in looked


def test_a_later_outage_is_notified_too(tmp_path, make_audio, monkeypatch):
    told = []
    songs = Songs(tmp_path, make_audio, ("One",), told=told)
    monkeypatch.setattr("megam.gui.api._online", lambda: False)
    songs.fails("One")
    for start in (lambda: songs.api.download([0], False), songs.api.retry_all):
        start()
        waiting_for(songs.api)
        songs.api.stop_all()
        finish(songs.api)
    assert sum("no connection" in text for text in told) == 2


def test_without_internet_a_search_says_so_in_plain_words(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    metadata, online = api._make_metadata(None), [False]
    api._make_metadata = lambda config: metadata

    def unreachable(name):
        raise MetadataError("api.deezer.com unreachable: <urlopen error [Errno 8]>") from OSError(8, "no name")

    metadata.search_artists = unreachable
    monkeypatch.setattr("megam.gui.api._online", lambda: online[0])
    with pytest.raises(RuntimeError, match="^There is no internet connection.$"):
        api.artists("A")
    online[0] = True  # then it is something else, and worth telling
    with pytest.raises(MetadataError, match="deezer"):
        api.artists("A")


def test_the_page_knows_whether_there_is_any_music(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    assert not api.settings()["started"]
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert api.settings()["started"]


def test_a_download_gets_the_cover_that_was_on_screen(tmp_path, make_audio):
    api, seen = make(tmp_path, make_audio), []

    class Cover:
        def cover(self, album, url=None):
            seen.append(album.picture)

    metadata = FakeMetadata([ARTIST], [replace(ALBUM, picture="https://cdn/250x250-0.jpg")], [Track("One", 1, duration=1)])
    api._make_metadata, api._make_cover = lambda config: metadata, lambda config: Cover()
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert seen == ["https://cdn/250x250-0.jpg"]


def test_what_deezer_answers_is_not_taken_for_no_internet(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    metadata = api._make_metadata(None)
    api._make_metadata = lambda config: metadata

    def over(name):
        raise MetadataError("Deezer is over its request limit, try again later")

    metadata.search_artists = over
    monkeypatch.setattr("megam.gui.api._online", lambda: False)  # a network that blocks YouTube, say
    with pytest.raises(MetadataError, match="limit"):
        api.artists("A")


def test_a_database_that_does_not_open_leaves_the_settings(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._config.db_path.write_bytes(b"not a database, but long enough to be looked at as one" * 20)
    assert api.settings()["started"]


def test_an_unreadable_entry_does_not_take_the_rest_of_the_queue(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._start_worker = lambda: None
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    [one] = json.loads(api._queue_file.read_text())
    newer = one | {"from_the_future": 1}
    api._queue_file.write_text(json.dumps([one, newer, None, one]))
    again = make(tmp_path, make_audio)
    finish(again)
    assert [i["state"] for i in again.status()["items"]] == ["done", "done"]


def test_an_album_typed_in_the_search_finds_its_artist(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    other, hers = Artist("Other", ref="dz:2", fans=10**6), Artist("Hers", ref="dz:3", disambiguation="Her Album")
    metadata = FakeMetadata([other, replace(hers, disambiguation="Deezer, 5 fans")], [ALBUM])
    asked = []
    metadata.artists_of_album = lambda name: asked.append(name) or [hers]
    api._make_metadata = lambda config: metadata
    assert [(a["name"], a["note"]) for a in api.artists("her album")] == [("Hers", "Her Album"), ("Other", "")]
    assert [a["name"] for a in api.artists("other")] == ["Other", "Hers"]  # an artist's name: as ever
    assert asked == ["her album"]

    def fails(name):
        raise MetadataError("busy")

    metadata.artists_of_album = fails
    assert len(api.artists("her album")) == 2  # an extra: it does not spoil the search


def at_home(api, monkeypatch):
    """An `api` whose phone comes and goes with `.online`, and need not have been there for long."""
    monkeypatch.setattr("megam.gui.api.SETTLED", 0)
    device = FakeDevice()
    api._config = replace(api._config, phone_host="x")
    api._make_device = lambda config: device
    return device


def polls(api, times=6):
    for _ in range(times):
        api.phone_online()
        finish(api)


def test_a_copy_cut_short_goes_on_when_the_phone_is_back(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    device, done = at_home(api, monkeypatch), []

    def upload(store, phone_, library, artist, album, **options):
        if not phone_.online or album == "Two" and device.leaves:
            device.online = device.leaves = False
            raise OSError("gone")
        done.append(album)
        return phone.CopyReport(verified=[album])

    device.leaves = True
    monkeypatch.setattr(phone, "upload", upload)
    api.to_phone([["A", "One"], ["A", "Two"], ["A", "Three"]], False)
    finish(api)
    polls(api)
    assert not api.phone_online() and done == ["One"]
    device.online = True
    assert api.phone_online()
    finish(api)
    assert done == ["One", "Two", "Three"] and api.status()["copy"]["left"] == 0

    api._remember("phone", [["A", "Four"]], True)  # the window closed in the middle
    again = reopen(api)
    at_home(again, monkeypatch)
    polls(again, 1)
    assert done[-1] == "Four"


def test_a_copy_that_goes_on_failing_is_left_for_the_user(tmp_path, make_audio, monkeypatch):
    api, tried = make(tmp_path, make_audio), []
    device = at_home(api, monkeypatch)
    works = set()

    def upload(store, phone_, library, artist, album, **options):
        tried.append(album)
        if album not in works:
            raise OSError("something else")
        return phone.CopyReport(verified=[album])

    monkeypatch.setattr(phone, "upload", upload)
    api.to_phone([["A", "One"], ["A", "Two"]], True)
    finish(api)
    polls(api, 10)
    device.online = False
    polls(api, 1)
    device.online = True  # coming and going makes no difference: it may be the copy that makes it go
    polls(api, 10)
    assert len(tried) == 1 + 3 and api.status()["copy"]["left"] == 2
    works.add("One")
    api.resume_copy()
    finish(api)
    polls(api, 10)
    assert len(tried) == 4 + 2 + 3  # an album got there, so it is worth trying again


def test_a_phone_just_back_or_with_an_empty_list_is_given_time(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    device = at_home(api, monkeypatch)
    done = []
    monkeypatch.setattr(phone, "upload", lambda *args, **options: done.append(1) or phone.CopyReport(verified=["x"]))
    api._remember("phone", [["A", "One"]], True)
    with Store(api._config.db_path) as store:
        store.add_file("phone", "before.m4a")
    polls(api)
    assert not done  # the phone had songs: VLC is still making its list, and they would be sent twice
    device.files["before.m4a"] = b"x"
    monkeypatch.setattr("megam.gui.api.SETTLED", 60)
    polls(api)
    assert not done
    monkeypatch.setattr("megam.gui.api.SETTLED", 0)
    polls(api, 1)
    assert done


def test_a_copy_waiting_for_a_busy_phone_has_its_turn(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    at_home(api, monkeypatch)
    done = []
    monkeypatch.setattr(phone, "upload", lambda s, d, l, artist, album, **o: done.append(album) or phone.CopyReport(verified=["x"]))
    api._remember("phone", [["A", "Old"]], True)
    listed = []
    api._list_is_ready = lambda device: listed.append(1) or True
    api._phone_busy.acquire()
    assert api.phone_online()  # says so, without a word about the copy
    assert not listed  # nor a question more to a phone at work
    api._phone_busy.release()
    api.to_phone([["A", "New"]], True)
    finish(api)
    polls(api, 1)
    assert done == ["New", "Old"]


def _slow_phone(api, monkeypatch, done):
    """A copy whose first album goes on until `go` is set; each album copied is added to `done`."""
    at_home(api, monkeypatch)
    started, go = threading.Event(), threading.Event()

    def upload(store, device, library, artist, album, **options):
        started.set()
        assert go.wait(10)
        done.append((album, options["keep"]))
        return phone.CopyReport(verified=["x"])

    monkeypatch.setattr(phone, "upload", upload)
    return started, go


def test_albums_asked_for_during_a_copy_follow_it(tmp_path, make_audio, monkeypatch):
    api, done = make(tmp_path, make_audio), []
    started, go = _slow_phone(api, monkeypatch, done)
    first = [["A", "One"]]
    api.to_phone(first, True)
    assert started.wait(10)
    api.to_phone([["A", "Two"], ["A", "One"]], True)  # One may have got songs since its copy began
    api.to_phone([["A", "Two"], ["A", "One"]], True)
    assert api.status()["copy"]["albums"] == 3 and api.status()["copy"]["left"] == 2
    assert reopen(api)._unfinished["pairs"] == [["A", "One"], ["A", "Two"]]  # also after closing
    for other in (lambda: api.to_phone([["A", "B"]], False), lambda: api.to_computer([["A", "B"]])):
        with pytest.raises(RuntimeError, match="busy"):  # of another kind
            other()
    config, api._config = api._config, replace(api._config, phone_host="another")
    with pytest.raises(RuntimeError, match="busy"):  # it goes to the old one
        api.to_phone([["A", "B"]], True)
    api._config = config
    go.set()
    finish(api)
    assert done == [("One", True), ("Two", True), ("One", True)] and first == [["A", "One"]]
    assert api.status()["copy"]["result"] == {"copied": 3, "failed": []} and api.status()["copy"]["left"] == 0
    api.to_phone([["A", "One"]], True)  # finished: this is a new copy
    finish(api)
    assert len(done) == 4


def test_an_album_with_another_turn_is_still_left_after_the_first(tmp_path, make_audio, monkeypatch):
    api, left = make(tmp_path, make_audio), []
    at_home(api, monkeypatch)

    def upload(*args, **options):
        left.append(len(api._unfinished["pairs"]))
        if len(left) == 1:
            api.to_phone([["A", "One"]], True)
        return phone.CopyReport(verified=["x"])

    monkeypatch.setattr(phone, "upload", upload)
    api.to_phone([["A", "One"]], True)
    finish(api)
    assert left == [1, 1] and api.status()["copy"]["left"] == 0


def test_nothing_follows_a_copy_that_is_being_stopped(tmp_path, make_audio, monkeypatch):
    api, done = make(tmp_path, make_audio), []
    started, go = _slow_phone(api, monkeypatch, done)
    api.to_phone([["A", "One"]], True)
    assert started.wait(10)
    api.to_phone([["A", "Two"]], True)
    api.cancel()
    with pytest.raises(RuntimeError, match="busy"):
        api.to_phone([["A", "Three"]], True)
    go.set()
    finish(api)
    assert done == [("One", True)] and api.status()["copy"]["left"] == 0


def test_an_album_downloaded_during_a_copy_follows_it(tmp_path, make_audio, monkeypatch):
    api, done = make(tmp_path, make_audio), []
    api._config = replace(api._config, auto_copy="yes", phone_host="phone")
    started, go = _slow_phone(api, monkeypatch, done)
    api.to_phone([["A", "Old"]], api._config.remove_sent != "yes")
    assert started.wait(10)
    item = SimpleNamespace(got=True, resumed=False, saved=Album(Artist("A"), "New"), cancel=threading.Event())
    api._copy_when_done(item)
    go.set()
    finish(api)
    assert [album for album, _ in done] == ["Old", "New"]
    go.clear()
    api._copy_when_done(item)  # the first one: the next download does not wait for it
    assert len(done) == 2
    go.set()
    finish(api)
    assert len(done) == 3


@pytest.mark.parametrize("change", ["keep", "phone", "stop", "off"])
def test_an_album_that_cannot_follow_the_copy_goes_after_it(tmp_path, make_audio, monkeypatch, change):
    api, done = make(tmp_path, make_audio), []
    started, go = _slow_phone(api, monkeypatch, done)
    api._config = replace(api._config, auto_copy="yes", remove_sent="no")
    api.to_phone([["A", "One"]])
    assert started.wait(10)
    changes = {"keep": {"remove_sent": "yes"}, "phone": {"phone_host": "another"}, "off": {"auto_copy": "no"}}
    api.cancel() if change == "stop" else setattr(api, "_config", replace(api._config, **changes[change]))
    item = SimpleNamespace(got=True, resumed=False, saved=Album(Artist("A"), "Two"), cancel=threading.Event())
    worker = threading.Thread(target=api._copy_when_done, args=(item,))
    worker.start()
    time.sleep(0.05)
    go.set()
    worker.join(10)
    finish(api)
    assert done == [("One", True)] + [("Two", change != "keep")] * (change != "off")


def test_no_album_is_lost_when_it_is_asked_for_as_the_copy_ends(tmp_path, make_audio, monkeypatch):
    api, done = make(tmp_path, make_audio), []
    at_home(api, monkeypatch)
    monkeypatch.setattr(phone, "upload", lambda s, d, l, artist, album, **o: done.append(album) or phone.CopyReport(verified=["x"]))
    asked = []
    for n in range(150):
        with suppress(RuntimeError):  # refused is said; taken and then not copied is not
            api.to_phone([["A", str(n)]], True)
            asked.append(str(n))
        time.sleep(0.0005 * (n % 4))
    finish(api)
    assert sorted(done) == sorted(asked) and api.status()["copy"]["left"] == 0


def test_stop_also_forgets_what_was_left_from_before(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    at_home(api, monkeypatch)
    api._remember("phone", [["A", "Old"]], False)

    def upload(*args, **options):
        api.cancel()
        return phone.CopyReport()

    monkeypatch.setattr(phone, "upload", upload)
    api.to_phone([["A", "New"], ["A", "Newer"]], False)
    finish(api)
    assert api.status()["copy"]["left"] == 0


def test_an_automatic_copy_does_not_take_the_place_of_another_kind(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    at_home(api, monkeypatch)
    api._config = replace(api._config, auto_copy="yes")
    done = []
    monkeypatch.setattr(phone, "upload", lambda *args, **options: done.append(1) or phone.CopyReport(verified=["x"]))
    api._remember("computer", [["A", "Old"]], True)
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert not done and api._unfinished["pairs"] == [["A", "Old"]]


def test_a_copy_that_found_nothing_to_do_says_nothing(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    at_home(api, monkeypatch)
    monkeypatch.setattr(phone, "upload", lambda *args, **options: phone.CopyReport())  # its files left long ago
    api._remember("phone", [["A", "Old"]], False)
    api.phone_online()
    finish(api)
    copy = api.status()["copy"]
    assert (copy["left"], copy["running"], copy["result"]) == (0, False, None)


def test_a_copy_that_cannot_be_written_down_lets_go_of_the_phone(tmp_path, make_audio, monkeypatch):
    api = make(tmp_path, make_audio)
    at_home(api, monkeypatch)

    def full(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr("megam.gui.api._write", full)
    api.to_phone([["A", "One"]], True)
    finish(api)
    assert not api._phone_busy.locked() and "No space" in api.status()["copy"]["result"]["failed"][0]


def test_the_music_folder_is_chosen_from_the_disk_and_must_be_usable(tmp_path, make_audio, monkeypatch):
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "c.toml"))
    api = make(tmp_path, make_audio)
    asked = []
    api._ask_folder = lambda start: asked.append(start) or ("/chosen",)
    assert api.choose_folder() == "/chosen" and asked == [str(api._config.library_dir)]
    api._ask_folder = lambda start: None  # closed without choosing
    assert api.choose_folder() == ""
    before = api._config.library_dir
    (tmp_path / "file").write_text("")
    for unusable in ("music", str(tmp_path / "file" / "music")):
        with pytest.raises(RuntimeError, match="cannot be used"):
            api.save_settings(unusable, "", False)
        assert api._config.library_dir == before and not (tmp_path / "c.toml").exists()
    assert api.save_settings(str(tmp_path / "new" / "music"), "", False)["library_dir"].endswith("music")


def test_a_phone_that_does_not_answer_is_said_in_the_language_of_the_window(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._config = replace(api._config, phone_host="127.0.0.1:9", language="es")
    api._make_device = lambda config: Vlc(config.phone_host)
    api._t = Translator("es")
    api.to_phone([["A", "One"]], True)
    finish(api)
    assert api.status()["copy"]["result"]["failed"] == ["Teléfono no disponible: abre VLC y activa Compartir por WiFi"]
    for task in (api.sync, lambda: api.remove_files([["A", "One"]], True)):
        with pytest.raises(RuntimeError, match="Teléfono no disponible"):
            task()
    assert not api._phone_busy.locked()


def _search(tmp_path, make_audio, text, artists, of_album):
    metadata = FakeMetadata()
    asked = []
    metadata.search_artists = lambda q: asked.append(q) or [Artist(n, ref=n, fans=f) for n, f in artists.get(q, [])]
    metadata.artists_of_album = lambda q: [Artist(n, ref=n, disambiguation="an album") for n in of_album]
    api = make(tmp_path, make_audio)
    api._make_metadata = lambda config: metadata
    return [a["name"] for a in api.artists(text)], asked


@pytest.mark.parametrize("text, artists, of_album, shown", [
    # Deezer has the famous album's artist first: a small band called the same does not go before
    ("nevermind", [("Nirvana", 10**7), ("Nevermind", 56)], ["Nirvana", "Stuck"], ["Nirvana", "Nevermind", "Stuck"]),
    # and the album is looked for beside a band called so that few know
    ("Graceland", [("Graceland", 57), ("Other", 9)], ["Paul Simon"], ["Graceland", "Paul Simon", "Other"]),
    # a well-known artist is what was meant, even misspelled
    ("pink", [("P!nk", 10**7), ("Pink Floyd", 10**7)], ["Doja Cat"], ["P!nk", "Pink Floyd"]),
    ("metalica", [("Metallica", 10**7), ("Metalican", 2)], ["Cidinei"], ["Metallica", "Metalican"]),
    # namesakes stay together, but for those nobody follows
    ("Junip", [("Junip", 9000), ("Other", 9), ("JUNIP", 2000), ("junip", 3)], ["K1"],
     ["Junip", "JUNIP", "K1", "Other", "junip"]),
    ("low", [("Flow", 10**6), ("Low", 23099)], ["David Bowie"], ["Low", "David Bowie", "Flow"]),
    # typed in their own script, they come before songs called so
    ("방탄소년단", [("BTS", 10**6), ("Supreme Boi", 121)], ["K9theGr8"], ["BTS", "K9theGr8", "Supreme Boi"]),
    ("Mỹ Tâm", [("Other", 10**6)], ["With an album"], ["With an album", "Other"]),  # Latin letters, all of them
])
def test_what_the_search_puts_first(tmp_path, make_audio, text, artists, of_album, shown):
    assert _search(tmp_path, make_audio, text, {text: artists}, of_album)[0] == shown


def test_an_artist_with_an_album_of_that_name_too_is_shown_as_an_artist(tmp_path, make_audio):
    metadata, junip = FakeMetadata(), Artist("Junip", ref="1", disambiguation="9 fans", fans=9)
    metadata.search_artists = lambda q: [junip]
    metadata.artists_of_album = lambda q: [replace(junip, disambiguation="Junip")]
    api = make(tmp_path, make_audio)
    api._make_metadata = lambda config: metadata
    assert [a["note"] for a in api.artists("junip")] == ["9 fans"]


def test_a_name_in_another_alphabet_is_looked_for_in_ours_too(tmp_path, make_audio):
    found, asked = _search(tmp_path, make_audio, "океан ельзи", {"okean elzi": [("Okean Elzy", 9)]}, [])
    assert found == ["Okean Elzy"] and asked == ["океан ельзи", "okean elzi"]
    assert _search(tmp_path / "2", make_audio, "nobody", {}, [])[1] == ["nobody"]


def test_a_title_pasted_whole_is_looked_for_without_its_brackets(tmp_path, make_audio):
    found, asked = _search(tmp_path, make_audio, "Queen - Song (Official Video)", {"Queen - Song": [("Queen", 9)]}, [])
    assert found == ["Queen"] and asked[-1] == "Queen - Song"
    guess = {"Queen - Song (Audio)": [("Quentin", 9)]}  # Deezer's, of somebody else
    assert _search(tmp_path / "1", make_audio, "Queen - Song (Audio)", guess | {"Queen - Song": [("Queen", 9)]}, [])[0][0] == "Queen"
    assert _search(tmp_path / "3", make_audio, "Queen - Song (Audio)", guess, [])[0] == ["Quentin"]
    named = _search(tmp_path / "2", make_audio, "Sunn (O)", {"Sunn (O)": [("Sunn (O)", 9)]}, [])
    assert named == (["Sunn (O)"], ["Sunn (O)"])  # found as typed: no second search


def test_artists_found_stay_when_the_catalogue_then_refuses(tmp_path, make_audio):
    asked, metadata = [], FakeMetadata()

    def search(text):
        asked.append(text)
        if len(asked) > 1:
            raise MetadataError("over its limit")
        return [Artist("Quentin", ref="1", fans=9)]

    def refuses(text):
        raise MetadataError("over its limit")

    metadata.search_artists = search
    for albums, searches in ((lambda text: [], 2), (refuses, 1)):  # refused already: not asked again
        asked.clear()
        metadata.artists_of_album = albums
        api = make(tmp_path / str(searches), make_audio)
        api._make_metadata = lambda config: metadata
        assert [a["name"] for a in api.artists("Queen - Song (Audio)")] == ["Quentin"] and len(asked) == searches


def test_the_album_an_artist_was_found_by_is_marked(tmp_path, make_audio):
    metadata, artist = FakeMetadata(), Artist("Hers", ref="1", disambiguation="Her Album (Vol. II)")
    metadata.artists_of_album = lambda q: [artist]
    metadata.albums = lambda a: [Album(artist, title, ref=title) for title in ("Her Album (Vol. I)", "Her Album (Vol. II)")]
    api = make(tmp_path, make_audio)
    api._make_metadata = lambda config: metadata
    api.artists("her album")
    assert {a["title"]: a["wanted"] for a in api.albums(0)} == {"Her Album (Vol. I)": False, "Her Album (Vol. II)": True}


def test_a_notification_that_cannot_be_shown_stops_nothing(monkeypatch):
    for failure in (OSError("too many open files"), subprocess.TimeoutExpired("osascript", 10)):
        def run(*args, timeout, **kwargs):
            raise failure

        monkeypatch.setattr(gui_api.subprocess, "run", run)
        gui_api.notify_desktop("hello")


def test_an_album_that_fails_outside_its_download_does_not_stop_the_next(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    fetch, seen = api._fetch, []

    def first_breaks(item):
        seen.append(item.id)
        if item.id == seen[0]:
            raise ValueError("nobody foresaw this")
        return fetch(item)

    api._fetch = first_breaks
    api.artists("A")
    api.albums(0)
    api._start_worker = lambda start=api._start_worker: len(api._queue) == 2 and start()
    api.download([0], False)
    api._queue[0].album = replace(api._queue[0].album, title="Another")  # so that it is not the same one twice
    api.download([0], False)
    finish(api)
    items = api.status()["items"]
    assert [i["state"] for i in items] == ["failed", "done"] and items[0]["note"] == "nobody foresaw this"
    assert api._worker is None


def test_covers_with_no_answer_are_looked_for_again_the_same_day(tmp_path, make_audio, monkeypatch):
    api, asked, online = make(tmp_path, make_audio), [], []

    def cover(artist, album):
        asked.append(album)
        if album == "Odd":
            raise TypeError("an answer nobody expected")
        if not online:
            raise OSError("no answer")

    monkeypatch.setattr(gui_api, "album_cover", cover)
    monkeypatch.setattr(gui_api.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(gui_api.threading, "Thread", lambda target, daemon: SimpleNamespace(start=target))
    api.library = lambda: [{"artist": "A", "album": name} for name in ("Odd", "1", "2", "3", "4")]
    api.look_for_covers()
    assert asked == ["Odd", "1", "2", "3"]  # no internet: no use in going on
    asked.clear()
    online.append(1)
    api.look_for_covers()
    api.look_for_covers()  # not twice the same day
    assert asked == ["Odd", "1", "2", "3", "4"]


def test_the_albums_shown_have_those_the_list_leaves_out(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api.artists("A")
    api._metadata.with_unlisted = lambda artist, listed: [*listed, replace(ALBUM, title="Left out")]
    assert [a["title"] for a in api.albums(0)] == [ALBUM.title, "Left out"]
