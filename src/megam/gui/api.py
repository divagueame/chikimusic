"""What the window's page can call. Public methods are exposed to it, `_` names are not."""

import base64
import hashlib
import json
import logging
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections import Counter
from contextlib import nullcontext, suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from difflib import SequenceMatcher
from itertools import count
from functools import wraps
from http.client import HTTPException
from pathlib import Path
from types import SimpleNamespace

from megam import __version__
from megam import config as settings
from megam.adapters import releases, updater
from megam.adapters.awake import awake
from megam.adapters.cover import album_cover
from megam.adapters.deezer import DeezerCatalog, artist_photo
from megam.adapters.musicbrainz import MetadataError
from megam.adapters.tags import TagError, audio_length, read_cover
from megam.adapters.vlc import DeviceError
from megam.cli import common
from megam.config import Config
from megam.db.store import Store
from megam.domain.match import match_key, same_alphabet, without_brackets
from megam.domain.models import Album, Artist, Candidate, SourceBlocked, SourceTrack, Track
from megam.usecases import discover, get, library, phone, playlists, repair, search

from .i18n import LANGUAGES, Translator

log = logging.getLogger(__name__)
THEMES = {"": "Violet", "ocean": "Ocean", "forest": "Forest", "sunset": "Sunset", "paper": "Paper",
          "cover": "From the cover", "custom": "Custom"}
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
_JPEG = "data:image/jpeg;base64,"  # how the page hands over a background picture, and gets it back
BLUR, VEIL = (0, 20, 3), (30, 95, 70)  # of the picture: least, most, and at first
PAUSE = 30 * 60  # seconds to leave YouTube alone once it refuses
_OTHER_SCRIPT = re.compile(r"[^\W\d_\u0000-\u024f\u1e00-\u1eff]")  # a letter that is not Latin
FAMOUS = 100_000  # fans: who types this name means them, not an album called the same
PHONE_GONE = "Phone not reachable: open VLC and turn on WiFi Sharing"
RESUMES = 3  # times a copy cut short goes on by itself without an album getting there
SETTLED = 8  # seconds the phone answers before that: VLC has just been opened
SOON = 2 * 60  # seconds until looking whether there is internet or room again
_FULL = re.compile(r"No space left|not enough space|disk is full", re.I)  # as macOS, Windows and SQLite say it
MODES = ("all", "one", "shuffle")  # what the play bar does after a song, in the order of its button
PLAYLIST_COLOURS = 6  # as many as the page has; each list gets one by its number
KEEP_EVERY = 5  # seconds of a song between notes of where it is


def _within(value, limits: tuple[int, int, int]) -> int:
    """A whole number between the limits, or the first one when it is not a number."""
    least, most, first = limits
    try:
        return min(max(int(value), least), most)
    except (TypeError, ValueError, OverflowError):
        return first


def signal_of(name: str):
    """What pauses a player (`SIGSTOP`) or lets it go on; Windows has no such signals, and its
    player is ours, so the name does as well."""
    return getattr(signal, name, name)


def open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path], check=False)


def _from(path: Path, seconds: float) -> Path:
    """The rest of a song as a file of its own: `afplay` cannot start in the middle."""
    cut = Path(tempfile.gettempdir()) / f"megam-from-here{path.suffix}"
    command = ["ffmpeg", "-v", "error", "-y", "-ss", str(seconds), "-i", path, "-map", "0:a", "-c", "copy", cut]
    subprocess.run(command, check=True, capture_output=True, timeout=30)
    return cut


def _sound_end(path: Path) -> float | None:
    """Where to leave a file that ends in a long silence, as videos often do; None to play it all."""
    if not (length := audio_length(path)):
        return None
    skipped = max(length - 60, 0)  # only the end is read, so the song is not kept waiting
    command = ["ffmpeg", "-hide_banner", "-nostats", "-ss", str(skipped), "-i", path,
               "-vn", "-af", "silencedetect=noise=-50dB:d=2", "-f", "null", "-"]
    try:
        said = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stderr  # no console on Windows
    except (OSError, subprocess.SubprocessError):
        return None
    marks = re.findall(r"silence_(start|end): (-?[\d.]+)", said)
    if len(marks) < 2 or marks[-1][0] != "end" or float(marks[-1][1]) < length - skipped - 0.5:
        return None  # no silence, or one with more music after it
    start = skipped + float(marks[-2][1])
    return start + 1 if start > 1 else None  # a file that is all silence is left alone


def start_player(path: Path, start: float = 0, volume: float = 1) -> subprocess.Popen | None:
    """The Mac plays it itself; Windows gets `PagePlayer` from the window; elsewhere the usual app."""
    if sys.platform == "darwin":
        return subprocess.Popen(["afplay", "-v", str(volume), _from(path, start) if start else path])
    open_in_file_manager(path)  # shortcut: no Stop button there
    return None


def notify_desktop(text: str) -> None:
    """A Mac notification; elsewhere nothing yet."""
    if sys.platform == "darwin":
        script = 'display notification (item 1 of argv) with title "ChikiMusic"'
        # the text goes in as an argument: names come from the internet, never into the script
        command = ["osascript", "-e", "on run argv", "-e", script, "-e", "end run", text]
        with suppress(OSError, subprocess.TimeoutExpired):  # downloads wait for it
            subprocess.run(command, check=False, capture_output=True, timeout=10)


def _usable(folder: Path) -> bool:
    if not folder.is_absolute():
        return False
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


class _Halted(SourceBlocked):
    """Nothing can be downloaded for now, whatever the song. Says why, to be translated."""


def _online() -> bool:
    try:
        urllib.request.urlopen("https://www.youtube.com/generate_204", timeout=10).close()
    except urllib.error.HTTPError:
        pass  # an answer all the same
    except (OSError, HTTPException):
        return False
    return True


def _reason(error) -> str:
    """The first line of an error, short enough for a row."""
    lines = str(error).removeprefix("ERROR: ").strip().splitlines()
    return (lines[0] if lines else type(error).__name__)[:120]


def _locked_version(project: Path) -> str:
    found = re.search(r'name = "yt-dlp"\nversion = "([^"]+)"', (project / "uv.lock").read_text(encoding="utf-8"))
    return found[1] if found else "?"


def _summary(items: list, t: Translator) -> str:
    """What the queue has to say once it stops."""
    ready = sum(i.state == "done" for i in items)
    fix = sum(i.state in ("partial", "failed") for i in items)
    parts = [
        t("{n} album ready" if ready == 1 else "{n} albums ready", n=ready) if ready else "",
        t("{n} to fix", n=fix) if fix else "",
    ]
    return ", ".join(p for p in parts if p)


def _metadata(config: Config):
    return DeezerCatalog()  # it has pictures, needs no setup and is rarely busy


def _task(method):
    """One lookup at a time: the page's calls arrive on separate threads."""

    @wraps(method)
    def run(self, *args):
        if not self._busy.acquire(blocking=False):
            raise RuntimeError(self._t("wait for the current task to finish"))
        try:
            self._report()
            return method(self, *args)
        except MetadataError as error:
            if not isinstance(error.__cause__, OSError) or _online():  # it answered, so there is internet
                raise
            raise RuntimeError(self._t("There is no internet connection.")) from error
        except DeviceError as error:
            raise RuntimeError(self._why(error)) from error
        finally:
            self._busy.release()

    return run


def _album(values: dict | None) -> Album | None:
    return Album(**values | {"artist": Artist(**values["artist"])}) if values else None


def _source(store: Store, track: Track) -> str | None:
    """Where the file of a song on this computer came from."""
    return next((f.source_url or "unknown" for f in store.files("mac") if f.track_id == track.id), None)


def _write(file: Path, data) -> None:
    """All of it or nothing, even if the window closes meanwhile."""
    with suppress(OSError):  # not worth stopping a download or a copy for
        file.parent.mkdir(parents=True, exist_ok=True)
        partial = file.with_suffix(".tmp")
        partial.write_text(json.dumps(data), encoding="utf-8")
        os.replace(partial, file)


def _write_bytes(file: Path, data: bytes) -> None:
    """Like `_write`, for a picture."""
    with suppress(OSError):
        file.parent.mkdir(parents=True, exist_ok=True)
        partial = file.with_name(f"{file.name}.tmp")
        partial.write_bytes(data)
        os.replace(partial, file)


def _instead(kept: Path, data: bytes | None) -> Path:
    """Where a picture found to take the place of `data` is: with another in the files, it no longer counts."""
    return kept.with_name(f"{kept.name}.{hashlib.sha1(data or b'').hexdigest()[:12]}")


def _picture_url(data: bytes) -> str:
    kind = "png" if data.startswith(b"\x89PNG") else "jpeg"
    return f"data:image/{kind};base64,{base64.b64encode(data).decode()}"


