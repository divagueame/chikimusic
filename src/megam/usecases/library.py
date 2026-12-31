"""What is on the Mac: scan it, import old folders into it, report on it."""

import os
import re
import unicodedata
import shutil
import time
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from megam.adapters.tags import TagError, audio_info, has_cover, read_tags, write_tags
from megam.db.store import FileRecord, Store
from megam.domain.filenames import mac_path, unique_name
from megam.domain.match import match_key
from megam.domain.models import Album, Artist, Tags, Track
from megam.domain.parsing import parse_filename, strip_copy_suffix
from megam.domain.ports import CoverProvider

ASIDE = ".removed"  # in the library: what was removed last, until the next start
AUDIO = {".m4a", ".mp3", ".opus", ".ogg", ".flac"}
_NUMBERED = re.compile(r"(?:(\d)-)?(\d{1,3})\s*-\s*(.+)")  # as the old program named them


def audio_files(root: Path) -> list[Path]:
    return sorted(
        p
        for p in root.rglob("*")
        if p.suffix.lower() in AUDIO
        and p.is_file()
        and not any(part.startswith(".") for part in p.relative_to(root).parts)
    )


def fill_from_name(tags: Tags, filename: str) -> Tags:
    """`tags`, with whatever they lack taken from the file name."""
    named = parse_filename(filename).tags or Tags()
    disc, number, title = None, None, ""
    if numbered := _NUMBERED.fullmatch(PurePosixPath(filename).stem):
        disc, number, title = int(numbered[1] or 0), int(numbered[2]), numbered[3]
    return Tags(
        tags.artist or named.artist,
        tags.album or named.album,
        tags.title or strip_copy_suffix(named.title or title),
        tags.number or named.number or number or None,
        tags.disc or named.disc or disc or 1,
    )


def identify(path: Path) -> Tags | None:
    """Artist, album, title and number from the tags, with the file name filling gaps."""
    try:
        tags = read_tags(path)
    except TagError:
        return None
    found = fill_from_name(tags, path.name)
    unknown = "unknown" in (found.artist.casefold(), found.album.casefold())
    complete = found.artist and found.album and found.title and found.number
    return found if complete and not unknown else None


def _existing(store: Store, tags: Tags) -> tuple[Artist | None, Album | None, str | None]:
    """The records these tags belong to, or why that cannot be told."""
    artists = store.find_artists(tags.artist)
    if len(artists) > 1:
        return None, None, f"several artists called {tags.artist}"
    if not artists:
        return None, None, None
    albums = store.find_albums(artists[0].id, tags.album)
    if len(albums) > 1:
        return None, None, f"several albums called {tags.album}"
    return artists[0], albums[0] if albums else None, None


def problem(store: Store, tags: Tags, accept: bool) -> str | None:
    """Why a file with these tags cannot be linked to a track, if it cannot."""
    artist, album, reason = _existing(store, tags)
    if reason:
        return reason
    # equal names are only a candidate when the record came from the catalogue
    if not accept and ((artist and artist.mbid) or (album and album.mbid)):
        return "name matches a catalogued record; use --accept-matches"
    for track in store.tracks(album.id) if album else []:
        if (track.disc, track.number) == (tags.disc, tags.number):
            if match_key(track.title) != match_key(tags.title):
                return f"track {tags.number} is already {track.title!r}"
    return None


def link(store: Store, tags: Tags) -> int:
    """The track id for tags that have no `problem`, creating records as needed."""
    artist, album, _ = _existing(store, tags)
    if not album:
        album = store.save_album(Album(artist or Artist(tags.artist), tags.album))
    for track in store.tracks(album.id):
        if (track.disc, track.number) == (tags.disc, tags.number):
            return track.id
    return store.save_track(album.id, Track(tags.title, tags.number, tags.disc)).id


@dataclass
class ScanReport:
    added: list[str] = field(default_factory=list)
    unidentified: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def scan(store: Store, library: Path, accept: bool = False) -> ScanReport:
    report = ScanReport()
    if not library.is_dir():  # an unplugged disk says nothing about the files
        return report
    known = {f.path: f for f in store.files("mac")}
    for path, record in known.items():
        if not (library / path).is_file():
            store.mark_deleted(record.id)
            report.removed.append(path)
    for file in audio_files(library):
        relative = file.relative_to(library).as_posix()
        record = known.get(relative)
        if record and record.track_id:
            continue
        tags = identify(file)
        track_id = link(store, tags) if tags and not problem(store, tags, accept) else None
        if not track_id:
            report.unidentified.append(relative)
        if record:
            if track_id:
                store.set_file_track(record.id, track_id)
                report.added.append(relative)
            continue
        try:
            codec, bitrate = audio_info(file)
        except TagError:
            codec, bitrate = None, None
        store.add_file(
            "mac",
            relative,
            track_id=track_id,
            size=file.stat().st_size,
            codec=codec,
            bitrate=bitrate,
        )
        if track_id:
            report.added.append(relative)
    return report


