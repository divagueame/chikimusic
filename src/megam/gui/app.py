"""The window. All it does is show `page.html` with the `Api` behind it."""

from pathlib import Path

import webview

from megam.config import Config

from .api import Api


def create(api: Api, **options):
    page = Path(__file__).with_name("page.html").read_text(encoding="utf-8")
    return webview.create_window("megam", html=page, js_api=api, width=900, height=700, **options)


def run(config: Config) -> None:
    create(Api(config))
    webview.start()
