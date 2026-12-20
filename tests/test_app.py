import plistlib
import sys

import pytest

from megam.gui import install


def test_the_app_bundle_starts_the_window_with_the_current_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/opt/x y/bin")
    app = install.install(tmp_path, icon=lambda target: target.write_bytes(b"icns"))
    launcher = (app / "Contents/MacOS/launcher")
    assert "PATH='/opt/x y/bin'" in launcher.read_text() and "-m megam.cli gui" in launcher.read_text()
    assert launcher.stat().st_mode & 0o111
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleName"] == "Mega Music"
    assert install.install(tmp_path, icon=lambda target: None) == app  # ours: replaced


def test_another_app_of_that_name_is_left_alone(tmp_path):
    (tmp_path / "Mega Music.app").mkdir()
    with pytest.raises(FileExistsError):
        install.install(tmp_path, icon=lambda target: None)


@pytest.mark.skipif(sys.platform == "win32", reason="no lock there yet")
def test_only_one_window_at_a_time(tmp_path):
    from megam.gui.app import only_one

    first = only_one(tmp_path / "m.db")
    assert first and only_one(tmp_path / "m.db") is None
    first.close()
    assert only_one(tmp_path / "m.db")
