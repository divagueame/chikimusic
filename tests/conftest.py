import shutil
import subprocess
from contextlib import nullcontext

import pytest


@pytest.fixture
def make_audio(tmp_path):
    """Write a tiny real audio file; the extension picks the format."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    def make(name):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            # -y: a test may write the same file twice, which newer ffmpeg reports as an error
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi","-i", "anullsrc=r=48000", "-t", "0.2", path],
            check=True,
        )
        return path

    return make


@pytest.fixture
def vlc():
    from tests.fake_vlc import FakeVlc

    server = FakeVlc()
    yield server
    server.close()


@pytest.fixture(autouse=True)
def own_config(monkeypatch, tmp_path):
    """Never the settings of whoever runs the tests: they could fail on them, or write over them."""
    monkeypatch.setattr("megam.config.DEFAULT_PATH", str(tmp_path / "config.toml"))


@pytest.fixture(autouse=True)
def english(monkeypatch):
    """Tests read the window's messages; the computer running them may speak anything."""
    monkeypatch.setattr("megam.gui.i18n.system_language", lambda: "en")


@pytest.fixture(autouse=True)
def online(monkeypatch):
    """Whether there is internet is asked for real when a download fails."""
    monkeypatch.setattr("megam.gui.api._online", lambda: True, raising=False)


@pytest.fixture(autouse=True)
def may_sleep(monkeypatch):
    """Tests do not keep the computer awake; test_awake.py asks it for real."""
    monkeypatch.setattr("megam.gui.api.awake", nullcontext)
