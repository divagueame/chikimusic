"""The phone: index what is on it, copy to and from it. Nothing there can be deleted."""

import logging
import os
import re
import shutil
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from megam.adapters.tags import read_remote
from megam.db.store import FileRecord, Store
from megam.domain.filenames import mac_path, phone_name, sanitize, unique_name
from megam.domain.match import match_key
from megam.domain.models import RemoteFile, Tags
from megam.domain.ports import Device

from .library import AUDIO, fill_from_name, link, problem

log = logging.getLogger(__name__)
# VLC lists an upload only once its library has taken it in: seconds, not at once
LISTING_TRIES, LISTING_PAUSE = 15, 2
_COPY_SUFFIX = re.compile(r"-\d+(?=\.[^.]+$)")  # what VLC adds instead of overwriting


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _name(path: str) -> str:
    return unicodedata.normalize("NFC", path.rsplit("/", 1)[-1])


@dataclass
class IndexReport:
    added: int = 0
    unidentified: int = 0  # not linked to a track
    unreadable: int = 0  # tried again next time
    gone: int = 0
    linked: int = 0  # indexed earlier, linked now


def _read(device: Device, file: RemoteFile):
    try:
        with device.open(file) as stream:
            tags, codec, bitrate = read_remote(stream)
            size = stream.seek(0, 2)  # the exact size, without asking again
        return file, tags, codec, bitrate, size
    except Exception as error:  # one bad file must not stop the index
        log.warning("cannot read %s: %s", file.name, error)
        return file, None, None, None, None


def _track(store: Store, tags: Tags, filename: str, accept: bool) -> int | None:
    full = fill_from_name(tags, filename)
    complete = full.artist and full.album and full.title and full.number
    return link(store, full) if complete and not problem(store, full, accept) else None


_APP_FOLDER = re.compile(r"(?<=/Application/)[0-9A-Fa-f-]{36}(?=/)")


def _list(store: Store, device: Device) -> list[RemoteFile]:
    """The phone's files. iOS can move an updated VLC to a folder with another id: the records follow.

    The sizes are compared, as it can also be another phone."""
    listed = device.list_files()
    paths, known = {f.path for f in listed}, {f.path: f for f in store.files("phone")}
    new = {_APP_FOLDER.sub("", f.path): f for f in listed if f.path not in known}
    pairs = [(known[path], new[place]) for path in known.keys() - paths if (place := _APP_FOLDER.sub("", path)) in new]

    def same(pair) -> bool:
        try:
            return device.size(pair[1]) == pair[0].size
        except Exception:  # it does not answer: `refresh` reads it again, or says so
            return False

    with ThreadPoolExecutor(max_workers=6) as pool:
        for (record, file), is_same in zip(pairs, pool.map(same, pairs), strict=True):
            if is_same:
                store.set_file_path(record.id, file.path)
    return listed


