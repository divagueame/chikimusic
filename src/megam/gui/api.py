"""What the window's page can call. Public methods are exposed to it, `_` names are not."""

import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from itertools import count
from functools import wraps
from pathlib import Path

from megam import config as settings
from megam.adapters.deezer import DeezerCatalog
from megam.cli import common
from megam.config import Config
from megam.db.store import Store
from megam.domain.match import match_key
from megam.domain.models import Album, Artist, Track
from megam.usecases import get, library, phone, playlists, repair, search

# A playlist is taken without asking if the songs it has match this well and it has
# most of the album; the rest are then searched one by one.
GOOD_ENOUGH = 0.85
MOST = 0.7


def open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path], check=False)


def notify_desktop(text: str) -> None:
    """A Mac notification; elsewhere nothing yet."""
    if sys.platform == "darwin":
        script = 'display notification (item 1 of argv) with title "Mega Music"'
        # the text goes in as an argument: names come from the internet, never into the script
        command = ["osascript", "-e", "on run argv", "-e", script, "-e", "end run", text]
        subprocess.run(command, check=False, capture_output=True)


def _summary(items: list) -> str:
    """What the queue has to say once it stops."""
    ready = sum(i.state == "done" for i in items)
    fix = sum(i.state in ("partial", "failed") for i in items)
    choose = sum(i.state == "choose" for i in items)
    parts = [
        f"{ready} album{'' if ready == 1 else 's'} ready" if ready else "",
        f"{fix} to fix" if fix else "",
        f"{choose} waiting for your choice" if choose else "",
    ]
    return ", ".join(p for p in parts if p)


def _metadata(config: Config):
    return DeezerCatalog()  # it has pictures, needs no setup and is rarely busy


def _task(method):
    """One lookup at a time: the page's calls arrive on separate threads."""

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


def _good(ranked, tracks) -> bool:
    pairs = ranked.matching.pairs
    if not pairs or len(pairs) < MOST * len(tracks):
        return False
    return sum(p.score for p in pairs) / len(pairs) >= GOOD_ENOUGH


def _album(values: dict | None) -> Album | None:
    return Album(**values | {"artist": Artist(**values["artist"])}) if values else None


