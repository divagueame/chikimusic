import os
import subprocess
import sys
from contextlib import contextmanager

import pytest

from megam.adapters.awake import awake

from .test_gui import finish, make


@pytest.mark.skipif(sys.platform != "darwin", reason="asks the Mac")
def test_the_mac_is_told_not_to_sleep_and_then_that_it_may():
    def held():
        return subprocess.run(["pgrep", "-f", f"caffeinate -i -w {os.getpid()}"], capture_output=True).returncode == 0

    with awake():
        assert held()
    assert not held()


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_is_told_not_to_sleep_and_then_that_it_may():
    import ctypes

    def before(state):
        return ctypes.windll.kernel32.SetThreadExecutionState(state) & 0xFFFFFFFF  # it says what it was

    with awake():
        assert before(0x80000001) == 0x80000001
    assert before(0x80000000) == 0x80000000


@pytest.fixture
def holding(monkeypatch):
    now = []

    @contextmanager
    def held():
        now.append(1)
        yield
        now.pop()

    monkeypatch.setattr("megam.gui.api.awake", held)
    return now


def test_it_stays_awake_while_downloading_but_not_while_there_is_no_internet(tmp_path, make_audio, monkeypatch, holding):
    api = make(tmp_path, make_audio)
    source, seen, there = api._make_source(None), [], []
    good, wait = source.download, api._resume.wait

    def download(*args):
        seen.append(("downloading", bool(holding)))
        if not there:
            raise OSError("no route to host")
        return good(*args)

    def waiting(seconds):
        seen.append(("waiting", bool(holding)))
        there.append(1)

    source.download, api._resume.wait = download, waiting
    monkeypatch.setattr("megam.gui.api._online", lambda: bool(there))
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    assert seen == [("downloading", True), ("waiting", False), ("downloading", True)] and not holding


def test_it_stays_awake_while_copying(tmp_path, make_audio, vlc, holding):
    api = make(tmp_path, make_audio, vlc)
    seen, copy = [], api._copy
    api._copy = lambda *args: (seen.append(bool(holding)), copy(*args))[1]
    api.artists("A")
    api.albums(0)
    api.download([0], False)
    finish(api)
    api.to_phone([["A", "B [Deluxe]"]])
    api._copier.join(30)
    assert seen == [True] and not holding