def refresh(
    store: Store,
    device: Device,
    accept: bool = False,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> IndexReport:
    """Read the tags of files not seen before. Each is saved at once, so it can resume."""
    report = IndexReport()
    listed = [f for f in _list(store, device) if PurePosixPath(f.name).suffix.lower() in AUDIO]
    known = {f.path: f for f in store.files("phone")}
    if listed:  # an empty answer is more likely VLC still loading than an empty phone
        paths = {f.path for f in listed}
        for path, record in known.items():
            if path not in paths:
                store.mark_deleted(record.id)
                report.gone += 1
    for record in store.files("phone"):  # known files: no need to read them again
        if record.track_id or not (record.artist and record.album):
            continue
        track_id = _track(store, Tags(record.artist, record.album), _name(record.path), accept)
        if track_id:
            store.set_file_track(record.id, track_id)
            report.linked += 1
    new = [f for f in listed if f.path not in known]
    # a listing can be incomplete: a file that comes back gets its old record again
    dropped = {f.path: f for f in store.files("phone", include_deleted=True) if f.deleted_at}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for done, (file, tags, codec, bitrate, size) in enumerate(
            pool.map(lambda f: _read(device, f), new), 1
        ):
            progress(done, len(new))
            if tags is None:
                report.unreadable += 1
                continue
            if (old := dropped.get(file.path)) and old.size == size:
                store.restore(old.id)
                report.added += 1
                continue
            full = fill_from_name(tags, file.name)
            track_id = _track(store, tags, file.name, accept)
            store.add_file(
                "phone",
                file.path,
                track_id=track_id,
                size=size,
                codec=codec,
                bitrate=bitrate,
                artist=full.artist,
                album=full.album,
            )
            report.added += 1
            report.unidentified += track_id is None
    return report


def album_list(store: Store) -> list[str]:
    albums = {}
    for f in store.files("phone"):
        if f.artist and f.album:
            albums.setdefault((match_key(f.artist), match_key(f.album)), f"{f.artist} - {f.album}")
    return sorted(albums.values(), key=str.casefold)


def duplicates(store: Store) -> list[list[str]]:
    """Groups of phone files that look like copies: same size, names differing only by -N."""
    groups: dict[tuple, list[str]] = {}
    for f in store.files("phone"):
        name = _name(f.path)
        groups.setdefault((_key(_COPY_SUFFIX.sub("", name)), f.size), []).append(name)
    return [sorted(g, key=lambda n: (len(n), n)) for g in groups.values() if len(g) > 1]


@dataclass
class CopyReport:
    matched: int = 0  # files by that artist and album where the copy starts from
    planned: list = field(default_factory=list)  # names (upload) or paths (download)
    present: list = field(default_factory=list)  # upload: already on the phone
    verified: list = field(default_factory=list)
    kept: list[tuple[str, str]] = field(default_factory=list)  # (name, what went wrong)


def _wanted(store: Store, location: str, artist: str, album: str | None) -> list[tuple]:
    """(record, album, track) of the files at `location` belonging to what was named."""
    by_track = {}
    for found in store.albums():
        if match_key(found.artist.name) != match_key(artist):
            continue
        if album and match_key(found.title) != match_key(album):
            continue
        tracks = store.tracks(found.id)
        by_track |= {t.id: (found, t, any(x.disc > 1 for x in tracks)) for t in tracks}
    wanted = []
    for record in store.files(location):
        if record.track_id in by_track:
            wanted.append((record, *by_track[record.track_id]))
        elif (
            not record.track_id
            and record.artist
            and match_key(record.artist) == match_key(artist)
            and (not album or match_key(record.album or "") == match_key(album))
        ):
            wanted.append((record, None, None, False))
    return wanted


def upload(
    store: Store,
    device: Device,
    library: Path,
    artist: str,
    album: str | None = None,
    apply: bool = False,
    keep: bool = False,
    progress: Callable[[int, int], None] = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> CopyReport:
    """Copy tracks to the phone. A local file goes only once its copy has the exact size."""
    report = CopyReport()
    listed = _list(store, device)
    on_phone = {_key(f.name): f for f in listed}
    paths = {f.path: f for f in listed}
    indexed = {f.track_id: paths[f.path] for f in store.files("phone") if f.path in paths}
    taken = {f.name for f in listed}
    to_send: list[tuple] = []
    handled: set[int] = set()  # tracks: one copy each goes to the phone
    wanted = _wanted(store, "mac", artist, album)
    report.matched = len(wanted)
    for record, found, track, multi_disc in wanted:
        local = library / record.path
        if not local.is_file() or not found:
            continue
        size = local.stat().st_size
        name = phone_name(found, track, local.suffix[1:], multi_disc)
        if track.id in handled:
            report.kept.append((record.path, "another copy of this track; only one is sent"))
            continue
        handled.add(track.id)
        # the phone has this track, perhaps under another name: never send it twice
        there = indexed.get(track.id) or on_phone.get(_key(name))
        if there and device.size(there) == size:
            report.present.append(there.name)
            if apply:
                _confirm(store, record, found, there, size, local, keep, report)
        elif track.id in indexed:
            report.kept.append((name, f"the phone has a different file for this: {there.name}"))
        else:
            stem = PurePosixPath(name)
            name = unique_name(stem.stem, taken, str(track.id), stem.suffix)
            taken.add(name)
            report.planned.append(name)
            to_send.append((record, found, name, local, size))
    if not apply:
        return report

    before = set(paths)  # one listing less per file than asking again each time
    for done, (record, found, name, local, size) in enumerate(to_send):
        if cancelled():
            break
        progress(done, len(to_send))
        try:
            device.upload(local, name)
            arrived = _arrival(device, name, before)
            if arrived:
                before.add(arrived.path)
            got = device.size(arrived) if arrived else None
        except Exception as error:
            report.kept.append((name, str(error)))
            continue
        if not arrived:
            report.kept.append((name, "did not appear on the phone"))
        elif got != size:
            report.kept.append((name, f"size on the phone is {got}, here {size}"))
        else:
            _confirm(store, record, found, arrived, size, local, keep, report)
    return report


def _arrival(device: Device, name: str, before: set[str]) -> RemoteFile | None:
    """The new file on the phone, under the name sent or that name with -N."""
    stem = PurePosixPath(name)
    renamed = re.compile(
        re.escape(_key(stem.stem)) + r"(-\d+)?" + re.escape(stem.suffix.casefold())
    )
    for attempt in range(LISTING_TRIES):
        if attempt:
            time.sleep(LISTING_PAUSE)
        for file in device.list_files():
            if file.path not in before and renamed.fullmatch(_key(file.name)):
                return file
    return None


def _confirm(store, record: FileRecord, album, remote: RemoteFile, size, local, keep, report):
    """Record a verified copy; then, unless asked to keep it, remove the local one."""
    saved = next((f for f in store.files("phone") if f.path == remote.path), None)
    if saved and saved.track_id not in (None, record.track_id):
        report.kept.append((remote.name, "the phone file of that name is another track"))
        return
    if saved and not saved.track_id:
        store.set_file_track(saved.id, record.track_id)
    file_id = saved.id if saved else store.add_file(
        "phone",
        remote.path,
        track_id=record.track_id,
        size=size,
        codec=record.codec,
        bitrate=record.bitrate,
        source_url=record.source_url,
        artist=album.artist.name,
        album=album.title,
    )
    store.mark_verified(file_id)
    report.verified.append(remote.name)
    if not keep:
        try:
            local.unlink(missing_ok=True)
        except OSError as error:  # open in another program, on Windows: it goes the next time
            log.warning("%s is on the phone, but stays here: %s", record.path, error)
            return
        store.mark_deleted(record.id)


def _take_note(store: Store, record: FileRecord, path: str) -> bool:
    """The file of `record`, a phone one, is at `path` on this computer, unknown or not linked.
    False when what is there is another track."""
    if known := next((f for f in store.files("mac") if f.path == path), None):
        if not known.track_id and record.track_id:
            store.set_file_track(known.id, record.track_id)
        return known.track_id in (None, record.track_id)
    store.add_file(
        "mac", path, track_id=record.track_id, size=record.size, codec=record.codec,
        bitrate=record.bitrate, source_url=record.source_url, artist=record.artist, album=record.album,
    )
    return True


def download(
    store: Store,
    device: Device,
    library: Path,
    artist: str,
    album: str | None = None,
    apply: bool = False,
    progress: Callable[[int, int], None] = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> CopyReport:
    """Copy the named albums from the phone. Run `refresh` first."""
    report = CopyReport()
    listed = {f.path: f for f in _list(store, device)}
    have = {f.track_id for f in store.files("mac") if (library / f.path).is_file()} - {None}
    wanted = _wanted(store, "phone", artist, album)
    report.matched = len(wanted)
    for done, (record, found, track, multi_disc) in enumerate(wanted):
        if cancelled():
            break
        remote = listed.get(record.path)
        if not remote or record.track_id in have:
            continue
        extension = PurePosixPath(remote.name).suffix[1:].lower()
        if found:
            relative = mac_path(found, track, extension, multi_disc)
        else:
            relative = PurePosixPath(
                sanitize(record.artist), sanitize(record.album), sanitize(remote.name)
            )
        target = library / relative
        if target.is_file() and target.stat().st_size == record.size:
            if apply:  # put back by hand, say
                if not _take_note(store, record, str(relative)):
                    report.kept.append((remote.name, "the file of that name here is another track"))
                    continue
                report.verified.append(remote.name)
                if record.track_id:
                    have.add(record.track_id)
            continue
        if target.exists():
            taken = {p.name for p in target.parent.iterdir()}
            relative = relative.parent / unique_name(
                relative.stem, taken, record.path, relative.suffix
            )
        report.planned.append(relative)
        if record.track_id:
            have.add(record.track_id)
        if not apply:
            continue
        progress(done, len(wanted))
        temp = library / ".tmp" / f"{os.getpid()}-{relative.name}"  # one per process
        temp.parent.mkdir(parents=True, exist_ok=True)
        try:
            with device.open(remote) as source, temp.open("wb") as copy:
                shutil.copyfileobj(source, copy, 8 * 1024 * 1024)  # few, big requests
            expected = device.size(remote)
            if temp.stat().st_size != expected:
                raise OSError(f"got {temp.stat().st_size} of {expected} bytes")
        except Exception as error:
            temp.unlink(missing_ok=True)
            report.kept.append((remote.name, str(error)))
            continue
        if record.track_id and any(
            f.track_id == record.track_id and (library / f.path).is_file() for f in store.files("mac")
        ):  # downloaded meanwhile
            temp.unlink()
            report.verified.append(remote.name)
            continue
        (library / relative).parent.mkdir(parents=True, exist_ok=True)
        temp.replace(library / relative)
        store.add_file(
            "mac",
            str(relative),
            track_id=record.track_id,
            size=expected,
            codec=record.codec,
            bitrate=record.bitrate,
            artist=record.artist,
            album=record.album,
        )
        report.verified.append(remote.name)
    return report
