"""Playlists and audio from YouTube through yt-dlp. Audio is kept as it comes."""

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote_plus

import yt_dlp

from megam.domain.models import Candidate, Downloaded, SourceTrack

PLAYLIST_SEARCH = "https://www.youtube.com/results?sp=EgIQAw%253D%253D&search_query="
_QUIET = {"quiet": True, "no_warnings": True, "noprogress": True}
_GONE = ("[Private video]", "[Deleted video]")
ATTEMPTS = 3
# as YouTube offers it, never re-encoded: about 128 kbps, or about 48 kbps at a third the size
FORMATS = {
    "best": "bestaudio[ext=m4a]/bestaudio/best",
    "small": "worstaudio[ext=m4a]/worstaudio/worst",
}


class SourceError(Exception):
    pass


class YouTube:
    def __init__(self, ydl=yt_dlp.YoutubeDL, quality: str = "best"):
        self._ydl, self._quality = ydl, quality

    def _entries(self, url: str, **options) -> list[dict]:
        try:
            with self._ydl(_QUIET | {"extract_flat": True} | options) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.YoutubeDLError as error:
            raise SourceError(str(error)) from error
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

        options = _QUIET | {
            "format": FORMATS[self._quality],
            "paths": {"home": str(work)},
            "outtmpl": "%(id)s.%(ext)s",
            "noplaylist": True,
            "progress_hooks": [check],
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "best"}],
        }
        # YouTube now and then refuses with a 403 that a fresh attempt gets past
        for attempt in range(1, ATTEMPTS + 1):
            try:
                with self._ydl(options) as ydl:
                    info = ydl.extract_info(track.url, download=True)
                break
            except yt_dlp.utils.DownloadCancelled as error:
                raise InterruptedError("cancelled") from error
            except yt_dlp.utils.YoutubeDLError as error:
                if attempt == ATTEMPTS:
                    raise SourceError(str(error)) from error
        result = info["requested_downloads"][0]
        finished = Path(result["filepath"])
        target = folder / finished.name
        finished.replace(target)
        shutil.rmtree(work)
        codec = result.get("acodec") or target.suffix[1:]
        bitrate = result.get("abr")
        return Downloaded(
            target,
            track.url,
            "aac" if codec.startswith("mp4a") else codec,
            round(bitrate) if bitrate else None,
        )
