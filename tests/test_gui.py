from pathlib import Path

import pytest

from megam import config as settings
from megam.adapters.vlc import Vlc
from megam.config import Config
from megam.gui.api import Api
from tests.fakes import FakeCover, FakeMetadata
from tests.test_tui import ALBUM, ARTIST, Source, Track


def make(tmp_path, make_audio, vlc=None, opened=None):
    config = Config(
        library_dir=tmp_path / "music",
        db_path=tmp_path / "m.db",
        phone_host=vlc.host if vlc else None,
    )
    source = Source(make_audio("a.m4a"))
    return Api(
        config,
        metadata=lambda c: FakeMetadata([ARTIST], [ALBUM], [Track("One", 1, duration=1)]),
        source=lambda c: source,
        cover=lambda c: FakeCover(),
        device=lambda c: Vlc(vlc.host),
        open_folder=(opened if opened is not None else []).append,
    )


def test_search_download_open_and_copy(tmp_path, make_audio, vlc):
    opened = []
    api = make(tmp_path, make_audio, vlc, opened)
    assert api.artists("A")[0]["name"] == "A"
    assert api.albums(0)[0]["title"] == "B [Deluxe]"
    assert api.playlists(0)[0]["tracks"] == "1/1"
    result = api.download(0)
    assert result["downloaded"] == 1 and result["phone"]
    api.open_folder()
    assert [p.name for p in opened[0].iterdir()] == ["01 - One.m4a"]
    assert api.to_phone(True) == {"copied": 1, "failed": []}
    assert len(vlc.files) == 1 and list(opened[0].iterdir())
    assert api.messages(0)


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
