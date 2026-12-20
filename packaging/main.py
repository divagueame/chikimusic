"""What runs when the packaged ChikiMusic is opened. `--selftest` checks the package."""

import os
import shutil
import sys
import tempfile
from pathlib import Path

BUNDLE = Path(getattr(sys, "_MEIPASS", "."))
# ffmpeg and deno come inside the app: a friend's computer has neither
os.environ["PATH"] = f"{BUNDLE / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"

from megam import config as settings  # noqa: E402
from megam.gui.api import notify_desktop  # noqa: E402
from megam.gui.app import create, quit_now, run  # noqa: E402


def selftest() -> int:
    """Network and a hidden window: one short video is downloaded into a temporary folder."""
    import faulthandler

    import webview

    from megam.adapters.deezer import DeezerCatalog
    from megam.cli import common
    from megam.config import Config
    from megam.domain.models import SourceTrack
    from megam.gui.api import Api

    # a step that hangs must say where, not wait for ever
    sys.stdout.reconfigure(line_buffering=True)
    faulthandler.dump_traceback_later(180, exit=True)
    for tool in ("ffmpeg", "deno"):
        found = shutil.which(tool)
        assert found and Path(found).is_relative_to(BUNDLE), f"{tool}: {found}"
        print(tool, "ok")
    assert DeezerCatalog().search_artists("Radiohead"), "no artists"
    print("catalogue ok")
    with tempfile.TemporaryDirectory() as folder:
        config = Config(Path(folder) / "music", Path(folder) / "m.db", quality="small")
        video = SourceTrack("https://www.youtube.com/watch?v=jNQXAC9IVRw", "test", 19)
        got = common.make_source(config).download(video, Path(folder), lambda: False)
        print("download ok:", got.codec, got.bitrate, got.path.stat().st_size, "bytes")
        window, seen = create(Api(config), hidden=True), []

        def look():
            import time

            for _ in range(50):
                time.sleep(0.2)
                if text := window.evaluate_js("document.getElementById('content').innerText"):
                    seen.append(text)
                    break
            window.destroy()

        webview.start(look)
    assert seen, "the window stayed empty"
    print("window ok:", seen[0].replace("\n", " "))
    quit_now()


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    log = Path.home() / "Library" / "Logs" / "ChikiMusic.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    sys.stdout = sys.stderr = log.open("a", buffering=1)
    try:
        run(settings.load(must_exist=False))
    except settings.ConfigError as error:
        notify_desktop(str(error))
        return 1
    return 0


sys.exit(main())