@dataclass
class ImportReport:
    copies: list[tuple[Path, PurePosixPath]] = field(default_factory=list)
    owned: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)


def import_folder(
    store: Store,
    library: Path,
    folder: Path,
    apply: bool = False,
    accept: bool = False,
    cover: CoverProvider | None = None,
) -> ImportReport:
    """Copy identifiable files into the library. Without `apply`, only say what would happen.

    Originals are never moved or deleted.
    """
    if folder.resolve().is_relative_to(library.resolve()):
        raise ValueError("that folder is inside the library; use scan")
    report = ImportReport()
    found = [(file, identify(file)) for file in audio_files(folder)]
    multi_disc = {
        (match_key(t.artist), match_key(t.album)) for _, t in found if t and t.disc > 1
    }
    planned: dict[tuple, str] = {}
    taken: set[str] = set()
    for file, tags in found:
        if not tags:
            report.skipped.append((file, "cannot identify"))
            continue
        if reason := problem(store, tags, accept):
            report.skipped.append((file, reason))
            continue
        _, album, _ = _existing(store, tags)
        album_key = (match_key(tags.artist), match_key(tags.album))
        slot = (*album_key, tags.disc, tags.number)
        if slot in planned:
            if planned[slot] == match_key(tags.title):
                report.owned.append(file)
            else:
                report.skipped.append((file, f"track {tags.number} has two titles here"))
            continue
        owned = {f.track_id for f in store.files("mac") if (library / f.path).is_file()}
        if album and any(
            t.id in owned and (t.disc, t.number) == (tags.disc, tags.number)
            for t in store.tracks(album.id)
        ):
            report.owned.append(file)
            continue
        planned[slot] = match_key(tags.title)
        if album:
            tags = _as_recorded(store, album, tags)
        wanted = mac_path(
            album or Album(Artist(tags.artist), tags.album),
            Track(tags.title, tags.number, tags.disc),
            file.suffix[1:].lower(),
            album_key in multi_disc,
        )
        directory = library / wanted.parent
        names = {p.name for p in directory.iterdir()} if directory.is_dir() else set()
        names |= {PurePosixPath(p).name for p in taken if PurePosixPath(p).parent == wanted.parent}
        relative = wanted.parent / unique_name(wanted.stem, names, str(file), wanted.suffix)
        if apply:
            try:
                _copy(store, library, file, relative, tags, cover)
            except (OSError, TagError) as error:  # one damaged file must not stop the rest
                report.skipped.append((file, str(error)))
                del planned[slot]  # another file may have this song whole
                continue
        taken.add(str(relative))
        report.copies.append((file, relative))
    return report


def _as_recorded(store: Store, album: Album, tags: Tags) -> Tags:
    """Spell names the way the database already does, not the way this file does."""
    title = next(
        (t.title for t in store.tracks(album.id) if (t.disc, t.number) == (tags.disc, tags.number)),
        tags.title,
    )
    return replace(tags, artist=album.artist.name, album=album.title, title=title)


def _copy(
    store: Store,
    library: Path,
    file: Path,
    relative: PurePosixPath,
    tags: Tags,
    cover: CoverProvider | None,
) -> None:
    temp = library / ".tmp" / f"{os.getpid()}-{relative.name}"  # one per process
    temp.parent.mkdir(parents=True, exist_ok=True)
    art = None
    try:
        shutil.copy2(file, temp)
        temp.chmod(0o644)  # one from a CD comes read-only
        if cover and not has_cover(temp):
            art = cover.cover(Album(Artist(tags.artist), tags.album))
        write_tags(temp, tags, art)
        codec, bitrate = audio_info(temp)
        (library / relative).parent.mkdir(parents=True, exist_ok=True)
        temp.replace(library / relative)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    store.add_file(
        "mac",
        str(relative),
        track_id=link(store, tags),
        size=(library / relative).stat().st_size,
        codec=codec,
        bitrate=bitrate,
    )


@dataclass(frozen=True)
class AlbumStatus:
    artist: str
    title: str
    year: int | None
    tracks: int
    mac: int
    phone: int
    missing: list[str]
    quality: list[str]
    error: str | None  # why the last download of this album failed
    playlist: str | None  # what it used, to run again with --url


