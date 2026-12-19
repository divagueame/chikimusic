import shutil
import subprocess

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
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000", "-t", "0.2", path],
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
