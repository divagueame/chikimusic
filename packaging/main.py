"""What runs when the packaged ChikiMusic is opened. `--selftest` checks the package."""

import logging
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

BUNDLE = Path(getattr(sys, "_MEIPASS", "."))
# ffmpeg and deno come inside the app: a friend's computer has neither
os.environ["PATH"] = f"{BUNDLE / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"

from megam import __version__  # noqa: E402
from megam import config as settings  # noqa: E402
from megam.gui.app import alert, create, quit_now, run  # noqa: E402


def log_file() -> Path:
    if sys.platform == "win32":
        path = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChikiMusic" / "ChikiMusic.log"
    else:
        path = Path.home() / "Library" / "Logs" / "ChikiMusic.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def selftest() -> int:
    """Network and a hidden window: one short video is downloaded into a temporary folder.

    `--no-download` leaves the video out: YouTube refuses build servers.
    """
    import faulthandler

    import webview

    from megam.adapters.deezer import DeezerCatalog
    from megam.cli import common
    from megam.config import Config
    from megam.domain.models import SourceTrack
    from megam.gui.api import Api

    # a step that hangs must say where, not wait for ever
    sys.stdout.reconfigure(line_buffering=True)
    faulthandler.dump_traceback_later(240, exit=True)
    for tool in ("ffmpeg", "deno"):
        found = shutil.which(tool)
        assert found and Path(found).is_relative_to(BUNDLE), f"{tool}: {found}"
        print(tool, "ok")
    assert DeezerCatalog().search_artists("Radiohead"), "no artists"
    print("catalogue ok")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:  # the window may still be writing
        config = Config(Path(folder) / "music", Path(folder) / "m.db", quality="small")
        if "--no-download" not in sys.argv:
            video = SourceTrack("https://www.youtube.com/watch?v=jNQXAC9IVRw", "test", 19)
            got = common.make_source(config).download(video, Path(folder), lambda: False)
            print("download ok:", got.codec, got.bitrate, got.path.stat().st_size, "bytes")
        window, seen = create(Api(config), hidden=True), []

        def look():
            import time

            try:
                window.events.loaded.wait(120)  # the first one of a busy build server can take long
                for _ in range(50):
                    time.sleep(0.2)
                    if text := window.evaluate_js("document.getElementById('content').innerText"):
                        seen.append(text)
                        break
            finally:
                window.destroy()

        webview.start(look)
    assert seen, "the window stayed empty"
    print("window ok:", seen[0].replace("\n", " "))
    quit_now()


def main() -> int:
    if sys.argv[1:2] == ["--check"]:  # an older one asks before it gives way to this one
        return 0 if sys.argv[2:] == [__version__] else 1
    testing = "--selftest" in sys.argv
    # a Windows app has no console at all: what it says goes to the log, tests too
    if not testing or sys.stdout is None or sys.platform == "win32":
        sys.stdout = sys.stderr = log_file().open("a", encoding="utf-8", buffering=1)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if testing:
        return selftest()
    try:
        run(settings.load(must_exist=False))
    except Exception as error:  # without a console nor a window, it would just not open
        traceback.print_exc()
        alert(str(error) or type(error).__name__)
        return 1
    return 0


sys.exit(main())
