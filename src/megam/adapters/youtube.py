"""Playlists and audio from YouTube through yt-dlp. Audio is kept as it comes."""

import hashlib
import logging
import re
import shutil
from collections.abc import Callable
from itertools import count
from pathlib import Path
from urllib.parse import quote_plus

import yt_dlp

from megam.domain.models import Candidate, Downloaded, SourceBlocked, SourceTrack

log = logging.getLogger(__name__)
PLAYLIST_SEARCH = "https://www.youtube.com/results?sp=EgIQAw%253D%253D&search_query="
# YouTube allows a guest about 300 songs an hour, so requests and downloads are spaced out
_QUIET = {"quiet": True, "no_warnings": True, "noprogress": True, "sleep_interval_requests": 0.75}
_SPACING = {"sleep_interval": 5, "max_sleep_interval": 10}  # seconds before each download
_BLOCKED = re.compile(
    r"HTTP Error 429|Too Many Requests|confirm you.{1,3}re not a bot|rate.?limit"
    r"|content isn.{1,3}t available, try again later",
    re.I,
)
_NOT_FOR_US = re.compile(r"Video unavailable|Private video|confirm your age", re.I)  # nor will it be in a moment
_GONE = ("[Private video]", "[Deleted video]")
ATTEMPTS = 3
REFUSED = 6  # with a 403: about one address in six is refused halfway, by chance, and a fresh one is not
# as YouTube offers it, never re-encoded: about 128 kbps, or about 48 kbps at a third the size
FORMATS = {
    "best": "bestaudio[ext=m4a]/bestaudio/best",
    "small": "worstaudio[ext=m4a]/worstaudio/worst",
}


class SourceError(Exception):
    pass


class _Blocked(SourceError, SourceBlocked):
    pass


def _failure(error: Exception) -> SourceError:
    return (_Blocked if _BLOCKED.search(str(error)) else SourceError)(str(error))


class YouTube:
    def __init__(self, ydl=yt_dlp.YoutubeDL, quality: str = "best"):
        self._ydl, self._quality = ydl, quality

    def _entries(self, url: str, **options) -> list[dict]:
        try:
            with self._ydl(_QUIET | {"extract_flat": True} | options) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.YoutubeDLError as error:
            raise _failure(error) from error
        return [
            e
            for e in (info or {}).get("entries", [])
            if e and e.get("url") and e.get("title") and e["title"] not in _GONE
        ]

    def search_playlists(self, query: str, limit: int = 20) -> list[Candidate]:
        entries = self._entries(PLAYLIST_SEARCH + quote_plus(query), playlistend=limit)
        return [
            Candidate(e["url"], e["title"], e.get("channel") or e.get("uploader") or "")
            for e in entries
            if "list=RD" not in e["url"]  # endless auto-generated mixes
        ]

    def search_videos(self, query: str, limit: int = 8) -> list[Candidate]:
        return [
            Candidate(
                e["url"],
                e["title"],
                e.get("channel") or e.get("uploader") or "",
                (SourceTrack(e["url"], e["title"], e.get("duration")),),
            )
            for e in self._entries(f"ytsearch{limit}:{query}")
        ]

    def with_tracks(self, candidate: Candidate) -> Candidate:
        tracks = tuple(
            SourceTrack(e["url"], e["title"], e.get("duration"))
            for e in self._entries(candidate.url)
        )
        return Candidate(candidate.url, candidate.title, candidate.channel, tracks)

    def download(
        self, track: SourceTrack, folder: Path, cancelled: Callable[[], bool]
    ) -> Downloaded:
        # partial files stay in .part, so the next attempt resumes them
        key = f"{self._quality} {track.url}".encode()
        work = folder / ".part" / hashlib.sha1(key).hexdigest()[:12]
        work.mkdir(parents=True, exist_ok=True)

        def check(_progress):
            if cancelled():
                raise yt_dlp.utils.DownloadCancelled

        options = _QUIET | _SPACING | {
            "format": FORMATS[self._quality],
            "paths": {"home": str(work)},
            "outtmpl": "%(id)s.%(ext)s",
            "noplaylist": True,
            "progress_hooks": [check],
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "best"}],
        }
        for attempt in count(1):
            if cancelled():
                raise InterruptedError("cancelled")
            try:
                with self._ydl(options) as ydl:
                    info = ydl.extract_info(track.url, download=True)
                break
            except yt_dlp.utils.DownloadCancelled as error:
                raise InterruptedError("cancelled") from error
            except yt_dlp.utils.YoutubeDLError as error:
                failure = _failure(error)
                log.warning("%s, try %d: %s", track.url, attempt, error)
                tries = REFUSED if "HTTP Error 403" in str(error) else ATTEMPTS
                if attempt >= tries or isinstance(failure, SourceBlocked) or _NOT_FOR_US.search(str(error)):
                    raise failure from error
        result = info["requested_downloads"][0]
        finished = Path(result["filepath"])
        target = folder / finished.name
        finished.replace(target)
        shutil.rmtree(work, ignore_errors=True)  # a leftover is tidied later; the song is whole
        codec = result.get("acodec") or target.suffix[1:]
        bitrate = result.get("abr")
        return Downloaded(
            target,
            track.url,
            "aac" if codec.startswith("mp4a") else codec,
            round(bitrate) if bitrate else None,
        )
