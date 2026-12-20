"""Pictures of the window for the website, in every language, with real names and drawn covers
(the real covers are not ours to publish).

    uv run python packaging/screenshots.py ../mega-music-site/public/shots
"""

import base64
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from megam.gui.app import page
from megam.gui.i18n import LANGUAGES, Translator

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def cover(a: str, b: str, x: int) -> str:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><linearGradient id="g" x2="1" y2="1">'
        f'<stop stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient>'
        f'<rect width="100" height="100" fill="url(#g)"/><circle cx="{x}" cy="34" r="16" fill="#fff" opacity=".6"/>'
        f'<path d="M0 78 Q{x} 52 100 74V100H0Z" fill="#000" opacity=".18"/></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


# (title, year, two colours and a spot for the drawn cover, songs) of one artist
ALBUMS = [
    ("OK Computer", 1997, "#2f4bff", "#22d3ee", 68, 12),
    ("Kid A", 2000, "#ff5a36", "#f59e0b", 30, 10),
    ("In Rainbows", 2007, "#10a37f", "#0ea5e9", 55, 10),
    ("The Bends", 1995, "#8b5cf6", "#ec4899", 74, 12),
    ("Amnesiac", 2001, "#0f172a", "#38bdf8", 40, 11),
]


def script(language: str, scene: str) -> str:
    t = Translator(language)
    albums = [
        {"title": title, "year": year, "type": "Album", "cover": cover(a, b, x), "have": []}
        for title, year, a, b, x, _ in ALBUMS
    ]
    songs = t("{n} songs", n=12)
    items = [
        {"id": 1, "artist": "Radiohead", "title": "OK Computer", "cover": albums[0]["cover"],
         "state": "done", "note": songs, "done": 12, "total": 12, "local": False},
        {"id": 2, "artist": "Radiohead", "title": "Kid A", "cover": albums[1]["cover"],
         "state": "downloading", "note": "Idioteque", "done": 6, "total": 10, "local": False},
        {"id": 3, "artist": "Radiohead", "title": "In Rainbows", "cover": albums[2]["cover"],
         "state": "waiting", "note": "", "done": 0, "total": 0, "local": False},
    ]
    library = [
        {"artist": artist, "album": album, "computer": computer, "phone": phone, "both": min(computer, phone)}
        for artist, album, computer, phone in (
            ("Radiohead", "OK Computer", 12, 0), ("Rosalía", "El mal querer", 11, 11),
            ("Daft Punk", "Discovery", 14, 14), ("Manu Chao", "Clandestino", 0, 16),
            ("Gorillaz", "Demon Days", 0, 15),
        )
    ]
    data = {
        "items": items if scene == "downloads" else [],
        "player": {"title": "Malamente", "artist": "Rosalía", "seconds": 214, "elapsed": 81,
                   "paused": False, "first": False, "last": False} if scene == "library" else None,
        "settings": {"library_dir": "", "phone_host": "my-iphone.local", "small": True, "auto_copy": False,
                     "ffmpeg": True, "language": language, "lang": language, "languages": LANGUAGES,
                     "words": t.words},
        "albums": albums, "sizes": [a[5] for a in ALBUMS], "library": library,
        "artists": [{"name": "Radiohead", "note": "", "picture": albums[0]["cover"]}],
    }
    click = {
        "albums": "$('artist').value='Radiohead';$('find').requestSubmit();"
                  "setTimeout(()=>{document.querySelector('.card').click();"
                  "setTimeout(()=>document.activeElement.blur(),300)},300)",
        "library": "$('go-library').click()",
        "downloads": "$('go-downloads').click()",
    }[scene]
    return f"""<script>
const demo = {json.dumps(data)};
window.pywebview = {{ api: new Proxy({{
  status: async () => ({{items: demo.items, copy: {{running:false}}, playing: null, player: demo.player, blocked: "", text: ""}}),
  settings: async () => demo.settings, library: async () => demo.library, phone_online: async () => true,
  artists: async () => demo.artists, albums: async () => demo.albums, album_size: async i => demo.sizes[i],
}}, {{get: (target, key) => target[key] ?? (async () => null)}}) }};
addEventListener("load", () => {{
  dispatchEvent(new Event("pywebviewready"));
  setTimeout(() => {{ {click} }}, 900);
}});
</script>"""


def main(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        for language in LANGUAGES:
            for scene in ("albums", "library", "downloads"):
                html = Path(work) / f"{language}-{scene}.html"
                html.write_text(page().replace("<style>", script(language, scene) + "<style>", 1))
                subprocess.run(
                    [CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={work}/chrome",
                     "--hide-scrollbars", "--window-size=1000,660", "--force-device-scale-factor=1.6",
                     "--virtual-time-budget=4000", f"--screenshot={target / f'{language}-{scene}.png'}",
                     html.as_uri()],
                    check=True, capture_output=True, timeout=60,
                )
            print(language, "ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
