"""MusicBrainz metadata, politely: one request a second, retries when it is busy."""

import hashlib
import json
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urlparse

from megam.domain.match import match_key
from megam.domain.models import Album, Artist, Track

try:
    import fcntl
except ImportError:  # Windows: the rate limit then holds within one process only
    fcntl = None

API = "https://musicbrainz.org/ws/2/"
ATTEMPTS = 5
KEEP_DAYS = 30  # then ask again: artists release new albums
_BRITISH = ("England", "Scotland", "Wales", "Northern Ireland")  # given as the area, without a country
# tags that say where from, not what kind: they would bring everybody from there
# shortcut: only the common ones, add others when they bring odd artists
_ORIGINS = set("""british english uk scottish irish american usa canadian australian spanish french german italian
portuguese brazilian argentina argentinian mexican swedish norwegian danish finnish icelandic dutch belgian
polish ukrainian russian japanese korean""".split())
_LUCENE = str.maketrans({c: f"\\{c}" for c in '+-&|!(){}[]^"~*?:\\/'})


class MetadataError(Exception):
    pass


def http_json(url: str, headers: dict) -> tuple[int, dict]:
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (OSError, ValueError) as error:
        host = urlparse(url).netloc
        raise MetadataError(f"{host} unreachable: {error}") from error


