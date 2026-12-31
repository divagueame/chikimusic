import hashlib
import io
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from megam.adapters import releases, updater
from megam.adapters.musicbrainz import MetadataError

NAME = "ChikiMusic-windows-x64.zip" if sys.platform == "win32" else f"ChikiMusic-mac-{releases.platform.machine()}.dmg"


def github(data, digest=None):
    digest = digest or "sha256:" + hashlib.sha256(data).hexdigest()
    return lambda url, headers: (200, {"assets": [{"name": "other", "digest": "sha256:0"}, {"name": NAME, "digest": digest}]})


class Answer(io.BytesIO):
    headers = {"Content-Length": "3"}


@pytest.fixture
def app(tmp_path):
    app = tmp_path / "Música [mía] & 'co'" / ("ChikiMusic" if sys.platform == "win32" else "ChikiMusic.app")
    app.mkdir(parents=True)
    (app / "old").touch()
    return app


def prepare(app, monkeypatch, fetch, check=lambda: None):
    asked, told = [], []
    monkeypatch.setattr(updater, "_unpack", lambda package, stage: package)
    monkeypatch.setattr(updater.subprocess, "run", lambda command, **options: (asked.append(command[1:]), check()))
    updater.prepare("0.4.0", app, lambda *a: told.append(a), fetch, lambda url, timeout: asked.append(url) or Answer(b"new"))
    return asked, told


def test_the_release_is_downloaded_checked_and_tried(app, monkeypatch):
    asked, told = prepare(app, monkeypatch, github(b"new"))
    assert asked == [f"https://github.com/divagueame/chikimusic/releases/download/v0.4.0/{NAME}", ["--check", "0.4.0"]]
    assert told == [(3, 3)] and (app / "old").exists() and updater._stage(app).is_dir()


def fails():
    raise subprocess.CalledProcessError(1, "new")


@pytest.mark.parametrize(("fetch", "check", "error"), [
    (github(b"another"), lambda: None, MetadataError),  # not what GitHub says it is
    (github(b"new", "md5:1"), lambda: None, MetadataError),
    (lambda url, headers: (404, {}), lambda: None, MetadataError),
    (github(b"new"), fails, subprocess.CalledProcessError),  # does not start
])
def test_a_release_that_is_not_right_leaves_the_app_as_it_was(app, monkeypatch, fetch, check, error):
    with pytest.raises(error):
        prepare(app, monkeypatch, fetch, check)
    assert (app / "old").exists() and not updater._stage(app).exists()


def test_only_the_packaged_app_where_it_may_be_replaced(tmp_path, monkeypatch):
    assert updater.place() is None
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater, "sys", SimpleNamespace(frozen=True, platform="darwin", executable=""))
    for folder, ours in (("Applications", True), ("AppTranslocation", False)):
        program = tmp_path / folder / "ChikiMusic.app/Contents/MacOS/ChikiMusic"
        program.parent.mkdir(parents=True)
        updater.sys.executable = str(program)
        assert updater.place() == (program.resolve().parents[2] if ours else None)
    monkeypatch.setattr(updater, "_writable", lambda folder: False)
    updater.sys.executable = str(tmp_path / "Applications/ChikiMusic.app/Contents/MacOS/ChikiMusic")
    assert updater.place() is None


@pytest.mark.parametrize("complete", [True, False])
def test_the_app_is_swapped_once_the_process_ends_or_stays(app, complete):
    """With the real script; `complete` False: the new one is not there, so the old one is put back."""
    stage = updater._stage(app)
    windows = sys.platform == "win32"
    new = stage / ("new" if windows else "new.app")
    for folder, what in ((app, "old"), (new, "new")):
        if folder == new and not complete:
            stage.mkdir()
            continue
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "ChikiMusic.exe").write_text(what)
        (folder / "_internal").mkdir()
    (app / "mine.txt").touch()
    running = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    updater.swap(app, running.pid, reopen=False)
    updater.swap(app, running.pid, reopen=False)  # the second finds it taken
    time.sleep(1)
    assert (app / "ChikiMusic.exe").read_text() == "old"  # still open
    running.communicate(b"\n")
    for _ in range(600):
        if not stage.exists():
            break
        time.sleep(0.1)
    assert (app / "ChikiMusic.exe").read_text() == ("new" if complete else "old") and (app / "_internal").is_dir()
    assert not stage.exists() and (app / "mine.txt").exists() == (windows or not complete)  # the user's own, on Windows
