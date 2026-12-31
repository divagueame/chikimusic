"""The window. All it does is show the page with the `Api` behind it."""

import os
import subprocess
import sys
from functools import partial
from pathlib import Path

import webview

from megam.config import Config

from .api import Api, notify_desktop
from .i18n import Translator
from .page_player import PagePlayer


NAME = "ChikiMusic"
HERE = Path(__file__).parent


def page() -> str:
    """The page with its style and script inside: nothing to serve."""
    read = lambda name: (HERE / name).read_text(encoding="utf-8")
    return (
        read("page.html")
        .replace("<!--LOGO-->", read("logo.svg"))
        .replace("/*CSS*/", read("page.css"))
        .replace("//JS", read("page.js"))
    )


def create(api: Api, **options):
    return webview.create_window(
        NAME, html=page(), js_api=api,
        width=980, height=720, min_size=(640, 480), **options,
    )


def set_icon() -> None:
    """In the Dock and the app switcher, where an unpackaged app would show Python's."""
    from AppKit import NSApplication, NSImage

    icon = NSImage.alloc().initWithContentsOfFile_(str(HERE / "logo.svg"))
    NSApplication.sharedApplication().setApplicationIconImage_(icon)


def only_one(db_path: Path):
    """An open file to keep while the window is, or None if one is already open.

    Two windows would work through the same queue at once.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    held = db_path.with_suffix(".gui.lock").open("w")
    try:
        try:
            import fcntl
        except ImportError:  # Windows
            import msvcrt

            msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        held.close()
        return None
    return held


def quit_now(code: int = 0) -> None:
    """End the process once the window has closed.

    A reply still on its way to the page waits for ever for a window that is gone, and Python
    would wait for it: the app would linger unseen, holding the lock that says it is open.
    Downloads and copies run in daemon threads, which stop at exit either way.
    """
    sys.stdout.flush()
    os._exit(code)


def alert(text: str) -> None:
    """A box to read and close: there is no window to say it in."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x40)
    elif sys.platform == "darwin":
        script = f'display alert "{NAME}" message (item 1 of argv)'  # the text as an argument, never in the script
        subprocess.run(["osascript", "-e", "on run argv", "-e", script, "-e", "end run", text], check=False, capture_output=True)


def run(config: Config) -> None:
    held = only_one(config.db_path)
    if not held:
        said = Translator(config.language)("It is already open.")
        notify_desktop(said)
        if sys.platform == "win32":  # which has no such notification yet
            alert(said)
        print("ChikiMusic is already open")
        return
    api = Api(config)
    window = create(api)
    window.events.closing += api.note_player  # the song and the point, for next time
    api._close = window.destroy
    api._ask_folder = lambda start: window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
    if sys.platform == "win32":
        api._start_player = partial(PagePlayer, window)
    else:  # on Windows the sound goes with the window, and stopping would call into it as it closes
        window.events.closed += api.quit_player
    if sys.platform != "darwin":  # elsewhere the packaged app carries its icon
        # in a private window the system hides what is playing from its media panel; the price is
        # a browser profile kept on disk, where the page itself stores nothing
        webview.start(private_mode=False)
    else:
        from Foundation import NSBundle
        from PyObjCTools import AppHelper

        NSBundle.mainBundle().infoDictionary()["CFBundleName"] = NAME
        webview.start(lambda: AppHelper.callAfter(set_icon))
    quit_now()