class MusicBrainz:
    def __init__(
        self,
        contact: str,
        fetch=http_json,
        sleep=time.sleep,
        clock=time.monotonic,
        throttle_file: Path | None = None,  # shared by every megam process
        attempts: int = ATTEMPTS,
        cache_dir: Path | None = None,  # answers kept between runs
    ):
        self._cache_dir = cache_dir
        self._attempts = attempts
        self._throttle_file = throttle_file
        self._headers = {"User-Agent": f"megam/0.1 ({contact})", "Accept": "application/json"}
        self._fetch, self._sleep, self._clock = fetch, sleep, clock
        self._last: float | None = None
        self._cache: dict[str, dict] = {}

    def _pause(self, last: float | None) -> None:
        # a `last` in the future is from before a reboot: the clock restarted
        if last is not None and 0 < (wait := 1.1 - (self._clock() - last)) <= 1.1:
            self._sleep(wait)

    def _wait_turn(self) -> None:
        if not self._throttle_file or not fcntl:
            self._pause(self._last)
            self._last = self._clock()
            return
        self._throttle_file.parent.mkdir(parents=True, exist_ok=True)
        with self._throttle_file.open("a+") as shared:
            fcntl.flock(shared, fcntl.LOCK_EX)
            shared.seek(0)
            text = shared.read()
            self._pause(float(text) if text else None)
            shared.seek(0)
            shared.truncate()
            shared.write(str(self._clock()))

    def _saved(self, url: str) -> Path | None:
        if not self._cache_dir:
            return None
        return self._cache_dir / f"{hashlib.sha1(url.encode()).hexdigest()}.json"

    def _recall(self, url: str) -> dict | None:
        saved = self._saved(url)
        try:
            if saved and time.time() - saved.stat().st_mtime < KEEP_DAYS * 86400:
                return json.loads(saved.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass  # missing or half written: ask again
        return None

    def _remember(self, url: str, body: dict) -> None:
        self._cache[url] = body
        if saved := self._saved(url):
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(json.dumps(body), encoding="utf-8")

    def _get(self, path: str, **params) -> dict:
        url = f"{API}{path}?{urlencode(params | {'fmt': 'json'})}"
        if url in self._cache:
            return self._cache[url]
        if (kept := self._recall(url)) is not None:
            self._cache[url] = kept
            return kept
        for attempt in range(1, self._attempts + 1):
            self._wait_turn()
            status, body = self._fetch(url, self._headers)
            if status == 200 and "error" not in body:
                self._remember(url, body)
                return body
            if status not in (200, 429, 502, 503, 504):
                raise MetadataError(f"MusicBrainz returned HTTP {status}")
            if attempt < self._attempts:
                self._sleep(2 * attempt)
        raise MetadataError("MusicBrainz is busy, try again later")

    def _browse(self, path: str, key: str, **params) -> list[dict]:
        items: list[dict] = []
        while True:
            body = self._get(path, limit=100, offset=len(items), **params)
            items += body.get(key, [])
            if not body.get(key) or len(items) >= body.get(f"{path}-count", 0):
                return items

    def search_artists(self, query: str) -> list[Artist]:
        body = self._get("artist", query=query.translate(_LUCENE), limit=10)
        return [
            Artist(a["name"], a["id"], disambiguation=a.get("disambiguation", ""))
            for a in body.get("artists", [])
        ]

    def about(self, names: list[str]) -> tuple[str, dict[str, int]]:
        """Where the first of these artists is from ("" if not known), and the genres they share,
        or any they have when none is shared. One request, however many they are."""
        if not names:
            return "", {}
        first, *others = (f'"{name.translate(_LUCENE)}"' for name in names)
        asked = " OR ".join([f"{first}^5", *others])  # or its namesakes could push it out of the answer
        body = self._get("artist", query=f"artist:({asked})", limit=100)
        found: dict[str, dict] = {}
        for a in body.get("artists", []):
            found.setdefault(match_key(a["name"]), a)  # of several namesakes, the likeliest
        known = [found[key] for name in names if (key := match_key(name)) in found]
        genres = Counter(t["name"] for a in known for t in a.get("tags", [])
                         if t["count"] > 0 and t["name"] not in _ORIGINS)
        top = dict(genres.most_common(6))
        shared = {g: n for g, n in top.items() if n > 1} or top
        one = found.get(match_key(names[0]), {})
        british = (one.get("area") or {}).get("name") in _BRITISH
        return one.get("country") or ("GB" if british else ""), shared

    def from_country(self, country: str, genres: dict[str, int]) -> list[str]:
        """Names of artists from there, those closest to these genres first."""
        kind = " OR ".join(f'"{g.translate(_LUCENE)}"^{n}' for g, n in genres.items())
        place = f"country:{country}"
        if country == "GB":
            place = f"({place} OR {' OR '.join(f'area:"{nation}"' for nation in _BRITISH)})"
        query = place + (f" AND tag:({kind})" if kind else "")
        return [a["name"] for a in self._get("artist", query=query, limit=30).get("artists", [])]

    def albums(self, artist: Artist) -> list[Album]:
        groups = self._browse(
            "release-group",
            "release-groups",
            artist=artist.mbid,
            type="album|ep",
            **{"release-group-status": "website-default"},
        )
        albums = [
            Album(
                artist,
                g["title"],
                int(g["first-release-date"][:4]) if g.get("first-release-date") else None,
                (g.get("secondary-types") or [g.get("primary-type") or "Album"])[0],
                g["id"],
            )
            for g in groups
        ]
        return sorted(albums, key=lambda a: (a.year is None, a.year, a.title))

    def tracks(self, album: Album) -> list[Track]:
        """The tracklist of the most common edition of the album."""
        releases = self._browse(
            "release",
            "releases",
            **{"release-group": album.mbid},
            status="official",
            inc="recordings media",
        )
        editions = []
        for release in releases:
            discs = [
                m.get("tracks", [])
                for m in release.get("media", [])
                if not any(v in (m.get("format") or "") for v in ("DVD", "Blu-ray", "VHS"))
            ]
            if count := sum(map(len, discs)):
                editions.append((count, len(discs), release.get("date") or "9999", discs))
        if not editions:
            return []
        usual = Counter(e[0] for e in editions)
        best = min(editions, key=lambda e: (-usual[e[0]], e[0], e[1], e[2]))
        return [
            Track(t["title"], t["position"], disc, t["length"] / 1000 if t.get("length") else None)
            for disc, tracks in enumerate(best[3], 1)
            for t in tracks
        ]