@dataclass
class Holding:
    artist: str  # empty when the file could not be identified
    album: str
    mac: int = 0  # files
    phone: int = 0
    both: int = 0  # songs on the Mac that are on the phone too
    to_copy_size: int = 0  # bytes on the Mac that are not on the phone
    phone_size: int = 0
    files: list[FileRecord] = field(default_factory=list)  # those on the Mac
    missing: int = 0  # songs of the album that are in neither place
    songs: int = 0  # that the album has; 0 when not known


def holdings(store: Store) -> list[Holding]:
    """Every album with a file on the Mac or the phone."""
    tracks = {a.id: (a, [t.id for t in store.tracks(a.id)]) for a in store.albums()}
    of_track = {t: a for a, ids in tracks.values() for t in ids}
    found: dict[tuple[str, str], Holding] = {}
    on_phone = {f.track_id for f in store.files("phone") if f.track_id}
    have = on_phone | {f.track_id for f in store.files("mac")}
    unwanted = store.unwanted()
    for location in ("mac", "phone"):
        for record in store.files(location):
            album = of_track.get(record.track_id)
            artist = album.artist.name if album else record.artist or ""
            title = album.title if album else record.album or ""
            key = match_key(artist), match_key(title)
            holding = found.setdefault(key, Holding(artist, title))
            setattr(holding, location, getattr(holding, location) + 1)
            if location == "mac":
                holding.files.append(record)
            holding.both += location == "mac" and record.track_id in on_phone
            if location == "phone":
                holding.phone_size += record.size or 0
            elif record.track_id not in on_phone:
                holding.to_copy_size += record.size or 0
    lacking: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for album, ids in tracks.values():
        if have.intersection(ids):  # several records of one album: the fullest one counts
            key = match_key(album.artist.name), match_key(album.title)
            lacking.setdefault(key, []).append((len(set(ids) - have - unwanted), len(ids)))
    for key, counts in lacking.items():
        if key in found:
            found[key].missing, found[key].songs = min(counts)
    return sorted(found.values(), key=lambda h: (h.artist.casefold(), h.album.casefold()))


def forget_removed(library: Path) -> None:
    shutil.rmtree(library / ASIDE, ignore_errors=True)


def tidy(store: Store, library: Path) -> None:
    """Remove the folders our files have left, only those, and old half downloads. Never call it while files arrive:
    a folder is empty just before its first song."""
    for folder in {(library / f.path).parent for f in store.files("mac", include_deleted=True)}:
        while folder != library and library in folder.parents:
            try:
                if [p.name for p in folder.iterdir()] == [".DS_Store"]:  # Finder's, not music
                    (folder / ".DS_Store").unlink()
                folder.rmdir()  # refuses if anything is left
            except FileNotFoundError:
                pass  # gone already; the artist's may not be
            except OSError:
                break
            folder = folder.parent
    before = time.time() - 7 * 86400  # half downloads nobody went on with
    for path in sorted((library / ".tmp" / ".part").rglob("*"), reverse=True):  # what a folder has, before it
        try:
            if path.stat().st_mtime < before:
                path.rmdir() if path.is_dir() else path.unlink()
        except OSError:
            pass  # not empty, or in use


def remove(
    store: Store, library: Path, albums: list[tuple[str, str]]
) -> tuple[Path, list[FileRecord]]:
    """Move these albums' files to a folder of their own, for `bring_back`: (folder, those moved).

    A file that cannot be moved stays."""
    if not library.is_dir() or not any(library.iterdir()):
        raise FileNotFoundError(f"{library} is not there")  # an unplugged disk
    wanted = {(match_key(artist), match_key(title)) for artist, title in albums}
    aside, gone = library / ASIDE / str(time.time_ns()), []
    for holding in holdings(store):
        if (match_key(holding.artist), match_key(holding.album)) not in wanted:
            continue
        for record in holding.files:
            here, there = library / record.path, aside / record.path
            try:
                # noted first: cut short here, the file is still in its place for a scan to find
                store.mark_deleted(record.id)
                if not here.is_file():
                    continue  # deleted by hand: only the record was left
                try:
                    there.parent.mkdir(parents=True, exist_ok=True)
                    here.replace(there)
                except OSError:
                    store.restore(record.id)
                    continue
            except Exception:
                if not gone:
                    raise
                return aside, gone  # so that these can come back
            gone.append(record)
    return aside, gone


def bring_back(store: Store, library: Path, aside: Path, records: list[FileRecord]) -> None:
    """Undo `remove`, except for songs downloaded again since. After an error it can be repeated."""
    if not aside.is_dir():
        raise FileNotFoundError(f"{aside} is not there")
    have = set()
    for file in store.files("mac"):
        if (library / file.path).is_file():
            have.add(file.track_id)
        else:  # downloaded again and deleted by hand: it would be in the way
            store.mark_deleted(file.id)
    have.discard(None)
    for record in records:
        there, home = aside / record.path, library / record.path
        if record.track_id in have or home.exists() or not there.is_file():
            continue
        home.parent.mkdir(parents=True, exist_ok=True)
        there.replace(home)
        store.restore(record.id)
    shutil.rmtree(aside, ignore_errors=True)