@dataclass
class Item:
    """One album of the download queue."""

    id: int
    album: Album
    again: bool  # asked for by name, so songs that are only on the phone come too
    state: str = "waiting"  # searching, downloading, done, partial, failed
    note: str = ""
    done: int = 0
    total: int = 0
    saved: Album | None = None  # as recorded, once something was downloaded
    tracks: list = field(default_factory=list)
    missing: list = field(default_factory=list)  # tracks still to be had
    left_out: list = field(default_factory=list)  # titles given up just now: YouTube does not have them
    videos: dict = field(default_factory=dict)  # per missing track, what was found
    searched: set = field(default_factory=set)  # tracks looked for since the download began
    doubtful: set = field(default_factory=set)  # tracks whose search or download failed: no proof of anything
    picked: list = field(default_factory=list)  # (track, video) the user chose
    got: int = 0  # songs downloaded so far
    error: str = ""  # why a download did not work, the last time
    local: bool = False  # opened from the Library: only picked songs are downloaded
    resumed: bool = False  # brought back mid-download: some songs came before `got` counts
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def pending(self) -> bool:
        return self.state in ("waiting", "searching", "downloading")

    def found(self, track_id: int, videos: list) -> None:
        """Add to what was found for a song; those on screen keep their numbers."""
        known = self.videos.setdefault(track_id, [])
        known += [new for new in videos if new[0].url not in {v.url for v, _ in known}]

    def settle(self, t: Translator) -> None:
        """What to say once there is nothing more to try."""
        songs = t("{n} song" if self.got == 1 else "{n} songs", n=self.got)
        if not self.missing:
            self.state = "done"
            self.note = songs if self.got else "" if self.left_out else t("you already had it")
            if self.left_out:
                self.note += ". " * bool(self.note) + t("Not on YouTube: {names}", names=", ".join(self.left_out))
        else:
            self.state = "partial"  # the songs can be picked by hand
            names = ", ".join(t.title for t in self.missing)
            self.note = f"{songs}. " + t("Missing: {names}", names=names)
            if self.error:
                self.note += "  " + t("(download failed: {error})", error=self.error)

    def stored(self) -> dict:
        """What is needed to carry on after the window was closed."""
        waiting = self.pending and not self.cancel.is_set()
        return {
            "album": asdict(self.album),
            "saved": asdict(self.saved) if self.saved else None,
            "missing": [asdict(t) for t in self.missing],
            "again": self.again,
            "local": self.local,
            "picked": [[asdict(track), asdict(video)] for track, video in self.picked],
            "state": "waiting" if waiting else "failed" if self.pending else self.state,
            "note": "" if self.pending else self.note,
        }

    def shown(self) -> dict:
        return {
            "id": self.id,
            "artist": self.album.artist.name,
            "title": self.album.title,
            "cover": self.album.picture,
            "state": self.state,
            "note": self.note,
            "error": self.error,
            "done": self.done,
            "total": self.total,
            "local": self.local,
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
        player=start_player,
        photo=artist_photo,
    ):
        self._config = config
        self._photo, self._covers_sought = photo, None
        self._t = Translator(config.language)
        self._make_metadata, self._make_source = metadata, source
        self._open_web = webbrowser.open
        self._make_cover, self._make_device = cover, device
        self._open, self._notify = open_folder, notify
        self._start_player, self._player = player, None  # the process making sound
        self._songs, self._at = [], 0  # (id, title, artist, seconds, path) of what plays
        self._since, self._paused_at = 0.0, None
        self._waiting, self._kept_at = None, 0  # where last time's song waits for Play; last point written
        self._order, self._failed = [], 0  # of `_songs`, as they play; songs in a row that would not
        self._quiet_from = None  # where the song playing has nothing more to say
        self._mode, self._volume = MODES[0], 100
        self._player_file = config.db_path.with_suffix(".player.json")
        self._player_lock = threading.RLock()
        # apart from the database, which an older ChikiMusic could not open if it had a new table
        self._favourites_file = config.db_path.with_suffix(".favourites.json")
        self._favourites = {"songs": [], "albums": []}  # track ids, the last liked first; (artist, album)
        self._from_favourites, self._album_names = False, {}  # what plays is that list; each song's album
        self._playlists_file = config.db_path.with_suffix(".playlists.json")
        self._playlists: list[dict] = []  # {"id", "name", "colour", "songs": track ids in their order}
        self._from_playlist, self._playlist_name = None, ""  # the playlist in the bar, and what it was called
        self._busy, self._cancel = threading.Lock(), threading.Event()
        self._metadata = None
        self._artists, self._albums = [], []  # the lists on screen
        self._art: dict[tuple[str, str], Path] = {}  # a file of each album, for its cover
        self._queue: list[Item] = []
        self._removed: tuple[int, Item] | None = None  # the last one taken off, and its place
        self._removed_files: tuple | None = None  # where they are, what to call them, their library, records
        self._opened: dict[int, Item] = {}  # Library albums whose songs were looked at
        self._ids = count(1)
        self._lock = threading.Lock()  # guards the queue
        self._worker: threading.Thread | None = None
        self._phone_busy = threading.Lock()
        self._copier: threading.Thread | None = None
        self._joining = threading.RLock()  # guards what is left to copy
        self._taking: tuple | None = None  # (to, keep, phone) of the copy that runs, while more can join it
        self._ahead: list = []  # the albums whose turn has not come
        self._copy_status = {"running": False, "text": "", "done": 0, "total": 0, "result": None}
        self._status = {}
        self._report()
        self._project, self._run = Path(__file__).resolve().parents[3], subprocess.run
        self._pause, self._soon, self._blocked, self._resume = PAUSE, SOON, "", threading.Event()
        self._halted = self._told = ""  # why the queue waits, and what of that was notified
        self._queue_file = config.db_path.with_suffix(".queue.json")
        self._copy_file = config.db_path.with_suffix(".copy.json")
        self._unfinished = {"to": "phone", "pairs": [], "keep": True}  # albums a copy did not get to
        self._phone_since = None  # when it began to answer
        self._resumes = 0  # copies gone on with by itself since an album last got there
        self._choices_file = config.db_path.with_suffix(".choices.jsonl")
        self._new = {"date": "", "albums": [], "seen": []}  # of the artists you have
        self._new_file = config.db_path.with_suffix(".new.json")
        self._looker: threading.Thread | None = None
        self._looked, self._look_error = (0, 0), None
        self._update = {"date": "", "version": ""}  # the newest release seen
        self._update_file = config.db_path.with_suffix(".update.json")
        self._picture_file = config.db_path.with_suffix(".background.jpg")  # a copy, not the user's file
        self._latest_release = releases.latest
        # `run` tells how to close the window, and how to ask for a folder over it
        self._updater, self._close, self._ask_folder = updater, lambda: None, lambda start: None
        self._updating = None  # {"done", "total" in bytes, "ready", "error"} once asked for
        library.forget_removed(config.library_dir)
        self._tidy()
        self._load()

    def _load(self) -> None:
        """Bring back the albums that were not finished, and carry on with them.

        A copy waits for the phone to be there."""
        with suppress(OSError, ValueError, KeyError, TypeError):
            values = json.loads(self._copy_file.read_text(encoding="utf-8"))
            self._unfinished = {key: values[key] for key in self._unfinished}
            self._copy_status["to"] = self._unfinished["to"]
        with suppress(OSError, ValueError, KeyError, TypeError):
            values = json.loads(self._favourites_file.read_text(encoding="utf-8"))
            self._favourites = {"songs": [int(i) for i in values["songs"]],
                                "albums": [[str(artist), str(album)] for artist, album in values["albums"]]}
        with suppress(OSError, ValueError, KeyError, TypeError):
            values = json.loads(self._playlists_file.read_text(encoding="utf-8"))
            self._playlists = [{"id": int(p["id"]), "name": str(p["name"]), "colour": int(p["colour"]),
                                "songs": [int(i) for i in p["songs"]]} for p in values]
        last = None
        with suppress(OSError, ValueError, KeyError, TypeError):
            values = json.loads(self._player_file.read_text(encoding="utf-8"))
            self._mode = values["mode"] if values["mode"] in MODES else MODES[0]
            self._volume = min(max(int(values["volume"]), 0), 100)
            last = values.get("last")
        self._ready_bar(last)
        with suppress(OSError, ValueError, KeyError, TypeError):
            values = json.loads(self._new_file.read_text(encoding="utf-8"))
            [_album(a) for a in values["albums"]]  # all readable, or none
            self._new = {key: values[key] for key in self._new}
        with suppress(OSError, ValueError, KeyError, TypeError):
            values = json.loads(self._update_file.read_text(encoding="utf-8"))
            self._update = {key: str(values[key]) for key in self._update}
            if self._newer_release() and values.get("tried") == self._update["version"]:  # still the old one
                self._updating = {"done": 0, "total": 0, "ready": False, "error": self._t("the app could not be replaced")}
        entries = []
        with suppress(OSError, ValueError, TypeError):
            entries = list(json.loads(self._queue_file.read_text(encoding="utf-8")))
        for values in entries:
            with suppress(ValueError, KeyError, TypeError):  # one that cannot be read must not take the rest
                values["album"], values["saved"] = _album(values["album"]), _album(values["saved"])
                values["missing"] = [Track(**t) for t in values["missing"]]
                values["picked"] = [
                    (Track(**track), Candidate(**video | {"tracks": tuple(SourceTrack(**s) for s in video["tracks"])}))
                    for track, video in values.get("picked", [])
                ]
                self._queue.append(Item(next(self._ids), **values))
        if any(i.pending for i in self._queue):
            self._metadata = self._make_metadata(self._config)
            self._start_worker()

    def _ready_bar(self, last: dict | None) -> None:
        """A song in the play bar from the start, paused: nothing sounds until Play.

        Last time's, where it was; if there is none, or it is gone, one picked by chance."""
        if sys.platform not in ("darwin", "win32") or not self._config.db_path.is_file():  # no bar, or no music
            return
        try:
            with Store(self._config.db_path) as store:
                here = [f.track_id for f in store.files("mac")
                        if f.track_id is not None and (self._config.library_dir / f.path).is_file()]
            if not here:
                return
            if last and last["track"] in here:
                track, point = last["track"], max(float(last["at"]), 0)
            else:
                track, point = random.choice(here), 0
            if self._config.favourites == "yes" and last and last.get("favourites") and track in self._favourites["songs"]:
                self._take_favourites(track)
            elif (self._config.playlists == "yes" and last and (playlist := self._playlist(last.get("playlist")))
                    and track in playlist["songs"]):
                self._take_playlist(track, playlist["id"])
            else:
                self._take_album(track)
        except Exception:  # a database that will not open, a damaged note: an empty bar will do
            logging.getLogger(__name__).info("no song to put in the play bar", exc_info=True)
            return
        self._waiting = self._kept_at = point

    def _save(self) -> None:
        """Call with the queue locked."""
        _write(self._queue_file, [
            i.stored() for i in self._queue
            if (i.pending and not i.cancel.is_set()) or (i.state != "done" and not i.local)
        ])

    def _report(self, text: str = "", done: int = 0, total: int = 0) -> None:
        self._status = {"text": text, "done": done, "total": total}

    def status(self) -> dict:
        """Asked for again and again while something is going on."""
        with self._lock:
            items = [item.shown() for item in self._queue]
            removed = self._removed[1].album.title if self._removed else ""
            new = len({a["ref"] for a in self._new["albums"]} - set(self._new["seen"]))
        copy = self._copy_status | {"left": len(self._unfinished["pairs"])}
        self._advance()
        return self._status | {"items": items, "removed": removed, "copy": copy, "new": new,
                                "removed_files": self._removed_files[1] if self._removed_files else "",
                                "playing": self._playing(),
                                "player": self._now(),
                                "blocked": self._blocked,
                                "version": __version__,
                                "update": self._newer_release(), "updating": self._updating}

    def cancel(self) -> None:
        """Stop the copy after its current song; downloads are removed one by one."""
        self._cancel.set()

    def phone_online(self) -> bool | None:
        """None: no phone set up. Else whether VLC's WiFi sharing answers; asked every few seconds.

        When it is, a copy that was cut short goes on."""
        if not self._config.phone_host:
            return None
        device = self._make_device(self._config)
        try:
            online = device.is_online()
        except (OSError, ValueError):  # a mistyped address is not reachable either
            online = False
        if not online:
            self._phone_since = None
            return False
        self._phone_since = self._phone_since or time.monotonic()
        waits = self._unfinished["pairs"] and not self._phone_busy.locked()
        if waits and self._resumes < RESUMES and time.monotonic() - self._phone_since >= SETTLED:
            with suppress(RuntimeError):  # busy: the next time, then
                if self._list_is_ready(device):
                    self.resume_copy()
                    self._resumes += 1
        return True

    def _list_is_ready(self, device) -> bool:
        """An empty one, where there were songs, is VLC still making it: they would be sent twice."""
        with Store(self._config.db_path) as store:
            if not store.files("phone"):
                return True
        try:
            return bool(device.list_files())
        except Exception as error:  # gone again
            log.warning("the phone does not say what it has: %s", error)
            return False

    # -- settings --

    def settings(self) -> dict:
        return {
            "library_dir": str(self._config.library_dir),
            "phone_host": self._config.phone_host or "",
            "small": self._config.quality == "small",
            "auto_copy": self._config.auto_copy == "yes",
            "remove_sent": self._config.remove_sent == "yes",
            "favourites": self._config.favourites == "yes",
            "side_column": self._config.side_column == "yes",
            "playlists": self._config.playlists == "yes",
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "started": self._has_music(),
            "updates_itself": self._updater.place() is not None,
            "language": self._config.language,
            "languages": LANGUAGES,
            "lang": self._t.language,
            "words": self._t.words,
            "theme": self._config.theme,
            "themes": {key: self._t(name) for key, name in THEMES.items()},
            "appearance": self._config.appearance,
            "look": {
                "accent": self._config.accent,
                "accent2": self._config.accent2,
                "blur": _within(self._config.blur, BLUR),
                "veil": _within(self._config.veil, VEIL),
                "picture": self._picture(),
            },
        }

    def _has_music(self) -> bool:
        if not self._config.db_path.is_file():
            return False
        try:
            with Store(self._config.db_path) as store:
                return bool(store.files("mac") or store.files("phone"))
        except Exception:  # it does not open: the window must, to say so where it matters
            return True

    def _picture(self) -> str:
        """The background picture as the page can show it: it cannot read the disk."""
        try:
            return _JPEG + base64.b64encode(self._picture_file.read_bytes()).decode()
        except OSError:
            return ""

    def _keep_picture(self, picture: str) -> None:
        """The one the page made of the chosen file; empty takes it away."""
        if not picture:
            self._picture_file.unlink(missing_ok=True)
            return
        if not picture.startswith(_JPEG):
            raise ValueError("not a picture")
        data = base64.b64decode(picture.removeprefix(_JPEG), validate=True)
        self._picture_file.parent.mkdir(parents=True, exist_ok=True)
        partial = self._picture_file.with_suffix(".tmp")
        partial.write_bytes(data)
        os.replace(partial, self._picture_file)

    def set_appearance(self, appearance: str) -> None:
        """Light or dark whatever the theme; empty follows the computer. Not a task: always at hand."""
        values = {"appearance": appearance if appearance in ("light", "dark") else ""}
        settings.save(values)
        self._config = replace(self._config, **values)

    def set_side_column(self, on: bool) -> None:
        """The player beside the Library, or below: chosen in the play bar, and kept at once."""
        settings.save({"side_column": "yes" if on else ""})
        self._config = replace(self._config, side_column="yes" if on else "no")

    @_task
    def save_look(
        self,
        accent: str,
        accent2: str,
        blur: int = BLUR[2],
        veil: int = VEIL[2],
        picture: str | None = None,
    ) -> dict:
        """Keep the custom theme, and switch to it. No `picture` leaves the one there is."""
        if picture is not None:
            self._keep_picture(picture)
        values = {
            "theme": "custom",
            "accent": accent if _COLOUR.fullmatch(accent) else "",
            "accent2": accent2 if _COLOUR.fullmatch(accent2) else "",
            "blur": str(_within(blur, BLUR)),
            "veil": str(_within(veil, VEIL)),
        }
        settings.save(values)
        self._config = replace(self._config, **values)
        return self.settings()

    @_task
    def choose_folder(self) -> str:
        """A folder chosen in the system's own window; "" if it was closed."""
        found = self._ask_folder(str(self._config.library_dir))
        return found[0] if found else ""

    @_task
    def save_settings(
        self,
        library_dir: str,
        phone_host: str,
        small: bool,
        auto_copy: bool = False,
        language: str = "",
        theme: str = "",
        remove_sent: bool = True,
        favourites: bool = False,
        side_column: bool = False,
        playlists: bool = False,
    ) -> dict:
        values = {
            "library_dir": library_dir.strip(),
            "phone_host": phone_host.strip(),
            "quality": "small" if small else "best",
            "auto_copy": "yes" if auto_copy else "",
            "remove_sent": "yes" if remove_sent else "no",
            "favourites": "yes" if favourites else "",
            "side_column": "yes" if side_column else "",
            "playlists": "yes" if playlists else "",
            "language": language if language in LANGUAGES else "",
            "theme": theme if theme in THEMES else "",
        }
        before, folder = self._config.library_dir, Path(values["library_dir"] or Config.library_dir).expanduser()
        if folder != before and not _usable(folder):  # the one there may be on a disk not plugged in now
            raise RuntimeError(self._t("This folder cannot be used: {folder}", folder=folder))
        settings.save(values)
        self._config = replace(
            self._config,
            library_dir=folder,
            phone_host=values["phone_host"] or None,
            quality=values["quality"],
            auto_copy=values["auto_copy"] or "no",
            remove_sent=values["remove_sent"],
            favourites=values["favourites"] or "no",
            side_column=values["side_column"] or "no",
            playlists=values["playlists"] or "no",
            language=values["language"],
            theme=values["theme"],
        )
        self._t = Translator(self._config.language)
        if self._config.library_dir != before:
            with Store(self._config.db_path) as store:
                get.owned_tracks(store, self._config.library_dir)  # notes which songs are in this folder
        return self.settings()

    # -- search --

    def _look_for(self, text: str) -> list[Artist]:
        """Artists called so, and those with an album called so."""
        found = self._metadata.search_artists(text)
        latin = same_alphabet(text, "a")[0]  # some are only listed as Okean Elzy
        if not found and latin != match_key(text):
            found = self._metadata.search_artists(latin)
        wanted = match_key(text).replace(" ", "")

        def alike(artist: Artist) -> float:
            return SequenceMatcher(None, match_key(artist.name).replace(" ", ""), wanted).ratio()

        called = [a for a in found if alike(a) == 1] or [a for a in found[:1] if alike(a) >= 0.8]  # misspelled
        called.sort(key=lambda a: -a.fans)
        called = called[:1] + [a for a in called[1:] if a.fans >= 1000]
        if not called or called[0].fans < FAMOUS:
            with suppress(MetadataError):
                known = self._metadata.artists_of_album(text)
                # the search itself puts the artist of a famous album before a small band called the same
                famous = [a for a in known if a.ref == found[0].ref] if found and found[0] not in called else []
                if _OTHER_SCRIPT.search(text):  # BTS, typed in Korean
                    called += [a for a in found if a.fans >= 1000 and not _OTHER_SCRIPT.search(a.name)]
                called = famous + called + known
                if not called and (bare := without_brackets(text)) != text:  # "Artist - Song (Official Video)", pasted
                    called = self._look_for(bare)
        first: dict = {}
        for artist in called + found:
            first.setdefault(artist.ref or artist, artist)
        return list(first.values())

    @_task
    def artists(self, name: str) -> list[dict]:
        self._report(self._t("Looking for {name}...", name=name.strip()))
        self._metadata = self._make_metadata(self._config)
        self._artists = self._look_for(name.strip())
        self._albums = []
        return [
            {"name": a.name, "note": a.disambiguation, "picture": a.picture} for a in self._artists
        ]

    @_task
    def discover(self) -> list[dict]:
        """Artists to try; shown and opened like the results of a search."""
        self._report(self._t("Finding artists you might like..."))
        self._metadata = self._make_metadata(self._config)
        with Store(self._config.db_path) as store:
            owned = {h.artist for h in library.holdings(store) if h.artist}
        found = discover.suggest(self._metadata, sorted(owned - {"Various Artists"}), say=self._t)
        self._artists, self._albums = [artist for artist, _ in found], []
        return [{"name": a.name, "note": why, "picture": a.picture} for a, why in found]

    @_task
    def similar(self, index: int) -> list[dict]:
        """Artists like one on screen, those you have last. Added to the list, so the
        screens behind keep their numbers."""
        artist = self._artists[index]
        self._report(self._t("Finding artists like {name}...", name=artist.name))
        found = self._metadata.related(artist) if hasattr(self._metadata, "related") else []
        with Store(self._config.db_path) as store:
            owned = {match_key(h.artist) for h in library.holdings(store) if h.artist}
        found = sorted(found, key=lambda a: match_key(a.name) in owned)
        start = len(self._artists)
        self._artists += found
        return [
            {"name": a.name, "picture": a.picture, "index": start + n,
             "note": self._t("✓ In your library") if match_key(a.name) in owned else a.disambiguation}
            for n, a in enumerate(found)
        ]

    @_task
    def albums(self, index: int) -> list[dict]:
        """Added to the list, like `similar`, so going back downloads what is on screen."""
        artist = self._artists[index]
        self._report(self._t("Loading the albums of {name}...", name=artist.name))
        with Store(self._config.db_path) as store:
            found = search.albums_with_ownership(self._metadata, store, artist)
        # found by an album typed in the search, the artist has its title for a note
        return [r | {"wanted": r["title"] == artist.disambiguation} for r in self._album_rows(found)]

    def _album_rows(self, found: list) -> list[dict]:
        start = len(self._albums)
        self._albums += [a.album for a in found]
        return [
            {
                "index": start + n,
                "artist": a.album.artist.name,
                "released": a.album.released,
                "title": a.album.title,
                "year": a.album.year or "",
                "type": a.album.type,
                "cover": a.album.picture,
                "fans": a.album.fans,
                "have": sorted({"computer" if p == "mac" else p for p in a.owned + a.maybe}),
            }
            for n, a in enumerate(found)
        ]

    # -- a newer ChikiMusic, asked for once a day; the page only says so --

    def look_for_update(self) -> None:
        if self._updating and not self._updating["error"]:
            return  # one is being put in place
        if self._update["date"] != str(date.today()):
            threading.Thread(target=self._look_for_update, daemon=True).start()

    def _look_for_update(self) -> None:
        try:
            self._update = {"date": str(date.today()), "version": self._latest_release()}
            _write(self._update_file, self._update)
        except Exception as error:  # no network, say: the next start asks again
            log.warning("cannot look for a new version: %s", error)

    def _newer_release(self) -> str:
        version = self._update["version"]
        return version if releases.newer(version, __version__) else ""

    def open_update(self) -> None:
        if version := self._newer_release():
            self._open_web(releases.page(version))

    def update(self) -> None:
        """Get the new version, and restart into it unless something is under way; then `restart` does."""
        app = self._updater.place()
        with self._lock:
            if not app or not self._newer_release() or self._updating and not self._updating["error"]:
                return
            self._updating = {"done": 0, "total": 0, "ready": False, "error": ""}
        threading.Thread(target=self._get_update, args=(app, self._newer_release()), daemon=True).start()

    def _get_update(self, app: Path, version: str) -> None:
        def tell(done: int, total: int) -> None:
            self._updating |= {"done": done, "total": total}

        with suppress(Exception):  # another may have come out since it was looked for; if not, this one will do
            latest = self._latest_release()
            if releases.newer(latest, version):
                version = latest
                self._update |= {"version": version}
        try:
            self._updater.prepare(version, app, tell)
        except Exception as error:
            log.warning("cannot update to %s: %s", version, error)
            self._updating |= {"error": _reason(error)}
            return
        self._updating |= {"ready": True}
        with self._lock:
            busy = any(i.pending for i in self._queue)
        if not busy and not self._phone_busy.locked() and not self._copy_status["running"] and (self._playing() is None or self._now()["paused"]):
            self.restart()

    def restart(self) -> None:
        """Close, and open as the new version. Downloads go on there, and a copy cut short is offered."""
        with self._lock:
            if not self._updating or not self._updating["ready"]:
                return
            self._updating |= {"ready": False}  # not twice
        self.note_player()
        try:
            self._updater.swap(self._updater.place())
        except Exception as error:
            log.warning("cannot replace the app: %s", error)
            self._updating |= {"error": _reason(error)}
            return
        _write(self._update_file, self._update | {"tried": self._update["version"]})
        self._close()

    # What the artists of the Library released is looked up once a day, on a thread of its own.

    def look_for_new(self) -> None:
        with self._lock:
            if self._new["date"] == str(date.today()) or self._looker and self._looker.is_alive():
                return
            self._looker = threading.Thread(target=self._look, daemon=True)
            self._looker.start()

    def _look(self) -> None:
        self._look_error = None
        try:
            names, owned = {}, {}
            with Store(self._config.db_path) as store:
                for h in library.holdings(store):
                    if h.artist and h.artist != "Various Artists":
                        name = names.setdefault(match_key(h.artist), h.artist)  # ROSALÍA is Rosalía
                        owned.setdefault(name, set()).add(h.album)

            def tell(done: int, total: int) -> None:
                self._looked = done, total

            today = date.today()
            found = discover.new_albums(self._make_metadata(self._config), owned, today, tell)
            with self._lock:
                self._new |= {"date": str(today), "albums": [asdict(a) for a in found]}
                _write(self._new_file, self._new)
        except Exception as error:  # nobody may be waiting; the last list stays
            log.warning("cannot look for new albums: %s", error)
            self._look_error = error

    @_task
    def new_albums(self) -> list[dict]:
        """The albums last found; the first time ever, once they are."""
        self.look_for_new()
        while not self._new["date"] and self._looker.is_alive():
            self._report(self._t("Looking for new albums..."), *self._looked)
            self._looker.join(0.2)
        if not self._new["date"]:
            raise self._look_error
        self._metadata = self._metadata or self._make_metadata(self._config)
        with self._lock:
            albums, seen = [_album(a) for a in self._new["albums"]], set(self._new["seen"])
            self._new["seen"] = sorted(seen | {a.ref for a in albums})
            _write(self._new_file, self._new)
        with Store(self._config.db_path) as store:
            rows = self._album_rows(search.with_ownership(store, albums))
        return [row | {"unseen": bool(seen) and album.ref not in seen} for row, album in zip(rows, albums, strict=True)]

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
            for index in indices:
                album = self._albums[index]
                key = album.ref or album.title
                listed = [i for i in self._queue if (i.album.ref or i.album.title) == key]
                if not any(i.pending for i in listed):
                    for item in listed:  # one row per album: asking again replaces it
                        self._queue.remove(item)
                    self._queue.append(Item(next(self._ids), album, again))
                    if self._removed and (self._removed[1].album.ref or self._removed[1].album.title) == key:
                        self._removed = None  # it is back already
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
                    self._worker, self._told = None, ""
                    break
                item.state, item.note = "searching", self._t("finding the songs")
            try:
                if self._see_to(item):
                    worked.append(item)
            except Exception as error:  # nobody foresaw it; the next albums must not wait for ever
                log.exception("the download of %s broke", item.album.title)
                with self._lock:
                    if item.pending:
                        item.state, item.note = "failed", _reason(error)
                    self._save()
        with self._lock:  # those removed meanwhile are no news
            summary = _summary([i for i in self._queue if i in worked], self._t)
        if summary:
            self._notify(summary)

    def _see_to(self, item: Item) -> bool:
        """False: YouTube refused, and it waits for its turn again."""
        with awake():
            over = self._fetch(item)
        if over:
            self._told = ""
            item.searched.clear()
        if item.cancel.is_set() and item.state != "done":
            with self._lock:
                self._stopped(item)
        elif not over:
            self._wait_out_the_block(item)
            return False
        with self._lock:
            self._save()
        self._copy_when_done(item)
        return True

    def _copy_when_done(self, item: Item) -> None:
        """It goes on by itself, and those that are ready meanwhile follow it."""
        for _ in range(2):
            config, left = self._config, self._unfinished
            wanted = config.auto_copy == "yes" and config.phone_host and not item.cancel.is_set()
            if not wanted or not (item.got or item.resumed) or not item.saved:
                return
            # one of another kind is left: this would take its place
            if not left["pairs"] or (left["to"], left["keep"]) == ("phone", config.remove_sent != "yes"):
                with suppress(RuntimeError):  # it stays on the computer, for the Library to copy later
                    return self.to_phone([[item.saved.artist.name, item.saved.title]])
            if self._copier:  # it cannot follow that one, which is being stopped or as the settings were
                self._copier.join()

    def _wait_out_the_block(self, item: Item) -> None:
        self._resume.clear()
        item.state, item.note = "waiting", ""
        if item.cancel.is_set():  # stopped just now
            with self._lock:
                self._stopped(item)
            return
        pause = self._soon if self._halted else self._pause
        until = time.strftime("%H:%M", time.localtime(time.time() + pause))
        why = self._halted or "YouTube is refusing for now. Trying again at {time}."
        self._blocked = self._t(why, time=until)
        first = why != self._told
        if first:  # once, however many times it is tried
            self._told = why
            self._notify(self._blocked)
        # YouTube mostly relents by then; for longer, or for the internet, a laptop is not kept on
        with awake() if first and not self._halted else nullcontext():
            self._resume.wait(pause)
        self._blocked = ""

    def stop_all(self) -> None:
        """Stop every download, the one under way too; they can be tried again."""
        with self._lock:
            for item in [i for i in self._queue if i.pending]:
                item.cancel.set()
                if item.state == "waiting":  # the worker sees to the one it has
                    self._stopped(item)
            self._save()
        self._resume.set()  # nothing left to wait for

    def _stopped(self, item: Item) -> None:
        """Call with the queue locked."""
        if item.local and not item.picked:  # the Library knows what it lacks: no need to list it
            item.state, item.note = "done", ""
            self._opened[item.id] = item
            self._queue = [i for i in self._queue if i is not item]
        else:
            item.state, item.note = "failed", self._t("cancelled")

    def resume(self) -> None:
        """Try now instead of waiting."""
        self._resume.set()

    def _item(self, ident: int) -> Item | None:
        return next((i for i in self._queue if i.id == ident), self._opened.get(ident))

    def retry(self, ident: int) -> None:
        self._retry(lambda item: item.id == ident)

    def retry_all(self) -> None:
        self._retry(lambda item: True)

    def _retry(self, wanted) -> None:
        with self._lock:
            for item in self._queue:
                if item.state in ("failed", "partial") and wanted(item):
                    if item.state == "partial":  # what it got may have moved to the phone
                        item.again = False
                    item.state, item.note, item.error, item.got = "waiting", "", "", 0
                    item.searched.clear()  # stopped while waiting, it still had those of before
                    if not item.local and not item.picked:  # after those picked, the rest is still missing
                        item.missing = []
                    item.cancel.clear()
            self._save()
        self._metadata = self._metadata or self._make_metadata(self._config)
        self._start_worker()

    def find_missing(self, ident: int) -> None:
        """Look for every song an album of the Library lacks."""
        with self._lock:
            item = self._item(ident)
            if not item or item.pending:
                return
            item.local |= item.state == "done"  # a download that was over, and lost songs since
            item.state, item.note, item.error, item.got = "waiting", "", "", 0
            item.picked = []
            item.searched.clear()
            item.cancel.clear()
            if item not in self._queue:
                self._queue.append(item)
            self._save()
        self._start_worker()

    def find_all_missing(self, pairs: list) -> int:
        """`find_missing` for several albums; how many were added to the queue."""
        added = 0
        for ident in self._open_albums(pairs):
            item = self._item(ident) if ident is not None else None
            if not item or item.pending:
                continue
            if item.local or item.state == "done":
                self.find_missing(ident)
            else:  # a download not over yet: go on with it
                self.retry(ident)
            added += 1
        return added

    @_task
    def update_downloader(self) -> str:
        """YouTube changes often; a newer yt-dlp is nearly always the cure."""
        with self._lock:
            if self._worker:
                return self._t("Wait for the downloads to finish first.")
        uv = shutil.which("uv")
        if not uv or not (self._project / "uv.lock").is_file():
            return self._t("To update, download the newest ChikiMusic from its page.")
        self._report(self._t("Updating the downloader..."))
        before = _locked_version(self._project)
        try:
            for command in (["lock", "--upgrade-package", "yt-dlp"], ["sync"]):
                self._run([uv, *command], cwd=self._project, check=True, capture_output=True,
                          text=True, timeout=300)
        except subprocess.CalledProcessError as error:
            return self._t("Update failed: {error}", error=_reason(error.stderr))
        except (OSError, subprocess.TimeoutExpired) as error:
            return self._t("Update failed: {error}", error=_reason(error))
        after = _locked_version(self._project)
        if after == before:
            return self._t("The downloader is already the newest ({version}).", version=after)
        return self._t(
            "Downloader updated from {before} to {after}. Close ChikiMusic and open it again.",
            before=before,
            after=after,
        )

    def remove(self, ident: int) -> None:
        """Take an album off the queue, stopping it first if it is being downloaded."""
        with self._lock:
            if item := next((i for i in self._queue if i.id == ident), None):
                # a copy: the worker may still be busy letting go of this one
                kept = replace(item, cancel=threading.Event(), missing=[*item.missing], picked=[*item.picked])
                kept.resumed |= kept.state == "downloading"
                if kept.pending:
                    kept.state, kept.note = "waiting", ""
                self._removed = self._queue.index(item), kept
                item.cancel.set()
                self._queue.remove(item)
                self._save()

    def undo_remove(self) -> None:
        """Put the album last removed back in its place; its download starts again if it was not over."""
        with self._lock:
            if not self._removed:
                return
            (at, item), self._removed = self._removed, None
            same = lambda other: item.saved and other.saved and other.saved.id == item.saved.id
            if any(i.local and same(i) for i in self._queue):
                return  # opened from the Library meanwhile, and being completed there
            self._queue.insert(at, item)
            self._opened |= {ident: item for ident, other in self._opened.items() if same(other)}
            self._save()
        self._start_worker()

    def clear_finished(self) -> None:
        with self._lock:
            self._queue = [i for i in self._queue if i.state != "done"]

    def _fetch(self, item: Item) -> bool:
        """False: blocked, so the album still has to be done."""
        self._halted = ""
        try:
            if item.picked:
                self._fetch_picked(item)
            elif item.local:
                self._fetch_missing(item)
            else:
                self._fetch_album(item)
        except SourceBlocked:
            return False
        except InterruptedError:
            item.state, item.note = "failed", self._t("cancelled")
        except Exception as error:  # one album must not stop the queue
            try:
                self._see_if_halted(error)
            except _Halted:
                return False
            item.state, item.note = "failed", _reason(error)
        return True

    def _see_if_halted(self, error="") -> None:
        """After a failure: without internet or room the next songs would only fail too."""
        if _FULL.search(str(error)):
            self._halted = "The disk is full. Trying again at {time}."
        elif not _online():
            self._halted = "There is no connection to YouTube. Trying again at {time}."
        if self._halted:
            raise _Halted

    def _fetch_album(self, item: Item) -> None:
        config = self._config
        item.tracks = self._metadata.tracks(item.album)
        if not item.tracks:
            raise RuntimeError(self._t("no track list found"))
        ranked = playlists.rank_candidates(self._make_source(config), item.album, item.tracks)
        matching, url = playlists.usable(ranked, item.album, item.tracks)
        if item.cancel.is_set():
            return
        item.state, item.note, item.done = "downloading", self._t("starting"), 0
        with Store(config.db_path) as store:
            album, tracks = get.save(store, item.album, item.tracks)
            owned = get.owned_tracks(store, config.library_dir)
            if item.again:
                owned = {f.track_id for f in store.files("mac")}
            # the whole album, so what was had before (say, before a restart) shows as done
            item.total, item.done = len(tracks), sum(t.id in owned for t in tracks)
            item.saved, item.missing = album, []
            if url:
                self._download_songs(item, store, tracks, matching, url)
            had = {f.track_id for f in store.files("mac")} if item.again else get.owned_tracks(
                store, config.library_dir
            )
            # what the playlist did not give
            self._find_each(item, store, tracks, [t for t in tracks if t.id not in had | store.unwanted()])
        item.settle(self._t)

    def _fetch_missing(self, item: Item) -> None:
        item.state = "downloading"
        with Store(self._config.db_path) as store:
            owned = get.owned_tracks(store, self._config.library_dir)
            tracks = store.tracks(item.saved.id)
            left = [t for t in tracks if t.id not in owned | store.unwanted()]
            item.done, item.total = 0, len(left)
            self._find_each(item, store, tracks, left)
        item.settle(self._t)

    def _find_each(self, item: Item, store, tracks, left) -> None:
        item.missing, item.left_out = [], []
        for n, track in enumerate(left):
            if item.cancel.is_set():
                item.missing += left[n:]  # not looked for, but missing all the same
                raise InterruptedError("cancelled")
            item.note = self._t("looking for {title}", title=track.title)
            # YouTube refused meanwhile: go on from there, or it would never end
            if track.id in item.searched or not self._find_alone(item, store, tracks, track):
                item.missing.append(track)
            item.searched.add(track.id)
        self._give_up(item, store, tracks)

    def _give_up(self, item: Item, store, tracks) -> None:
        """Do without the songs YouTube was searched for and does not have, as the user would.

        Not when a search or a download failed, the search gave nothing at all, or half the album is
        missing: something else is wrong then."""
        gone = [
            t for t in item.missing
            if t.id not in item.doubtful and (found := item.videos.get(t.id)) and not repair.closest(item.saved, t, found)
            and not repair.good_enough(item.saved, t, [video for video, _ in found])
        ]
        if not gone or 2 * len(item.missing) > len(tracks):
            return
        store.set_unwanted([t.id for t in gone], True)
        item.missing = [t for t in item.missing if t not in gone]
        item.left_out = [t.title for t in gone]
        for track in gone:
            self._note("skip", item, track)

    def _download_songs(
        self, item: Item, store, tracks, matching, url, replace=frozenset()
    ) -> get.Report:
        before, started = item.done, []

        def progress(message: str) -> None:
            # each song starting means the one before is over; failures are taken off at the end
            item.done, item.note = before + len(started), message.split(" ", 2)[-1]
            started.append(message)

        def cancelled() -> bool:
            return item.cancel.is_set()

        download, got = self._make_source(self._config).download, []

        def checked(*args):
            try:
                got.append(download(*args))
                return got[-1]
            except (InterruptedError, SourceBlocked):
                raise
            except Exception as error:
                self._see_if_halted(error)  # now, not once every song has failed
                raise

        try:
            report = get.download_album(
                SimpleNamespace(download=checked),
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
                replace=replace,
            )
        except SourceBlocked:
            item.got += len(got)  # it goes on later, without these
            raise
        item.got += len(report.downloaded)
        item.done = before + len(report.downloaded)
        if report.failed:
            error = report.failed[-1][1]
            if _FULL.search(error):  # it was downloaded, and there was no room to keep it
                self._see_if_halted(error)
            item.error = _reason(error)
            item.doubtful |= {track.id for track, _ in report.failed}
        return report

    def _find_alone(self, item: Item, store, tracks, track) -> bool:
        """Take the song from a video of its own, if one is close enough."""
        found, got, whole = repair.fetch_alone(
            self._make_source(self._config),
            item.saved,
            track,
            lambda matching, url: self._download_songs(item, store, tracks, matching, url),
        )
        item.found(track.id, found)
        if not whole:
            self._see_if_halted()
            item.doubtful.add(track.id)
        if got:
            self._note("auto", item, track, _source(store, track))
        return got

    def _fetch_picked(self, item: Item) -> None:
        item.state, item.error = "downloading", ""
        item.done, item.total = item.got, item.got + len(item.picked)
        replaced, kept = [], []  # wrong songs: swapped, and those that could not be
        with Store(self._config.db_path) as store:
            tracks = store.tracks(item.saved.id)
            while item.picked:
                track, video = item.picked[0]  # stays listed if YouTube refuses
                had = any(f.track_id == track.id for f in store.files("mac"))
                report = self._download_songs(
                    item, store, tracks, repair.one(track, video), video.url,
                    replace=frozenset({track.id}),  # what comes from elsewhere meanwhile too
                )
                item.picked.pop(0)
                if track.id in {t.id for t in report.downloaded}:
                    item.missing = [t for t in item.missing if t.id != track.id]
                    if had:
                        replaced.append(track.title)
                elif had:
                    kept.append(track.title)
        item.settle(self._t)
        if replaced and not item.missing:
            item.note = self._t("Replaced {names}", names=", ".join(replaced))
        if kept:
            item.state = "partial"
            item.note = self._t(
                "Could not replace {names}: {error}. The old file is kept.",
                names=", ".join(kept),
                error=item.error,
            )

    # -- songs a playlist did not give --

    def open_album(self, artist: str, title: str) -> int | None:
        """The id to ask `songs` with, for an album of the Library."""
        return self._open_albums([(artist, title)])[0]

    def _open_albums(self, pairs: list) -> list[int | None]:
        keys = [(match_key(artist), match_key(title)) for artist, title in pairs]
        found = {key: [] for key in keys}
        with Store(self._config.db_path) as store:
            mac = {f.track_id for f in store.files("mac")}
            have = mac | {f.track_id for f in store.files("phone")}
            for album in store.albums():
                key = match_key(album.artist.name), match_key(album.title)
                if key in found:
                    found[key].append((album, store.tracks(album.id)))
        return [self._open_album(found[key], mac, have) for key in keys]

    def _open_album(self, found: list, mac: set, have: set) -> int | None:
        if not found:
            return None  # phone files that were never matched to an album
        album, tracks = max(
            found, key=lambda f: (sum(t.id in mac for t in f[1]), sum(t.id in have for t in f[1]))
        )
        with self._lock:
            known = [*self._queue, *self._opened.values()]
            if item := next((i for i in known if i.saved and i.saved.id == album.id), None):
                return item.id
            item = Item(next(self._ids), album, False, "done", saved=album, tracks=tracks, local=True)
            item.missing = [t for t in tracks if t.id not in have]
            self._opened[item.id] = item
        return item.id

    def songs(self, ident: int) -> list[dict]:
        """Every song of an album in the queue, and where it stands."""
        item = self._item(ident)
        if not item:
            return []
        with Store(self._config.db_path) as store:
            tracks = store.tracks(item.saved.id) if item.saved else item.tracks
            mac = {f.track_id for f in store.files("mac") if (self._config.library_dir / f.path).is_file()}
            phone_ = {f.track_id for f in store.files("phone")}
            unwanted = store.unwanted()
        # with nothing under way, what is not here is missing: files come and go
        settled = item.state == "done" or item.local and not item.pending
        missing = {t.id for t in (tracks if settled else item.missing)}

        def state(track) -> str:
            if track.id in mac:
                return "have"
            if track.id in phone_:
                return "phone"
            if track.id in unwanted:
                return "unwanted"
            return "missing" if track.id in missing else "waiting"

        liked = set(self._favourites["songs"])
        rows = [
            {"id": t.id, "number": t.number, "title": t.title, "seconds": t.duration, "state": state(t),
             "liked": t.id in liked}
            for t in tracks
        ]
        for row in rows:  # what the search found for it, if there was one: None when nothing good
            if row["state"] == "missing" and row["id"] in item.videos:
                row["found"] = next((v for v in self._videos(item, row["id"]) if v.pop("likely")), None)
        return rows

    def _videos(self, item: Item, track_id: int) -> list[dict]:
        """What was found for a song: the likely ones first. `number` is what the page calls it by."""
        track = next(t for t in self._tracks_of(item) if t.id == track_id)
        videos = [v for v, _ in item.videos[track_id]]
        good = repair.likely(item.saved, track, videos)
        return [
            {"title": v.title, "channel": v.channel, "seconds": v.tracks[0].duration, "number": videos.index(v),
             "likely": v in good, "own": repair.own(item.saved, v),
             "versions": sorted(repair.other_versions(item.saved, track, v))}
            for v in [*good, *(v for v in videos if v not in good)]
        ]

    def _note(self, action: str, item: Item, track: Track, chosen: str | None = None, had: str | None = None) -> None:
        """Write down how a missing song was resolved, to find better rules from later.

        "use", "swap" (`had` was wrong), "without" and "again" are the user's; "auto" and "skip" are ours."""
        offered = self._videos(item, track.id) if item.videos.get(track.id) else []
        for video in offered:
            candidate, score = item.videos[track.id][video.pop("number")]
            video |= {"url": candidate.url, "score": round(score, 2)}
        album = item.saved
        line = {"at": datetime.now().isoformat(timespec="milliseconds"), "action": action,
                "artist": album.artist.name, "album": album.title, "year": album.year, "mbid": album.mbid,
                "title": track.title, "disc": track.disc, "number": track.number, "seconds": track.duration,
                "chosen": chosen, "had": had, "offered": offered}  # as shown: the first was the suggestion
        with suppress(OSError), self._choices_file.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")

    def _tracks_of(self, item: Item) -> list[Track]:
        with Store(self._config.db_path) as store:
            return store.tracks(item.saved.id)

    def listen(self, ident: int, track_id: int, number: int) -> None:
        """Open a video found, to hear it before choosing."""
        self._open_web(self._item(ident).videos[track_id][number][0].url)

    def do_without(self, ident: int, track_ids: list[int], without: bool = True) -> None:
        """These songs no longer count as missing, or do again."""
        if not (item := self._item(ident)):
            return
        with self._lock, Store(self._config.db_path) as store:
            store.set_unwanted(track_ids, without)
            item.missing = [t for t in item.missing if t.id not in track_ids]
            if not without:
                item.missing += [t for t in store.tracks(item.saved.id) if t.id in track_ids]
            elif item.state == "partial" and not item.missing:
                item.state, item.note = "done", ""
            self._save()
        for track in self._tracks_of(item):
            if track.id in track_ids:
                self._note("without" if without else "again", item, track)

    # -- the play bar --

    def like_song(self, track_id: int) -> None:
        """Put the song among the favourites, or take it out."""
        with self._player_lock:
            songs = self._favourites["songs"]
            if track_id in songs:
                songs.remove(track_id)
            else:
                songs.insert(0, track_id)
            _write(self._favourites_file, self._favourites)

    def like_album(self, artist: str, album: str) -> bool:
        """Keep the album at the top of the Library, or let it go; whether it is kept now."""
        key = match_key(artist), match_key(album)
        with self._player_lock:
            albums = self._favourites["albums"]
            kept = [pair for pair in albums if (match_key(pair[0]), match_key(pair[1])) != key]
            if liked := len(kept) == len(albums):
                kept.append([artist, album])
            self._favourites["albums"] = kept
            _write(self._favourites_file, self._favourites)
        return liked

    def _favourite_tracks(self) -> list[tuple]:
        """(track, its album, its file) of the favourite songs on this computer, the last liked first."""
        with self._player_lock:
            liked = list(self._favourites["songs"])
        return self._listed_tracks(liked)

    def _listed_tracks(self, idents: list[int]) -> list[tuple]:
        """(track, its album, its file) of those of these songs that are on this computer, in their order."""
        if not idents:
            return []
        found = []
        with Store(self._config.db_path) as store:
            paths = {f.track_id: self._config.library_dir / f.path for f in store.files("mac")}
            for ident in idents:
                if ident in paths and paths[ident].is_file() and (album := store.album_of(ident)):
                    track = next(t for t in store.tracks(album.id) if t.id == ident)
                    found.append((track, album, paths[ident]))
        return found

    def favourite_songs(self) -> list[dict]:
        return [
            {"id": track.id, "number": number, "title": track.title, "artist": album.artist.name,
             "seconds": track.duration, "state": "have", "liked": True}
            for number, (track, album, _) in enumerate(self._favourite_tracks(), 1)
        ]

    # -- playlists --

    def _playlist(self, ident) -> dict | None:
        return next((p for p in self._playlists if p["id"] == ident), None)

    def playlists(self) -> list[dict]:
        """The lists, each with what of it is on this computer."""
        with self._player_lock:
            lists = [(p["id"], p["name"], p["colour"], list(p["songs"])) for p in self._playlists]
        here = {track.id: track.duration or 0 for track, _, _ in
                self._listed_tracks(list(dict.fromkeys(i for *_, songs in lists for i in songs)))}
        return [{"id": ident, "name": name, "colour": colour, "count": sum(i in here for i in songs),
                 "seconds": sum(here.get(i, 0) for i in songs)} for ident, name, colour, songs in lists]

    def playlist_songs(self, ident: int) -> list[dict]:
        with self._player_lock:
            songs = list((self._playlist(ident) or {"songs": []})["songs"])
            liked = set(self._favourites["songs"])
        return [
            {"id": track.id, "number": number, "title": track.title, "artist": album.artist.name,
             "seconds": track.duration, "state": "have", "liked": track.id in liked}
            for number, (track, album, _) in enumerate(self._listed_tracks(songs), 1)
        ]

    def create_playlist(self, name: str, track_ids: list[int] | None = None) -> int | None:
        """A new list, with these songs; its number, or None without a name."""
        if not (name := name.strip()):
            return None
        with self._player_lock:
            used = [p["colour"] for p in self._playlists]
            colour = min(range(PLAYLIST_COLOURS), key=used.count)  # the one worn least
            ident = max((p["id"] for p in self._playlists), default=0) + 1
            self._playlists.append({"id": ident, "name": name, "colour": colour,
                                    "songs": list(dict.fromkeys(track_ids or []))})
            _write(self._playlists_file, self._playlists)
        return ident

    def rename_playlist(self, ident: int, name: str) -> None:
        with self._player_lock:
            if (playlist := self._playlist(ident)) and name.strip():
                playlist["name"] = name.strip()
                if ident == self._from_playlist:
                    self._playlist_name = playlist["name"]
                _write(self._playlists_file, self._playlists)

    def delete_playlist(self, ident: int) -> None:
        """Only the list goes: its songs stay, and one playing from it goes on."""
        with self._player_lock:
            self._playlists = [p for p in self._playlists if p["id"] != ident]
            if ident == self._from_playlist:
                self._from_playlist = None  # its number may be given to another
                self._keep_player()
            _write(self._playlists_file, self._playlists)

    def add_to_playlist(self, ident: int, track_ids: list[int]) -> int:
        """Put these songs at the end, but those already there; how many went in."""
        with self._player_lock:
            if not (playlist := self._playlist(ident)):
                return 0
            new = [i for i in dict.fromkeys(track_ids) if i not in playlist["songs"]]
            playlist["songs"] += new
            self._playlist_changed(ident)
        return len(new)

    def remove_from_playlist(self, ident: int, track_id: int) -> None:
        with self._player_lock:
            if (playlist := self._playlist(ident)) and track_id in playlist["songs"]:
                playlist["songs"].remove(track_id)
                self._playlist_changed(ident)

    def move_in_playlist(self, ident: int, track_id: int, before: int | None = None) -> None:
        """Put the song before another, or at the end. Songs not on this computer keep their places."""
        with self._player_lock:
            if not (playlist := self._playlist(ident)) or track_id not in (songs := playlist["songs"]):
                return
            if before == track_id:
                return
            songs.remove(track_id)
            songs.insert(songs.index(before) if before in songs else len(songs), track_id)
            self._playlist_changed(ident)

    def _playlist_changed(self, ident: int) -> None:
        """Keep it; the list playing goes on in its new order, while the song playing is still in it."""
        _write(self._playlists_file, self._playlists)
        if ident != self._from_playlist or not self._songs:
            return
        playing = self._songs[self._at][0]
        if any(track.id == playing for track, _, _ in self._listed_tracks(self._playlist(ident)["songs"])):
            self._take_playlist(playing, ident)

    # -- playing --

    def play(self, track_id: int, favourites: bool = False, playlist: int | None = None) -> None:
        """Play a song and go on through its album, the favourites or a playlist; on the one playing,
        pause or go on."""
        def take():
            if playlist is not None:
                return self._take_playlist(track_id, playlist)
            return (self._take_favourites if favourites else self._take_album)(track_id)

        with self._player_lock:
            if self._playing() != track_id:
                self._start(take())
            elif (favourites, playlist) == (self._from_favourites, self._from_playlist):
                return self.pause()
            else:
                take()  # the same song goes on, and another list follows it
                if self._paused_at is not None or self._waiting is not None:
                    self.pause()
            self._keep_player()

    def _take_favourites(self, track_id: int) -> int:
        """Put the favourites in the play bar; where the song is among them."""
        at = self._take_list(track_id, self._favourite_tracks())
        self._from_favourites, self._from_playlist, self._playlist_name = True, None, ""
        return at

    def _take_playlist(self, track_id: int, ident: int) -> int:
        """Put a playlist in the play bar; where the song is in it."""
        if not (playlist := self._playlist(ident)):
            raise RuntimeError(self._t("that song is not on this computer"))
        at = self._take_list(track_id, self._listed_tracks(playlist["songs"]))
        self._from_favourites, self._from_playlist, self._playlist_name = False, ident, playlist["name"]
        return at

    def _take_list(self, track_id: int, found: list[tuple]) -> int:
        """Songs of several albums in the play bar; where the one asked for is among them."""
        at = next((i for i, (track, _, _) in enumerate(found) if track.id == track_id), None)
        if at is None:
            raise RuntimeError(self._t("that song is not on this computer"))
        for track, album, path in found:  # for the covers
            self._art[match_key(album.artist.name), match_key(album.title)] = path
        self._songs = [(track.id, track.title, album.artist.name, audio_length(path) or track.duration, path)
                       for track, album, path in found]
        self._album_names = {track.id: album.title for track, album, _ in found}
        self._at, self._failed = at, 0
        self._reorder(at)
        return at

    def _take_album(self, track_id: int) -> int:
        """Put the song's album in the play bar; where the song is in it."""
        with Store(self._config.db_path) as store:
            album = store.album_of(track_id)
            paths = {f.track_id: self._config.library_dir / f.path for f in store.files("mac")}
            tracks = store.tracks(album.id) if album else []
        songs = [
            # the file's own length: the catalogue's can be shorter, and `scan` and `import` record none
            (t.id, t.title, album.artist.name, audio_length(paths[t.id]) or t.duration, paths[t.id])
            for t in tracks
            if t.id in paths and paths[t.id].is_file()
        ]
        at = next((i for i, song in enumerate(songs) if song[0] == track_id), None)
        if at is None:
            raise RuntimeError(self._t("that song is not on this computer"))
        self._songs, self._from_favourites = songs, False
        self._from_playlist, self._playlist_name = None, ""
        self._album_names = {song[0]: album.title for song in songs}
        self._art[match_key(album.artist.name), match_key(album.title)] = songs[at][4]
        self._at, self._failed = at, 0
        self._reorder(at)
        return at

    def _start(self, at: int, start: float = 0) -> None:
        self._silence()
        self._waiting = None
        self._at, self._since, self._paused_at = at, time.monotonic() - start, None
        path = self._songs[at][4]  # no player back: another app plays it
        self._quiet_from = _sound_end(path)
        self._player = self._start_player(path, start, self._volume / 100)

    def _start_again(self, point: float) -> None:
        """The song playing, from that point; it goes on as it was if its file has left for the phone."""
        if not self._songs[self._at][4].is_file():
            return
        paused = self._paused_at is not None
        self._start(self._at, point)
        if paused:
            self.pause()

    def _reorder(self, at: int) -> None:
        """The album's order; shuffled, the song at `at` comes first and the others by chance."""
        self._order = list(range(len(self._songs)))
        if self._mode == "shuffle":
            self._order.remove(at)
            random.shuffle(self._order)
            self._order.insert(0, at)

    def _following(self, step: int) -> int | None:
        """The song `step` places on, round and round; files gone meanwhile are passed over."""
        if step > 0 and self._mode == "shuffle" and self._at == self._order[-1]:
            self._order.remove(self._at)  # all heard: another round, in another order
            random.shuffle(self._order)
            self._order.append(self._at)  # so it does not come twice in a row
        here = self._order.index(self._at)
        turn = (self._order[(here + step * n) % len(self._order)] for n in range(1, len(self._order) + 1))
        return next((i for i in turn if self._songs[i][4].is_file()), None)

    def _silence(self) -> None:
        if self._player:
            self._player.kill()  # a paused one would not notice a polite request
            self._player = None

    def stop(self) -> None:
        with self._player_lock:
            player = self._player
            self._silence()
            if release := getattr(player, "release", None):  # the page's player holds on to its song
                release()
            self._songs, self._paused_at, self._waiting = [], None, None
            self._keep_player()  # closed by hand: that song is not the one brought back

    def quit_player(self) -> None:
        """The window is going: end the sound, and keep the song for next time."""
        with self._player_lock:
            self._keep_player()
            self._silence()

    def pause(self) -> None:
        """Pause, or go on from there."""
        with self._player_lock:
            if self._waiting is not None:  # brought back from last time: nothing sounds yet
                if self._songs[self._at][4].is_file():
                    self._start(self._at, self._waiting)
                else:
                    self.stop()
                return
            if not self._player:
                return
            if self._paused_at is None:
                self._player.send_signal(signal_of("SIGSTOP"))
                self._paused_at = time.monotonic()
            else:
                self._player.send_signal(signal_of("SIGCONT"))
                self._since += time.monotonic() - self._paused_at
                self._paused_at = None
            self._keep_player()

    def seek(self, fraction: float) -> None:
        """Go to that point of the song playing."""
        with self._player_lock:
            if self._playing() is None or not (seconds := self._songs[self._at][3]):
                return
            point = round(min(max(fraction, 0), 0.99) * seconds, 1)
            if self._waiting is not None:
                self._waiting = point
            else:
                self._start_again(point)
            self._keep_player()

    def change_mode(self) -> None:
        """On to the next of: repeat all, repeat one, shuffle."""
        with self._player_lock:
            self._mode = MODES[(MODES.index(self._mode) + 1) % len(MODES)]
            if self._songs:
                self._reorder(self._at)
            self._keep_player()

    def set_volume(self, volume: float, done: bool = True) -> None:
        """From 0 to 100; `done` is false while the slider is still being moved."""
        with self._player_lock:
            self._volume = min(max(round(volume), 0), 100)
            if done:
                self._keep_player()
            if live := getattr(self._player, "set_volume", None):
                live(self._volume / 100)
            elif done and self._player and self._playing() is not None:  # `afplay` takes it only at the start
                self._start_again(round(self._elapsed(), 1))

    def _elapsed(self) -> float:
        """Seconds into the song in the bar."""
        if self._waiting is not None:
            return self._waiting
        return (self._paused_at or time.monotonic()) - self._since

    def _keep_player(self) -> None:
        """The settings of the bar, and what is in it: it comes back when the window opens again."""
        with self._player_lock:
            last = None
            if self._songs and (self._player or self._waiting is not None):
                last = {"track": self._songs[self._at][0], "at": round(self._elapsed(), 1)}
            self._kept_at = last["at"] if last else 0
            if last and self._from_favourites:
                last["favourites"] = True
            if last and self._from_playlist is not None:
                last["playlist"] = self._from_playlist
            _write(self._player_file, {"mode": self._mode, "volume": self._volume, "last": last})

    def note_player(self) -> None:
        """Keep the song as the window closes, unless the bar is busy.

        The window waits for this, and on Windows a busy bar waits for the window: neither would
        ever end. The point written some seconds before does as well then."""
        if self._player_lock.acquire(blocking=False):
            try:
                self._keep_player()
            finally:
                self._player_lock.release()

    def playlist(self) -> dict:
        """The songs of the list playing: an album, the favourites or a playlist."""
        with self._player_lock:
            liked = set(self._favourites["songs"])
            album = self._album_names[self._songs[0][0]] if self._songs else ""
            return {
                "album": self._t("Favourites") if self._songs and self._from_favourites
                else self._songs and self._playlist_name or album,
                "favourites": self._from_favourites,
                "playlist": self._from_playlist,
                "mixed": self._from_favourites or bool(self._playlist_name),  # each song names its artist
                "songs": [{"id": i, "title": title, "artist": artist, "seconds": s, "liked": i in liked}
                          for i, title, artist, s, _ in self._songs],
            }

    def skip(self, step: int) -> None:
        with self._player_lock:
            if (self._player or self._waiting is not None) and (at := self._following(step)) is not None:
                self._start(at)
                self._keep_player()

    def _advance(self) -> None:
        """When a song has finished, what the mode says comes next."""
        with self._player_lock:
            if not self._player:
                return
            if (code := self._player.poll()) is None:
                at = getattr(self._player, "at", None)  # the page knows; our clock runs on while Windows sleeps
                if at is not None and self._paused_at is None:
                    self._since = time.monotonic() - at
                quiet = self._paused_at is None and self._quiet_from is not None
                if not quiet or time.monotonic() - self._since < self._quiet_from:
                    if abs(self._elapsed() - self._kept_at) >= KEEP_EVERY:  # should the app be killed
                        self._keep_player()
                    return
                code = 0  # only silence is left: as good as over
            self._failed = self._failed + 1 if code else 0
            again = self._mode == "one" and not code and self._songs[self._at][4].is_file()
            at = self._at if again else self._following(1)
            if at is None or self._failed >= len(self._songs):  # nothing left that plays
                self.stop()
            else:
                self._start(at)
                self._keep_player()

    def _playing(self) -> int | None:
        with self._player_lock:
            if self._waiting is not None or (self._player and self._player.poll() is None):
                return self._songs[self._at][0]
            return None

    def _now(self) -> dict | None:
        with self._player_lock:
            if self._playing() is None:
                return None
            ident, title, artist, seconds, _path = self._songs[self._at]
            return {
                "id": ident,
                "liked": ident in self._favourites["songs"],
                "favourites": self._from_favourites,
                "playlist": self._from_playlist,
                "title": title,
                "artist": artist,
                "album": self._album_names[ident],
                "seconds": seconds,
                "elapsed": int(self._elapsed()),
                "paused": self._paused_at is not None or self._waiting is not None,
                "waiting": self._waiting is not None,  # ready since the start, not played yet
                "mode": self._mode,
                "volume": self._volume,
            }

    def videos(self, ident: int, track_id: int) -> list[dict]:
        """Videos to choose from for one missing song."""
        if not (item := self._item(ident)):
            return []
        if not item.videos.get(track_id):
            track = next(t for t in self._tracks_of(item) if t.id == track_id)
            source = self._make_source(self._config)
            try:
                item.found(track_id, repair.find_song(source, item.saved, track))
            except Exception as error:
                if _online():
                    raise
                raise RuntimeError(self._t("There is no internet connection.")) from error
        return self._videos(item, track_id)

    def pick_video(self, ident: int, track_id: int, number: int) -> None:
        with self._lock:
            if not (item := self._item(ident)):
                return
            with Store(self._config.db_path) as store:
                track = next(t for t in store.tracks(item.saved.id) if t.id == track_id)
                store.set_unwanted([track_id], False)
                had = _source(store, track)
            chosen = item.videos[track_id][number][0]
            self._note("swap" if had else "use", item, track, chosen.url, had)
            if item not in self._queue and item.state != "downloading":  # taken off earlier: start clean
                item.picked = []
            if not item.pending:
                item.cancel.clear()
            item.picked.append((track, chosen))
            if item not in self._queue:
                self._queue.append(item)
            if self._playing() == track_id:
                self.stop()
            if item.state != "downloading":
                item.state, item.note = "waiting", self._t("next: {title}", title=track.title)
            self._save()
        self._start_worker()

    def library(self) -> list[dict]:
        with Store(self._config.db_path) as store:
            if not self._worker and not self._phone_busy.locked():  # nothing of ours is moving files
                try:
                    get.owned_tracks(store, self._config.library_dir)  # notes what was deleted or put back by hand
                except OSError as error:  # a folder that cannot be read: what is known will do
                    log.warning("cannot look at the music folder: %s", error)
            found = library.holdings(store)
        for h in found:
            if h.files:
                self._art[match_key(h.artist), match_key(h.album)] = self._config.library_dir / h.files[-1].path
        with self._player_lock:
            liked = {(match_key(artist), match_key(album)) for artist, album in self._favourites["albums"]}
        return [
            {"artist": h.artist, "album": h.album, "computer": h.mac, "phone": h.phone,
             "liked": self._config.favourites == "yes" and (match_key(h.artist), match_key(h.album)) in liked,
             "both": h.both, "missing": h.missing, "songs": h.songs,
             "computer_size": h.to_copy_size, "phone_size": h.phone_size,
             "computer_total": sum(f.size or 0 for f in h.files)}
            for h in found
            if h.artist and h.album
        ]

    def strays(self) -> dict:
        """Songs on this computer that no known album has: `library` cannot show them, nor the phone get them.

        Not those the phone has from the same video: they are only old copies."""
        with Store(self._config.db_path) as store:
            sent = {f.source_url for f in store.files("phone")} - {None}
            paths = [Path(f.path) for f in store.files("mac") if not f.track_id and f.source_url not in sent
                     and (self._config.library_dir / f.path).is_file()]
        return {"songs": len(paths), "folders": sorted({p.parent.as_posix() for p in paths})}

    def remove_files(self, pairs: list, sent: bool = False) -> int:
        """Take albums off this computer; how many songs went. `undo_remove_files` brings back the
        last ones. `sent`: only if the phone is there and has every one of the songs."""
        keys = {(match_key(artist), match_key(title)) for artist, title in pairs}
        named = lambda album: (match_key(album.artist.name), match_key(album.title)) in keys
        self._phone_task()  # not while they are being copied
        try:
            self._not_downloading(keys, waiting=True)
            folder = self._config.library_dir
            with Store(self._config.db_path) as store:
                if sent:
                    self._check_on_phone(store, keys)
                if (now := self._now()) and (match_key(now["artist"]), match_key(now["album"])) in keys:
                    self.stop()
                aside, gone = library.remove(store, folder, pairs)
            if not gone:
                return 0  # what was removed before can still come back
            if self._removed_files:
                shutil.rmtree(self._removed_files[0], ignore_errors=True)
            name = pairs[0][1] if len(pairs) == 1 else self._t("{n} albums", n=len(pairs))
            self._removed_files = aside, name, folder, gone, keys
            with self._lock:  # or trying all again would download them
                for item in [i for i in self._queue if not i.pending and named(i.saved or i.album)]:
                    self._queue.remove(item)
                    if item.saved:  # its songs may be on a screen
                        item.local = True
                        self._opened[item.id] = item
                self._save()
            return len(gone)
        finally:
            self._phone_busy.release()

    def _not_downloading(self, keys: set, waiting: bool = False) -> None:
        """`waiting`: nor about to. One that waits looks at what is here when it starts."""
        with self._lock:
            albums = [i.saved or i.album for i in self._queue if i.pending and (waiting or i.state != "waiting")]
        if any((match_key(a.artist.name), match_key(a.title)) in keys for a in albums):
            raise RuntimeError(self._t("Wait for the downloads to finish first."))

    def _check_on_phone(self, store: Store, keys: set) -> None:
        try:
            listed = {f.path for f in self._make_device(self._config).list_files()}
        except DeviceError as error:
            raise RuntimeError(self._why(error)) from error
        there = {f.track_id for f in store.files("phone") if f.path in listed}
        for h in library.holdings(store):
            if (match_key(h.artist), match_key(h.album)) in keys and any(f.track_id not in there for f in h.files):
                raise RuntimeError(self._t("{name} is no longer on the phone. Read the phone again.", name=h.album))

    def undo_remove_files(self) -> None:
        self._phone_task()
        try:
            if self._removed_files:
                aside, _, folder, gone, keys = self._removed_files
                self._not_downloading(keys)  # or they would be there twice
                with Store(self._config.db_path) as store:
                    library.bring_back(store, folder, aside, gone)
                self._removed_files = None  # only now: after an error it can be tried again
        finally:
            self._phone_busy.release()

    def cover(self, artist: str, album: str) -> str:
        """The album's picture as a data URL, "" if there is none."""
        kept, data = self._own_cover(artist, album)
        with suppress(OSError):  # none found for it, as a rule
            data = _instead(kept, data).read_bytes()
        return _picture_url(data) if data else ""

    def _own_cover(self, artist: str, album: str) -> tuple[Path, bytes | None]:
        """What its files have; a copy is kept, and where: the files leave for the phone."""
        keys = match_key(artist), match_key(album)
        kept = self._config.db_path.parent / "covers" / hashlib.sha1("\n".join(keys).encode()).hexdigest()
        data = None
        if (file := self._art.get(keys)) and file.is_file():
            with suppress(TagError):
                data = read_cover(file)
        if data:
            _write_bytes(kept, data)
        elif kept.is_file():
            data = kept.read_bytes()
        return kept, data

    def look_for_covers(self) -> None:
        """Once a day, unseen: for albums with no picture, or one that others have too, as a photo of the artist."""
        with self._lock:
            if self._covers_sought == date.today():
                return
            self._covers_sought = date.today()
        threading.Thread(target=self._look_for_covers, daemon=True).start()

    def _look_for_covers(self, pause: float = 0.3) -> None:
        albums, times, silent = [], Counter(), 0
        for row in self.library():
            with suppress(Exception):  # one odd file must not leave the rest without
                kept, data = self._own_cover(row["artist"], row["album"])
                place = _instead(kept, data)
                times[place.suffix] += 1
                albums.append((row["artist"], row["album"], place, bool(data)))
        for artist, album, place, has in albums:
            if has and times[place.suffix] == 1 or place.exists():
                continue
            try:
                if found := album_cover(artist, album):
                    _write_bytes(place, found)
                silent = 0
            except OSError:
                silent += 1
                if silent == 3:  # no internet: the next time the window asks
                    self._covers_sought = None
                    return
            except Exception as error:
                log.warning("no cover for %s - %s: %s", artist, album, error)
            time.sleep(pause)  # Deezer refuses many at once

    def artist_picture(self, artist: str) -> str:
        """The artist's photo as a data URL, "" if there is none. Asked of Deezer once, then kept."""
        key = match_key(artist) or artist
        kept = self._config.db_path.parent / "artists" / hashlib.sha1(key.encode()).hexdigest()
        if kept.is_file():
            data = kept.read_bytes()
        else:
            try:
                data = self._photo(artist)
            except (OSError, ValueError, MetadataError) as error:  # no network: asked again next time
                log.warning("cannot get the photo of %s: %s", artist, error)
                return ""
            _write_bytes(kept, data)  # empty too: an artist with no photo is not asked about again
        return _picture_url(data) if data else ""

    def _why(self, error: Exception) -> str:
        """What went wrong with the phone, for the user; the details go to the log."""
        log.warning("phone: %s", error)
        gone = isinstance(error, DeviceError) and error.__cause__ and not isinstance(error.__cause__, urllib.error.HTTPError)
        return self._t(PHONE_GONE) if gone else str(error)

    def _copy(self, one) -> dict:
        """Run `one(store, device, artist, album, progress)` for each album ahead."""
        device = self._make_device(self._config)
        copied, failed = 0, []
        with Store(self._config.db_path) as store:
            number = 0
            while pair := self._next_to_copy():
                number += 1
                artist, album = pair
                label = f"{artist} - {album}"
                with self._joining:
                    self._copy_status |= {"album": number, "albums": number + len(self._ahead)}

                def progress(done, total, label=label):
                    self._copy_status |= {"text": label, "done": done, "total": total}

                progress(0, 0)
                try:
                    report = one(store, device, artist, album, progress)
                except Exception as error:  # the phone is gone: the next albums would only wait for it
                    failed.append(self._why(error))
                    break
                copied += len(report.verified)
                if report.kept and not device.is_online():
                    log.warning("phone: %s", report.kept)
                    failed.append(self._t(PHONE_GONE))  # its songs are tried again, so not one by one
                    break
                failed += [f"{name}: {reason}" for name, reason in report.kept]
                with self._joining:
                    if pair not in self._ahead:
                        self._done_with([pair])
                self._resumes = 0
        return {"copied": copied, "failed": failed}

    def _remember(self, to: str, pairs: list, keep: bool) -> None:
        self._unfinished = {"to": to, "pairs": pairs, "keep": keep}
        _write(self._copy_file, self._unfinished)

    def _done_with(self, pairs: list) -> None:
        with self._joining:
            old = self._unfinished
            self._remember(old["to"], [p for p in old["pairs"] if p not in pairs], old["keep"])

    def _next_to_copy(self) -> list | None:
        with self._joining:
            if self._ahead and not self._cancel.is_set():
                return self._ahead.pop(0)
            self._taking = None  # too late to join

    def _joins(self, to: str, pairs: list, keep: bool) -> bool:
        """Whether the copy that runs takes these too, after its own."""
        with self._joining:
            if self._taking != (to, keep, self._config.phone_host) or self._cancel.is_set():
                return False
            # the one being copied has another turn: it may have got songs since its copy began
            new, left = [p for p in pairs if p not in self._ahead], self._unfinished["pairs"]
            self._remember(to, [*left, *(p for p in new if p not in left)], keep)
            self._ahead += new
            if "albums" in self._copy_status:
                self._copy_status["albums"] += len(new)
            return True

    def resume_copy(self) -> None:
        """Carry on with the copy that was cut short, as it was asked for."""
        to, pairs, keep = self._unfinished.values()
        self.to_phone(pairs, keep) if to == "phone" else self.to_computer(pairs)

    def forget_copy(self) -> None:
        self._done_with(self._unfinished["pairs"])

    def _phone_task(self):
        if not self._phone_busy.acquire(blocking=False):
            raise RuntimeError(self._t("the phone is busy, wait for the current copy"))
        self._cancel.clear()

    def to_phone(self, pairs: list, keep: bool | None = None) -> None:
        """Starts the copy and returns; `status` tells how it goes. Unless told, the setting
        says whether the files stay."""
        if keep is None:
            keep = self._config.remove_sent != "yes"
        if not self._joins("phone", pairs, keep):
            self._start_copy(self._upload, pairs, keep)

    def to_computer(self, pairs: list) -> None:
        """Like `to_phone`, the other way."""
        if not self._joins("computer", pairs, True):
            self._start_copy(self._download_back, pairs)

    def _start_copy(self, copy, *args) -> None:
        self._phone_task()
        self._copier = threading.Thread(target=copy, args=args, daemon=True)
        self._copier.start()

    def _upload(self, pairs: list, keep: bool) -> None:
        self._run_copy("phone", pairs, keep, lambda store, device, artist, album, progress: phone.upload(
            store, device, self._config.library_dir, artist, album,
            apply=True, keep=keep, progress=progress, cancelled=self._cancel.is_set,
        ))

    def _download_back(self, pairs: list) -> None:
        self._run_copy("computer", pairs, True, lambda store, device, artist, album, progress: phone.download(
            store, device, self._config.library_dir, artist, album,
            apply=True, progress=progress, cancelled=self._cancel.is_set,
        ))

    def _run_copy(self, to: str, pairs: list, keep: bool, one) -> None:
        """Call holding the phone; lets go of it when finished."""
        self._copy_status = {"running": True, "to": to, "text": self._t("Connecting to the phone..."),
                             "done": 0, "total": 0, "result": None}
        try:
            with self._joining:
                old = self._unfinished  # of the same kind: still to be continued after this one
                rest = [p for p in old["pairs"] if p not in pairs] if (old["to"], old["keep"]) == (to, keep) else []
                self._remember(to, [*pairs, *rest], keep)
                self._taking, self._ahead = (to, keep, self._config.phone_host), list(pairs)
            with awake():
                result = self._copy(one)
            if self._cancel.is_set():  # stopped on purpose, so nothing is to start again by itself
                self.forget_copy()
        except Exception as error:
            result = {"copied": 0, "failed": [self._why(error)]}
        with self._joining:
            self._taking = None
        if not result["copied"] and not result["failed"]:
            result = None  # there was nothing to copy, so nothing to say
        self._copy_status = {"running": False, "to": to, "text": "", "done": 0, "total": 0, "result": result}
        self._phone_busy.release()  # last: another may start at once

    @_task
    def sync(self) -> str:
        self._phone_task()
        try:
            self._report(self._t("Reading the phone..."))
            with Store(self._config.db_path) as store:
                report = phone.refresh(
                    store,
                    self._make_device(self._config),
                    progress=lambda done, total: self._report(
                        self._t("Reading the phone..."), done, total
                    ),
                )
        finally:
            self._phone_busy.release()
        self._report()
        return self._t(
            "{added} new, {gone} gone, {unreadable} unreadable",
            added=report.added,
            gone=report.gone,
            unreadable=report.unreadable,
        )

    @_task
    def suspects(self) -> list[str]:
        with Store(self._config.db_path) as store:
            found = library.suspects(store)
        return [
            f"{artist}: {', '.join(titles)}  ({self._t('{n} songs', n=songs)})"
            for artist, titles, songs in found
        ]

    @_task
    def duplicates(self) -> list[str]:
        with Store(self._config.db_path) as store:
            groups = phone.duplicates(store)
        return [
            f"{keep}  ({self._t('extra: {names}', names=', '.join(extra))})"
            for keep, *extra in groups
        ]

    def _tidy(self) -> None:
        if not self._phone_busy.acquire(blocking=False):
            return
        try:
            with self._lock:  # no download can start meanwhile
                if not self._worker:
                    with Store(self._config.db_path) as store:
                        library.tidy(store, self._config.library_dir)
        except Exception:  # only housekeeping: a real problem shows where it matters
            log.warning("cannot tidy the music folder", exc_info=True)
        finally:
            self._phone_busy.release()

    def open_folder(self) -> None:
        self._tidy()
        folder = self._config.library_dir
        folder.mkdir(parents=True, exist_ok=True)
        self._open(folder)
