"""What the window's page can call. Public methods are exposed to it, `_` names are not."""

import os
import shutil
import subprocess
import sys
import threading
from dataclasses import replace
from functools import wraps
from pathlib import Path

from megam import config as settings
from megam.adapters.deezer import DeezerCatalog
from megam.cli import common
from megam.config import Config
from megam.db.store import Store
from megam.usecases import get, phone, playlists, search


def open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path], check=False)


def _metadata(config: Config):
    # MusicBrainz wants a way to reach the user; without one, Deezer alone will do
    return common.make_metadata(config) if config.contact else DeezerCatalog()


def _task(method):
    """One long task at a time: the page's calls arrive on separate threads."""

    @wraps(method)
    def run(self, *args):
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("wait for the current task to finish")
        try:
            self._cancel.clear()
            return method(self, *args)
        finally:
            self._busy.release()

    return run


class Api:
    def __init__(
        self,
        config: Config,
        metadata=_metadata,
        source=common.make_source,
        cover=common.make_cover,
        device=common.make_device,
        open_folder=open_in_file_manager,
    ):
        self._config = config
        self._make_metadata, self._make_source = metadata, source
        self._make_cover, self._make_device = cover, device
        self._open = open_folder
        self._busy, self._cancel = threading.Lock(), threading.Event()
        self._messages: list[str] = []
        self._metadata = None
        self._artists, self._albums, self._ranked = [], [], []  # the lists on screen
        self._album = self._tracks = None  # what _ranked is for
        self._downloaded = None  # the album of the last download

    def _say(self, message: str) -> None:
        self._messages.append(message)

    def messages(self, seen: int) -> list[str]:
        return self._messages[seen:]

    def cancel(self) -> None:
        self._cancel.set()

    def settings(self) -> dict:
        return {
            "library_dir": str(self._config.library_dir),
            "phone_host": self._config.phone_host or "",
            "small": self._config.quality == "small",
            "ffmpeg": bool(shutil.which("ffmpeg")),
        }

    @_task
    def save_settings(self, library_dir: str, phone_host: str, small: bool) -> dict:
        values = {
            "library_dir": library_dir.strip(),
            "phone_host": phone_host.strip(),
            "quality": "small" if small else "best",
        }
        settings.save(values)
        self._config = replace(
            self._config,
            library_dir=Path(values["library_dir"] or self._config.library_dir).expanduser(),
            phone_host=values["phone_host"] or None,
            quality=values["quality"],
        )
        return self.settings()

    @_task
    def artists(self, name: str) -> list[dict]:
        self._metadata = self._make_metadata(self._config)
        self._artists = self._metadata.search_artists(name.strip())
        return [{"name": a.name, "note": a.disambiguation} for a in self._artists]

    @_task
    def albums(self, index: int) -> list[dict]:
        with Store(self._config.db_path) as store:
            found = search.albums_with_ownership(self._metadata, store, self._artists[index])
        self._albums = [a.album for a in found]
        return [
            {
                "year": a.album.year or "",
                "title": a.album.title,
                "type": a.album.type,
                "have": ", ".join(sorted(set(a.owned + a.maybe))).replace("mac", "computer"),
            }
            for a in found
        ]

    @_task
    def playlists(self, index: int) -> list[dict]:
        album = self._albums[index]
        self._say(f"searching playlists for {album.title}...")
        tracks = self._metadata.tracks(album)
        if not tracks:
            raise RuntimeError("no track list found for this album")
        self._album, self._tracks = album, tracks
        self._ranked = playlists.rank_candidates(self._make_source(self._config), album, tracks)
        return [
            {
                "match": f"{r.score:.0%}",
                "tracks": f"{len(r.matching.pairs)}/{len(tracks)}",
                "title": r.candidate.title,
                "channel": r.candidate.channel,
            }
            for r in self._ranked
        ]

    @_task
    def download(self, index: int) -> dict:
        ranked, config = self._ranked[index], self._config
        with Store(config.db_path) as store:
            album, tracks = get.save(store, self._album, self._tracks)
            report = get.download_album(
                self._make_source(config),
                self._make_cover(config),
                store,
                config.library_dir,
                album,
                tracks,
                ranked.matching,
                progress=self._say,
                cancelled=self._cancel.is_set,
                playlist_url=ranked.candidate.url,
            )
        self._downloaded = album
        return {
            "downloaded": len(report.downloaded),
            "owned": len(report.owned),
            "missing": [t.title for t in report.missing],
            "failed": [f"{t.title}: {error}" for t, error in report.failed],
            "phone": bool(config.phone_host),
        }

    @_task
    def to_phone(self, keep: bool) -> dict:
        if not self._downloaded:
            raise RuntimeError("download an album first")
        self._say("copying to the phone...")
        album = self._downloaded
        with Store(self._config.db_path) as store:
            report = phone.upload(
                store,
                self._make_device(self._config),
                self._config.library_dir,
                album.artist.name,
                album.title,
                apply=True,
                keep=keep,
            )
        return {
            "copied": len(report.verified),
            "failed": [f"{name}: {reason}" for name, reason in report.kept],
        }

    def open_folder(self) -> None:
        """The last download's folder, else the whole music folder."""
        folder = self._config.library_dir
        if self._downloaded:
            with Store(self._config.db_path) as store:
                ids = {t.id for t in store.tracks(self._downloaded.id)}
                mine = [folder / f.path for f in store.files("mac") if f.track_id in ids]
            folder = next((p.parent for p in mine if p.is_file()), folder)
        folder.mkdir(parents=True, exist_ok=True)
        self._open(folder)
