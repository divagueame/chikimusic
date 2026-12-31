from unittest.mock import MagicMock
from megam.gui import app
from megam.config import Config
import os
import plistlib
import runpy
import sys
from pathlib import Path

import pytest

from megam.gui import install


@pytest.mark.skipif(sys.platform == "win32", reason="the app bundle is a Mac thing")
def test_the_app_bundle_starts_the_window_with_the_current_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/opt/x y/bin")
    app = install.install(tmp_path, icon=lambda target: target.write_bytes(b"icns"))
    launcher = (app / "Contents/MacOS/launcher")
    assert "PATH='/opt/x y/bin'" in launcher.read_text() and "-m megam.cli gui" in launcher.read_text()
    assert launcher.stat().st_mode & 0o111
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleName"] == "ChikiMusic"
    assert install.install(tmp_path, icon=lambda target: None) == app  # ours: replaced


def test_another_app_of_that_name_is_left_alone(tmp_path):
    (tmp_path / "ChikiMusic.app").mkdir()
    with pytest.raises(FileExistsError):
        install.install(tmp_path, icon=lambda target: None)


def test_only_one_window_at_a_time(tmp_path):
    from megam.gui.app import only_one

    first = only_one(tmp_path / "m.db")
    assert first and only_one(tmp_path / "m.db") is None
    first.close()
    assert only_one(tmp_path / "m.db")


def test_closing_the_window_ends_the_process(tmp_path, monkeypatch):
    """A reply on its way to the closed window would otherwise keep it, and its lock, for ever."""
    ended = []
    monkeypatch.setattr(app, "create", lambda api: MagicMock())
    monkeypatch.setattr(app.webview, "start", lambda *a, **kw: None)
    monkeypatch.setattr(app.sys, "platform", "linux")
    monkeypatch.setattr(app.os, "_exit", ended.append)
    app.run(Config(tmp_path / "music", tmp_path / "m.db"))
    assert ended == [0]


@pytest.mark.parametrize("platform, stops", [("linux", 1), ("win32", 0)])
def test_the_player_is_stopped_on_close_only_where_it_outlives_the_window(tmp_path, monkeypatch, platform, stops):
    window = MagicMock()
    closed = window.events.closed
    monkeypatch.setattr(app, "create", lambda api: window)
    monkeypatch.setattr(app.webview, "start", lambda *a, **kw: None)
    monkeypatch.setattr(app.sys, "platform", platform)
    monkeypatch.setattr(app.os, "_exit", lambda code: None)
    app.run(Config(tmp_path / "music", tmp_path / "m.db"))
    assert closed.__iadd__.call_count == stops


@pytest.mark.parametrize("wrong, said", [("quality = 'best", "config.toml"), ("", "the database is locked")])
def test_what_keeps_the_packaged_app_from_opening_is_shown(tmp_path, monkeypatch, wrong, said):
    from megam.gui import app

    settings, shown = tmp_path / "config.toml", []
    settings.write_text(wrong, encoding="utf-8")
    for name, value in {"MEGAM_CONFIG": settings, "HOME": tmp_path, "LOCALAPPDATA": tmp_path}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("PATH", os.environ["PATH"])  # the app puts its own before it
    monkeypatch.setattr(sys, "argv", ["ChikiMusic"])
    for stream in ("stdout", "stderr"):
        monkeypatch.setattr(sys, stream, getattr(sys, stream))  # they go to the log

    def locked(config):
        raise OSError("the database is locked")

    monkeypatch.setattr(app, "run", locked)
    monkeypatch.setattr(app, "alert", shown.append)
    with pytest.raises(SystemExit) as ended:
        runpy.run_path(str(Path(__file__).parents[1] / "packaging" / "main.py"))
    assert ended.value.code == 1 and len(shown) == 1 and said in shown[0]
