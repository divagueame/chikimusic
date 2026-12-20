"""The window. All it does is show the page with the `Api` behind it."""

import sys
from pathlib import Path

import webview

from megam.config import Config

from .api import Api


NAME = "Mega Music"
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


def run(config: Config) -> None:
    create(Api(config))
    if sys.platform != "darwin":  # elsewhere the packaged app carries its icon
        return webview.start()
    from Foundation import NSBundle
    from PyObjCTools import AppHelper

    NSBundle.mainBundle().infoDictionary()["CFBundleName"] = NAME
    webview.start(lambda: AppHelper.callAfter(set_icon))