def still_missing(
    store: Store, entries: list[tuple[str, str]]
) -> list[tuple[str, str, list[str] | None]]:
    """What of an album list has no new copy yet: (artist, album, songs; None = not started).

    A new copy is one we downloaded, on the Mac or already moved to the phone.
    The files the phone had before do not count.
    """
    new = {f.track_id for f in store.files("mac")}
    new |= {f.track_id for f in store.files("phone") if f.downloaded_at}
    old = {f.track_id for f in store.files("phone") if not f.downloaded_at}
    albums: dict[tuple[str, str], list[list[Track]]] = {}
    for album in store.albums():
        key = match_key(album.artist.name), match_key(album.title)
        albums.setdefault(key, []).append(store.tracks(album.id))
    result = []
    for artist, title in entries:
        found = albums.get((match_key(artist), match_key(title)), [])
        # several records of one album: the one we downloaded into is the one to check
        best = max(found, key=lambda tracks: sum(t.id in new for t in tracks), default=[])
        if not any(t.id in new for t in best):
            result.append((artist, title, None))
        elif songs := [
            # no length: no catalogue lists it, an old file's name made the entry
            f"{t.number:02} {t.title}"
            + (" [only an old phone file]" if t.duration is None and t.id in old else "")
            for t in best
            if t.id not in new
        ]:
            result.append((artist, title, songs))
    return result


def unnamed_on_phone(store: Store) -> int:
    """Phone files that say no artist or album, so no album list can hold them."""
    return sum(not f.track_id and not (f.artist and f.album) for f in store.files("phone"))


def status(store: Store, artist: str | None = None) -> list[AlbumStatus]:
    files = store.files("mac") + store.files("phone")
    last_job = {j.album_id: j for j in store.jobs()}
    result = []
    for album in store.albums():
        if artist and match_key(album.artist.name) != match_key(artist):
            continue
        tracks = store.tracks(album.id)
        ids = {t.id for t in tracks}
        mine = [f for f in files if f.track_id in ids]
        have = {f.track_id for f in mine}
        job = last_job.get(album.id)
        result.append(
            AlbumStatus(
                album.artist.name,
                album.title,
                album.year,
                len(tracks),
                len({f.track_id for f in mine if f.location == "mac"}),
                len({f.track_id for f in mine if f.location == "phone"}),
                [f"{t.number:02} {t.title}" for t in tracks if t.id not in have],
                sorted({f"{f.codec} {f.bitrate}k" for f in mine if f.codec and f.bitrate}),
                job.error if job and job.state == "failed" else None,
                job.source_url if job else None,
            )
        )
    return sorted(result, key=lambda a: (match_key(a.artist), a.year or 9999, a.title))


def title_fixes(store: Store) -> list[tuple[Album, Track, str]]:
    """Titles carrying a "-1" that a phone file name gave them, and what they should be."""
    names: dict[int, list[str]] = {}
    for f in store.files("phone", include_deleted=True):
        if f.track_id:
            stem = PurePosixPath(f.path).stem  # the phone writes accents decomposed
            names.setdefault(f.track_id, []).append(unicodedata.normalize("NFC", stem))
    return [
        (album, track, clean)
        for album in store.albums()
        for track in store.tracks(album.id)
        if (clean := strip_copy_suffix(track.title)) != track.title
        and any(
            name.endswith(unicodedata.normalize("NFC", track.title))
            for name in names.get(track.id, [])
        )
    ]


def suspects(store: Store, at_least: int = 4) -> list[tuple[str, list[str], int]]:
    """Albums of one artist that hold the same songs: (artist, titles, songs).

    Most likely the wrong playlist was downloaded for all but one of them.
    """
    groups: dict[tuple, list[Album]] = {}
    here = {f.track_id for place in ("mac", "phone") for f in store.files(place)}
    for album in store.albums():
        tracks = store.tracks(album.id)
        songs = frozenset(match_key(strip_copy_suffix(t.title)) for t in tracks)
        if any(t.id in here for t in tracks) and len(songs) >= at_least:  # short singles often share their songs rightly
            groups.setdefault((album.artist.id, songs), []).append(album)
    return sorted(
        (albums[0].artist.name, sorted(a.title for a in albums), len(songs))
        for (_, songs), albums in groups.items()
        if len(albums) > 1
    )
