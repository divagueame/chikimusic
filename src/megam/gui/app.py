"""The window. All it does is show the page with the `Api` behind it."""

from pathlib import Path

import webview

from megam.config import Config

from .api import Api


def page() -> str:
    """The page with its style and script inside: nothing to serve."""
    here = Path(__file__).parent
    read = lambda name: (here / name).read_text(encoding="utf-8")
    return read("page.html").replace("/*CSS*/", read("page.css")).replace("//JS", read("page.js"))


def create(api: Api, **options):
    return webview.create_window(
        "Mega Music", html=page(), js_api=api,
        width=980, height=720, min_size=(640, 480), **options,
    )


def run(config: Config) -> None:
    create(Api(config))
    webview.start()
