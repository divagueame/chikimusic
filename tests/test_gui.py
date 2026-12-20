from pathlib import Path

import pytest

from megam import config as settings
from megam.adapters.vlc import Vlc
from megam.config import Config
from megam.domain.models import Candidate, SourceTrack
from megam.gui.api import Api
from megam.gui.app import page
from tests.fakes import FakeCover, FakeMetadata
from tests.test_tui import ALBUM, ARTIST, Source, Track


def make(tmp_path, make_audio, vlc=None, opened=None, tracks=("One",)):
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
    )


def test_search_download_open_and_copy(tmp_path, make_audio, vlc):
    opened = []
    api = make(tmp_path, make_audio, vlc, opened)
    assert api.artists("A")[0]["name"] == "A"
    assert api.albums(0)[0]["have"] == []
    assert api.album_size(0) == 1
    api.download([0], False)
    (item,) = api.status()["items"]
    assert (item["state"], item["done"], item["total"]) == ("done", 1, 1)
    api.open_folder()
    assert [p.name for p in opened[0].iterdir()] == ["01 - One.m4a"]
    assert api.queued() == [["A", "B [Deluxe]"]]
    assert api.to_phone(api.queued(), True) == {"copied": 1, "failed": []}
    assert len(vlc.files) == 1 and list(opened[0].iterdir())
    assert api.library() == [{"artist": "A", "album": "B [Deluxe]", "computer": 1, "phone": 1}]
    assert api.albums(0)[0]["have"] == ["computer", "phone"]


def test_an_unsure_album_waits_for_a_choice(tmp_path, make_audio):
    api = make(tmp_path, make_audio, tracks=("One", "Two"))  # the playlist has only One
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    assert api.status()["items"][0]["state"] == "choose"
    assert not list((tmp_path / "music").rglob("*.m4a"))
    assert api.options(0)[0]["tracks"] == "1/2"
    api.pick(0, 0)
    item = api.status()["items"][0]
    assert item["state"] == "done" and "1 could not" in item["note"]


def test_only_one_task_at_a_time(tmp_path, make_audio):
    api = make(tmp_path, make_audio)
    api._busy.acquire()
    with pytest.raises(RuntimeError, match="wait"):
        api.artists("A")


def test_settings_are_saved_beside_the_others(tmp_path, make_audio, monkeypatch):
    path = tmp_path / "c.toml"
    path.write_text('contact = "me"\nphone_host = "old"\n')
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    api = make(tmp_path, make_audio)
    shown = api.save_settings('~/My "music"', "", True)
    assert shown["small"] and shown["phone_host"] == ""
    saved = settings.load({"MEGAM_CONFIG": str(path)})
    assert saved.contact == "me" and saved.phone_host is None
    assert saved.library_dir == Path.home() / 'My "music"'


def test_the_page_is_self_contained():
    text = page()
    assert "/*CSS*/" not in text and "//JS" not in text and "pywebviewready" in text
