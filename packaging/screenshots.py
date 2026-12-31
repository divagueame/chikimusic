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


def cover(a: str, b: str, shape: str) -> str:
    """A flat two-colour sleeve."""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<rect width="100" height="100" fill="{a}"/><g fill="{b}">{shape}</g></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


# (title, year, paper, ink, drawing, songs) of one artist
ALBUMS = [
    ("OK Computer", 1997, "#e8e4da", "#1f3a8a", '<path d="M0 70L40 30L100 82V100H0Z"/>', 12),
    ("Kid A", 2000, "#17130a", "#e8e4da", '<path d="M8 80L34 24L52 62L68 38L94 80Z"/>', 10),
    ("In Rainbows", 2007, "#ff4d2e", "#ffd84d", '<path d="M0 20h100v9H0zM0 42h100v9H0zM0 64h100v9H0z"/>', 10),
    ("The Bends", 1995, "#1f6f5b", "#f2b8a2", '<circle cx="50" cy="50" r="30"/>', 12),
    ("Amnesiac", 2001, "#8c1c13", "#17130a", '<path d="M22 14h56v72H22z"/>', 11),
]


def script(language: str, scene: str) -> str:
    t = Translator(language)
    albums = [
        {"index": i, "title": title, "year": year, "type": "Album", "cover": cover(a, b, shape), "have": []}
        for i, (title, year, a, b, shape, _) in enumerate(ALBUMS)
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
        {"artist": artist, "album": album, "computer": computer, "phone": phone, "both": min(computer, phone),
         "computer_size": 0 if phone else computer * 1_500_000, "phone_size": phone * 1_500_000,
         "computer_total": computer * 1_500_000, "missing": 1 if album == "Demon Days" else 0, "songs": 16}
        for artist, album, computer, phone in (
            ("Radiohead", "OK Computer", 12, 0), ("Rosalía", "El mal querer", 11, 11),
            ("Daft Punk", "Discovery", 14, 14), ("Manu Chao", "Clandestino", 0, 16),
            ("Gorillaz", "Demon Days", 0, 15),
        )
    ]
    sleeves = {f"Radiohead|{a['title']}": a["cover"] for a in albums}
    for (key, look) in (
        ("Rosalía|El mal querer", ("#b3122b", "#f4d9c6", '<circle cx="50" cy="42" r="24"/><path d="M20 100a30 30 0 0 1 60 0z"/>')),
        ("Daft Punk|Discovery", ("#111118", "#d9d9e3", '<path d="M14 38h72v24H14z"/>')),
        ("Manu Chao|Clandestino", ("#e8a21a", "#1c4d3a", '<path d="M50 12l38 76H12z"/>')),
        ("Gorillaz|Demon Days", ("#2e6fdb", "#ffe4a1", '<path d="M10 10h38v38H10zM52 52h38v38H52z"/>')),
    ):
        sleeves[key] = cover(*look)
    data = {
        "sleeves": sleeves,
        "items": items if scene == "downloads" else [],
        "player": {"title": "Malamente", "artist": "Rosalía", "album": "El mal querer", "seconds": 214, "elapsed": 81,
                   "paused": False, "first": False, "last": False} if scene == "library" else None,
        "settings": {"library_dir": "", "phone_host": "my-iphone.local", "small": True, "auto_copy": False,
                     "ffmpeg": True, "language": language, "lang": language, "languages": LANGUAGES,
                     "words": t.words, "theme": "", "themes": {}},
        "albums": albums, "sizes": [a[5] for a in ALBUMS], "library": library,
        "artists": [{"name": "Radiohead", "note": "", "picture": albums[0]["cover"]}],
    }
    click = {
        "albums": "$('artist').value='Radiohead';$('find').requestSubmit();"
                  "setTimeout(()=>{document.querySelector('.card').click();"
                  "setTimeout(()=>document.activeElement.blur(),300)},300)",
        # headless never says what is on screen, so the covers are asked for by hand
        "library": "$('go-library').click();setTimeout(()=>document.querySelectorAll('#content .art-box').forEach(b=>b.show()),500)",
        "phone": "$('phone').click();setTimeout(()=>document.querySelectorAll('#content .art-box').forEach(b=>b.show()),900)",
        "downloads": "$('go-downloads').click()",
    }[scene]
    return f"""<script>
const demo = {json.dumps(data)};
window.pywebview = {{ api: new Proxy({{
  status: async () => ({{items: demo.items, copy: {{running:false}}, playing: null, player: demo.player, blocked: "", text: ""}}),
  settings: async () => demo.settings, library: async () => demo.library, phone_online: async () => true,
  cover: async (artist, album) => demo.sleeves[artist + '|' + album] ?? '',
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
            for scene in ("albums", "library", "phone", "downloads"):
                html = Path(work) / f"{language}-{scene}.html"
                html.write_text(page().replace("<style>", script(language, scene) + "<style>", 1))
                subprocess.run(
                    [CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={work}/chrome",
                     "--hide-scrollbars", f"--window-size=1000,{760 if scene in ('library', 'phone') else 580}", "--force-device-scale-factor=1.6",
                     "--virtual-time-budget=4000", f"--screenshot={target / f'{language}-{scene}.png'}",
                     html.as_uri()],
                    check=True, capture_output=True, timeout=60,
                )
            print(language, "ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
