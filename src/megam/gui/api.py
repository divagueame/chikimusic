"""What the window's page can call. Public methods are exposed to it, `_` names are not."""

import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field, replace
from functools import wraps
from pathlib import Path

from megam import config as settings
from megam.adapters.deezer import DeezerCatalog
from megam.cli import common
from megam.config import Config
from megam.db.store import Store
from megam.domain.match import match_key
from megam.domain.models import Album
from megam.usecases import get, library, phone, playlists, search

# a playlist is taken without asking only if it has every song and matches this well
GOOD_ENOUGH = 0.85


def open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path], check=False)


def _metadata(config: Config):
    return DeezerCatalog()  # it has pictures, needs no setup and is rarely busy


def _task(method):
    """One long task at a time: the page's calls arrive on separate threads."""

    @wraps(method)
    def run(self, *args):
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("wait for the current task to finish")
        try:
            self._cancel.clear()
            self._report()
            return method(self, *args)
        finally:
            self._busy.release()

    return run


@dataclass
class Item:
    """One album of the download queue."""

    album: Album
    again: bool  # asked for by name, so songs that are only on the phone come too
    state: str = "waiting"  # searching, downloading, done, choose, failed
    note: str = ""
    done: int = 0
    total: int = 0
    saved: Album | None = None  # as recorded, once something was downloaded
    tracks: list = field(default_factory=list)
    options: list = field(default_factory=list)  # ranked playlists

    def shown(self) -> dict:
        return {
            "title": self.album.title,
            "cover": self.album.picture,
            "state": self.state,
            "note": self.note,
            "done": self.done,
            "total": self.total,
        }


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
        self._metadata = None
        self._artists, self._albums = [], []  # the lists on screen
        self._queue: list[Item] = []
        self._status = {}
        self._report()

    def _report(self, text: str = "", done: int = 0, total: int = 0) -> None:
        self._status = {"text": text, "done": done, "total": total}

    def status(self) -> dict:
        """Asked for again and again while something is going on."""
        return self._status | {"items": [item.shown() for item in self._queue]}

    def cancel(self) -> None:
        self._cancel.set()

    # -- settings --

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

    # -- search --

    @_task
    def artists(self, name: str) -> list[dict]:
        self._report(f"Looking for {name.strip()}...")
        self._metadata = self._make_metadata(self._config)
        found = self._metadata.search_artists(name.strip())
        wanted = match_key(name)  # the ones called exactly that come first
        self._artists = sorted(found, key=lambda a: match_key(a.name).replace(" ", "") != wanted.replace(" ", ""))
        return [
            {"name": a.name, "note": a.disambiguation, "picture": a.picture} for a in self._artists
        ]

    @_task
    def albums(self, index: int) -> list[dict]:
        artist = self._artists[index]
        self._report(f"Loading the albums of {artist.name}...")
        with Store(self._config.db_path) as store:
            found = search.albums_with_ownership(self._metadata, store, artist)
        self._albums = [a.album for a in found]
        return [
            {
                "title": a.album.title,
                "year": a.album.year or "",
                "type": a.album.type,
                "cover": a.album.picture,
                "have": sorted({"computer" if p == "mac" else p for p in a.owned + a.maybe}),
            }
            for a in found
        ]

    def album_size(self, index: int) -> int | None:
        """Songs in an album on screen; asked one by one, after the albums are shown."""
        if index >= len(self._albums):
            return None
        return search.album_size(self._metadata, self._albums[index])[0]

    # -- download --

    @_task
    def download(self, indices: list[int], again: bool) -> None:
        self._queue = [Item(self._albums[i], again) for i in indices]
        for number, item in enumerate(self._queue):
            if self._cancel.is_set():
                break
            self._report(item.album.title, number, len(self._queue))
            self._fetch(item)
        for item in self._queue:
            if item.state == "waiting":
                item.state, item.note = "failed", "cancelled"
        self._report()

    @_task
    def options(self, index: int) -> list[dict]:
        """The playlists to choose from, for an album that could not be taken as it was."""
        item = self._queue[index]
        return [
            {
                "title": r.candidate.title,
                "channel": r.candidate.channel,
                "tracks": f"{len(r.matching.pairs)}/{len(item.tracks)}",
            }
            for r in item.options
        ]

    @_task
    def pick(self, index: int, option: int) -> None:
        item = self._queue[index]
        self._report(item.album.title, 0, 1)
        self._fetch(item, item.options[option])
        self._report()

    def _fetch(self, item: Item, chosen=None) -> None:
        config = self._config
        try:
            if not chosen:
                item.state, item.note = "searching", "finding the songs"
                item.tracks = self._metadata.tracks(item.album)
                if not item.tracks:
                    raise RuntimeError("no track list found")
                source = self._make_source(config)
                item.options = playlists.rank_candidates(source, item.album, item.tracks)
                if not item.options:
                    raise RuntimeError("not found on YouTube")
                best = item.options[0]
                if best.matching.missing or best.score < GOOD_ENOUGH:
                    item.state, item.note = "choose", "not sure which one: choose"
                    return
                chosen = best
            item.state, item.note, item.done = "downloading", "starting", 0
            with Store(config.db_path) as store:
                album, tracks = get.save(store, item.album, item.tracks)
                owned = get.owned_tracks(store, config.library_dir)
                if item.again:
                    owned = {f.track_id for f in store.files("mac")}
                found = {(p.track.disc, p.track.number) for p in chosen.matching.pairs}
                item.total = sum((t.disc, t.number) in found and t.id not in owned for t in tracks)
                started = 0

                def progress(message: str) -> None:
                    nonlocal started
                    item.done, item.note = started, message.split(" ", 2)[-1]
                    started += 1

                report = get.download_album(
                    self._make_source(config),
                    self._make_cover(config),
                    store,
                    config.library_dir,
                    album,
                    tracks,
                    chosen.matching,
                    progress=progress,
                    cancelled=self._cancel.is_set,
                    playlist_url=chosen.candidate.url,
                    again=item.again,
                )
            item.saved = album
            item.done = len(report.downloaded)
            problems = len(report.missing) + len(report.failed)
            item.state = "failed" if problems and not report.downloaded else "done"
            if not report.downloaded and not problems:
                item.note = "you already had it"
            else:
                count = len(report.downloaded)
                item.note = f"{count} song{'' if count == 1 else 's'}"
                if problems:
                    item.note += f", {problems} could not be downloaded"
        except InterruptedError:
            item.state, item.note = "failed", "cancelled"
        except Exception as error:  # one album must not stop the queue
            item.state, item.note = "failed", str(error)

    def queued(self) -> list[list[str]]:
        """[artist, album] of what was just downloaded, for copying to the phone."""
        return [[i.saved.artist.name, i.saved.title] for i in self._queue if i.saved]

    # -- library and phone --

    def library(self) -> list[dict]:
        with Store(self._config.db_path) as store:
            found = library.holdings(store)
        return [
            {"artist": h.artist, "album": h.album, "computer": h.mac, "phone": h.phone}
            for h in found
            if h.artist and h.album
        ]

    def _copy(self, pairs: list, one) -> dict:
        """Run `one(store, device, artist, album, progress)` for each album."""
        device = self._make_device(self._config)
        copied, failed = 0, []
        with Store(self._config.db_path) as store:
            for artist, album in pairs:
                if self._cancel.is_set():
                    break
                label = f"{artist} - {album}"
                self._report(label)
                report = one(
                    store, device, artist, album,
                    lambda done, total: self._report(label, done, total),
                )
                copied += len(report.verified)
                failed += [f"{name}: {reason}" for name, reason in report.kept]
        self._report()
        return {"copied": copied, "failed": failed}

    @_task
    def to_phone(self, pairs: list, keep: bool) -> dict:
        return self._copy(
            pairs,
            lambda store, device, artist, album, progress: phone.upload(
                store, device, self._config.library_dir, artist, album,
                apply=True, keep=keep, progress=progress,
            ),
        )

    @_task
    def to_computer(self, pairs: list) -> dict:
        return self._copy(
            pairs,
            lambda store, device, artist, album, progress: phone.download(
                store, device, self._config.library_dir, artist, album, apply=True
            ),
        )

    @_task
    def sync(self) -> str:
        self._report("Reading the phone...")
        with Store(self._config.db_path) as store:
            report = phone.refresh(
                store,
                self._make_device(self._config),
                progress=lambda done, total: self._report("Reading the phone...", done, total),
            )
        self._report()
        return f"{report.added} new, {report.gone} gone, {report.unreadable} unreadable"

    @_task
    def duplicates(self) -> list[str]:
        with Store(self._config.db_path) as store:
            groups = phone.duplicates(store)
        return [f"{keep}  (extra: {', '.join(extra)})" for keep, *extra in groups]

    def open_folder(self) -> None:
        """The folder of the last download, else the whole music folder."""
        folder = self._config.library_dir
        saved = [i.saved for i in self._queue if i.saved]
        if saved:
            with Store(self._config.db_path) as store:
                ids = {t.id for a in saved for t in store.tracks(a.id)}
                mine = [folder / f.path for f in store.files("mac") if f.track_id in ids]
            folders = {p.parent for p in mine if p.is_file()}
            if len(folders) == 1:
                folder = folders.pop()
            elif folders and len({p.parent for p in folders}) == 1:
                folder = next(iter(folders)).parent  # the artist's
        folder.mkdir(parents=True, exist_ok=True)
        self._open(folder)