@dataclass
class Item:
    """One album of the download queue."""

    id: int
    album: Album
    again: bool  # asked for by name, so songs that are only on the phone come too
    state: str = "waiting"  # searching, downloading, done, choose, failed
    note: str = ""
    done: int = 0
    total: int = 0
    saved: Album | None = None  # as recorded, once something was downloaded
    tracks: list = field(default_factory=list)
    options: list = field(default_factory=list)  # ranked playlists
    chosen: object = None  # the playlist the user picked; False: none, go song by song
    missing: list = field(default_factory=list)  # tracks still to be had
    videos: dict = field(default_factory=dict)  # per missing track, what was found
    picked: list = field(default_factory=list)  # (track, video) the user chose
    got: int = 0  # songs downloaded so far
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def pending(self) -> bool:
        return self.state in ("waiting", "searching", "downloading")

    def settle(self) -> None:
        """What to say once there is nothing more to try."""
        songs = f"{self.got} song{'' if self.got == 1 else 's'}"
        if not self.missing:
            self.state = "done"
            self.note = songs if self.got else "you already had it"
        else:
            self.state = "partial"  # the songs can be picked by hand
            names = ", ".join(t.title for t in self.missing)
            self.note = f"{songs}. Missing: {names}"

    def stored(self) -> dict:
        """What is needed to carry on after the window was closed."""
        return {
            "album": asdict(self.album),
            "saved": asdict(self.saved) if self.saved else None,
            "missing": [asdict(t) for t in self.missing],
            "again": self.again,
            # a choice is asked again: the playlists to choose from are not kept
            "state": "waiting" if self.pending or self.state == "choose" else self.state,
            "note": "" if self.pending or self.state == "choose" else self.note,
        }

    def shown(self) -> dict:
        return {
            "id": self.id,
            "artist": self.album.artist.name,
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
        notify=notify_desktop,
    ):
        self._config = config
        self._make_metadata, self._make_source = metadata, source
        self._make_cover, self._make_device = cover, device
        self._open, self._notify = open_folder, notify
        self._busy, self._cancel = threading.Lock(), threading.Event()
        self._metadata = None
        self._artists, self._albums = [], []  # the lists on screen
        self._queue: list[Item] = []
        self._ids = count(1)
        self._lock = threading.Lock()  # guards the queue
        self._worker: threading.Thread | None = None
        self._phone_busy = threading.Lock()
        self._copier: threading.Thread | None = None
        self._copy_status = {"running": False, "text": "", "done": 0, "total": 0, "result": None}
        self._status = {}
        self._report()
        self._queue_file = config.db_path.with_suffix(".queue.json")
        self._load()

    def _load(self) -> None:
        """Bring back the albums that were not finished, and carry on with them."""
        try:
            for values in json.loads(self._queue_file.read_text(encoding="utf-8")):
                values["album"], values["saved"] = _album(values["album"]), _album(values["saved"])
                values["missing"] = [Track(**t) for t in values["missing"]]
                self._queue.append(Item(next(self._ids), **values))
        except (OSError, ValueError, KeyError, TypeError):
            return  # none yet, or unreadable: start empty
        if any(i.pending for i in self._queue):
            self._metadata = self._make_metadata(self._config)
            self._start_worker()

    def _save(self) -> None:
        """Call with the queue locked."""
        unfinished = [i.stored() for i in self._queue if i.state != "done"]
        with suppress(OSError):  # not worth stopping a download for
            self._queue_file.parent.mkdir(parents=True, exist_ok=True)
            partial = self._queue_file.with_suffix(".tmp")
            partial.write_text(json.dumps(unfinished), encoding="utf-8")
            os.replace(partial, self._queue_file)

    def _report(self, text: str = "", done: int = 0, total: int = 0) -> None:
        self._status = {"text": text, "done": done, "total": total}

    def status(self) -> dict:
        """Asked for again and again while something is going on."""
        with self._lock:
            items = [item.shown() for item in self._queue]
        return self._status | {"items": items, "copy": dict(self._copy_status)}

    def cancel(self) -> None:
        """Stop the copy, or the lookup on screen; downloads are removed one by one."""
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
    # A thread of its own works through the queue, so searching never waits for it.

    def download(self, indices: list[int], again: bool) -> int:
        """Add albums on screen to the queue. Returns how many were not already there."""
        added = 0
        with self._lock:
            already = {i.album.ref or i.album.title for i in self._queue if i.pending}
            for index in indices:
                album = self._albums[index]
                if (album.ref or album.title) not in already:
                    self._queue.append(Item(next(self._ids), album, again))
                    added += 1
            self._save()
        self._start_worker()
        return added

    def _start_worker(self) -> None:
        with self._lock:
            if not self._worker:
                self._worker = threading.Thread(target=self._work, daemon=True)
                self._worker.start()

    def _work(self) -> None:
        worked = []
        while True:
            with self._lock:
                item = next((i for i in self._queue if i.state == "waiting"), None)
                if not item:
                    self._worker = None
                    break
                item.state, item.note = "searching", "finding the songs"
            self._fetch(item)
            worked.append(item)
            with self._lock:
                self._save()
        with self._lock:  # those removed meanwhile are no news
            summary = _summary([i for i in self._queue if i in worked])
        if summary:
            self._notify(summary)

    def _item(self, ident: int) -> Item | None:
        return next((i for i in self._queue if i.id == ident), None)

    def options(self, ident: int) -> list[dict]:
        """The playlists to choose from, for an album that could not be taken as it was."""
        item = self._item(ident)
        return [
            {
                "title": r.candidate.title,
                "channel": r.candidate.channel,
                "tracks": f"{len(r.matching.pairs)}/{len(item.tracks)}",
            }
            for r in (item.options if item else [])
        ]

    def pick(self, ident: int, option: int) -> None:
        with self._lock:
            if item := self._item(ident):
                item.chosen = item.options[option] if option >= 0 else False
                item.state, item.note = "waiting", ""
        self._start_worker()

    def retry(self, ident: int) -> None:
        with self._lock:
            item = self._item(ident)
            if item and item.state == "failed":
                item.state, item.note, item.chosen = "waiting", "", None
                item.cancel.clear()
                self._save()
        self._start_worker()

    def remove(self, ident: int) -> None:
        """Take an album off the queue, stopping it first if it is being downloaded."""
        with self._lock:
            if item := self._item(ident):
                item.cancel.set()
                self._queue.remove(item)
                self._save()

    def clear_finished(self) -> None:
        with self._lock:
            self._queue = [i for i in self._queue if i.state != "done"]

    def _fetch(self, item: Item) -> None:
        try:
            if item.picked:
                self._fetch_picked(item)
            else:
                self._fetch_album(item)
        except InterruptedError:
            item.state, item.note = "failed", "cancelled"
        except Exception as error:  # one album must not stop the queue
            item.state, item.note = "failed", str(error)

    def _fetch_album(self, item: Item) -> None:
        config, chosen = self._config, item.chosen
        if chosen is None:
            item.tracks = self._metadata.tracks(item.album)
            if not item.tracks:
                raise RuntimeError("no track list found")
            source = self._make_source(config)
            ranked = playlists.rank_candidates(source, item.album, item.tracks)
            item.options = [r for r in ranked if r.matching.pairs]
            chosen = item.options[0] if item.options else None
            if chosen and not _good(chosen, item.tracks):
                if 2 * len(chosen.matching.pairs) >= len(item.tracks):
                    item.state, item.note = "choose", "not sure which one: choose"
                    return
                chosen = None  # nothing resembles the album: song by song
        if item.cancel.is_set():
            return
        item.state, item.note, item.done, item.got = "downloading", "starting", 0, 0
        with Store(config.db_path) as store:
            album, tracks = get.save(store, item.album, item.tracks)
            owned = get.owned_tracks(store, config.library_dir)
            if item.again:
                owned = {f.track_id for f in store.files("mac")}
            item.total = sum(t.id not in owned for t in tracks)
            item.saved, item.missing = album, []
            if chosen:
                report = self._download_songs(
                    item, store, tracks, chosen.matching, chosen.candidate.url
                )
                left = report.missing + [t for t, _ in report.failed]
            else:
                left = [t for t in tracks if t.id not in owned]
            for track in left:  # what the playlist did not give
                if item.cancel.is_set():
                    raise InterruptedError("cancelled")
                item.note = f"looking for {track.title}"
                if not self._find_alone(item, store, tracks, track):
                    item.missing.append(track)
        item.settle()

    def _download_songs(self, item: Item, store, tracks, matching, url) -> get.Report:
        before = item.got

        def progress(message: str) -> None:
            item.done, item.note = item.got, message.split(" ", 2)[-1]

        def cancelled() -> bool:
            return item.cancel.is_set()

        report = get.download_album(
            self._make_source(self._config),
            self._make_cover(self._config),
            store,
            self._config.library_dir,
            item.saved,
            tracks,
            matching,
            progress=progress,
            cancelled=cancelled,
            playlist_url=url,
            again=item.again,
        )
        item.got = before + len(report.downloaded)
        item.done = item.got
        return report

    def _find_alone(self, item: Item, store, tracks, track) -> bool:
        """Take the song from a video of its own, if one is clearly it."""
        try:
            found = repair.find_song(self._make_source(self._config), item.saved, track)
        except Exception:  # the search failing leaves it for the user
            return False
        item.videos[track.id] = found
        for video, score in [f for f in found if repair.is_sure(item.saved, track, *f)][:2]:
            report = self._download_songs(
                item, store, tracks, repair.one(track, video, score), video.url
            )
            if track.id in {t.id for t in report.downloaded}:
                return True
        return False

    def _fetch_picked(self, item: Item) -> None:
        item.state = "downloading"
        with Store(self._config.db_path) as store:
            tracks = store.tracks(item.saved.id)
            while item.picked:
                track, video = item.picked.pop(0)
                report = self._download_songs(
                    item, store, tracks, repair.one(track, video), video.url
                )
                if track.id in {t.id for t in report.downloaded}:
                    item.missing = [t for t in item.missing if t.id != track.id]
        item.settle()

    # -- songs a playlist did not give --

    def missing(self, ident: int) -> list[dict]:
        item = self._item(ident)
        return [
            {"id": t.id, "number": t.number, "title": t.title, "seconds": t.duration}
            for t in (item.missing if item else [])
        ]

    def videos(self, ident: int, track_id: int) -> list[dict]:
        """Videos to choose from for one missing song."""
        item = self._item(ident)
        track = next(t for t in item.missing if t.id == track_id)
        if not item.videos.get(track_id):
            source = self._make_source(self._config)
            item.videos[track_id] = repair.find_song(source, item.saved, track)
        return [
            {"title": v.title, "channel": v.channel, "seconds": v.tracks[0].duration}
            for v, _ in item.videos[track_id]
        ]

    def pick_video(self, ident: int, track_id: int, number: int) -> None:
        with self._lock:
            if not (item := self._item(ident)):
                return
            track = next(t for t in item.missing if t.id == track_id)
            item.picked.append((track, item.videos[track_id][number][0]))
            if item.state != "downloading":
                item.state, item.note = "waiting", f"next: {track.title}"
        self._start_worker()

    def queued(self) -> list[list[str]]:
        """[artist, album] of what was downloaded, for copying to the phone."""
        with self._lock:
            return [
                [i.saved.artist.name, i.saved.title]
                for i in self._queue
                if i.saved and i.state in ("done", "partial")
            ]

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

                def progress(done, total, label=label):
                    self._copy_status |= {"text": label, "done": done, "total": total}

                progress(0, 0)
                report = one(store, device, artist, album, progress)
                copied += len(report.verified)
                failed += [f"{name}: {reason}" for name, reason in report.kept]
        return {"copied": copied, "failed": failed}

    def _phone_task(self):
        if not self._phone_busy.acquire(blocking=False):
            raise RuntimeError("the phone is busy, wait for the current copy")
        self._cancel.clear()

    def to_phone(self, pairs: list, keep: bool) -> None:
        """Starts the copy and returns; `status` tells how it goes."""
        self._phone_task()
        self._copy_status = {"running": True, "text": "Connecting to the phone...",
                             "done": 0, "total": 0, "result": None}

        def run():
            try:
                result = self._copy(
                    pairs,
                    lambda store, device, artist, album, progress: phone.upload(
                        store, device, self._config.library_dir, artist, album,
                        apply=True, keep=keep, progress=progress,
                    ),
                )
            except Exception as error:
                result = {"copied": 0, "failed": [str(error)]}
            finally:
                self._phone_busy.release()
            self._copy_status = {"running": False, "text": "", "done": 0, "total": 0,
                                 "result": result}

        self._copier = threading.Thread(target=run, daemon=True)
        self._copier.start()

    @_task
    def to_computer(self, pairs: list) -> dict:
        self._phone_task()
        try:
            return self._copy(
                pairs,
                lambda store, device, artist, album, progress: phone.download(
                    store, device, self._config.library_dir, artist, album, apply=True
                ),
            )
        finally:
            self._phone_busy.release()

    @_task
    def sync(self) -> str:
        self._phone_task()
        try:
            self._report("Reading the phone...")
            with Store(self._config.db_path) as store:
                report = phone.refresh(
                    store,
                    self._make_device(self._config),
                    progress=lambda done, total: self._report("Reading the phone...", done, total),
                )
        finally:
            self._phone_busy.release()
        self._report()
        return f"{report.added} new, {report.gone} gone, {report.unreadable} unreadable"

    @_task
    def suspects(self) -> list[str]:
        with Store(self._config.db_path) as store:
            found = library.suspects(store)
        return [f"{artist}: {', '.join(titles)}  ({songs} songs)" for artist, titles, songs in found]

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
