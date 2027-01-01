"""Download the tracks of an album that are not owned yet."""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from megam.adapters.tags import write_tags
from megam.db.store import Store
from megam.domain.filenames import mac_path, unique_name
from megam.domain.match import match_key
from megam.domain.matching import Matching
from megam.domain.models import Album, SourceBlocked, SourceTrack, Tags, Track
from megam.domain.ports import AudioSource, CoverProvider

from .jobs import job


@dataclass
class Report:
    downloaded: list[Track] = field(default_factory=list)
    owned: list[Track] = field(default_factory=list)
    missing: list[Track] = field(default_factory=list)  # no match in the playlist
    failed: list[tuple[Track, str]] = field(default_factory=list)
    stand_in_cover: str | None = None  # set when the album's own cover was not found

    @property
    def complete(self) -> bool:
        return not self.missing and not self.failed


_NOISE = re.compile(
    r"[\(\[][^\)\]]*(official|video|audio|lyric|remaster)[^\)\]]*[\)\]]"
    r"|\s-\s(\d{4}\s)?remaster(ed)?(\s\d{4})?$",
    re.I,
)


def _plain(title: str) -> str:
    """A title without what video names add to it, for comparing."""
    return match_key(_NOISE.sub("", title))


def _stored(store: Store, album: Album, tracks: list[Track]) -> Album | None:
    """The record of this album as another catalogue gave it, if the tracklists agree."""
    if album.mbid and (same := [a for a in store.albums() if a.mbid == album.mbid]):
        return same[0]
    wanted = {(t.disc, t.number): _plain(t.title) for t in tracks}
    found = []
    for artist in store.find_artists(album.artist.name):
        if artist.mbid and album.artist.mbid and artist.mbid != album.artist.mbid:
            continue
        for old in store.find_albums(artist.id, album.title):
            if old.mbid and album.mbid:
                continue
            shared = [t for t in store.tracks(old.id) if (t.disc, t.number) in wanted]
            agreeing = sum(_plain(t.title) == wanted[t.disc, t.number] for t in shared)
            if shared and agreeing >= 0.8 * len(shared):  # old downloads are not exact
                found.append(old)
    return found[0] if len(found) == 1 else None


def _release_disagreeing(store: Store, old: Album, tracks: list[Track]) -> None:
    """A slot about to be retitled no longer describes the files that are on it."""
    wanted = {(t.disc, t.number): _plain(t.title) for t in tracks}
    changed = {
        t.id
        for t in store.tracks(old.id)
        if wanted.get((t.disc, t.number), _plain(t.title)) != _plain(t.title)
    }
    for location in ("mac", "phone"):
        for record in store.files(location):
            if record.track_id in changed:
                store.set_file_track(record.id, None)
    store.set_unwanted(list(changed), False)  # that was about another song


def save(store: Store, album: Album, tracks: list[Track]) -> tuple[Album, list[Track]]:
    if old := _stored(store, album, tracks):
        _release_disagreeing(store, old, tracks)
        artist, mbid = old.artist, album.artist.mbid
        if mbid and not artist.mbid:
            if not any(a.mbid == mbid for a in store.find_artists(artist.name)):
                artist = store.save_artist(replace(artist, mbid=mbid))
        album = replace(
            album, id=old.id, artist=artist, mbid=album.mbid or old.mbid,
            year=album.year or old.year,
        )
    elif not album.artist.mbid:
        known = [a for a in store.find_artists(album.artist.name) if not a.mbid]
        if known:
            album = replace(album, artist=known[0])
    saved = replace(store.save_album(album), picture=album.picture)  # not stored
    return saved, [store.save_track(saved.id, t) for t in tracks]


def owned_tracks(store: Store, library: Path) -> set[int]:
    """Track ids with a live file. A Mac file that has vanished is noted as deleted, and one
    that is back, with its folder or from the Trash, as there again."""
    here, paths = set(), set()
    for file in store.files("mac"):
        if (library / file.path).is_file():
            here.add(file.track_id)
            paths.add(file.path)
        elif library.is_dir():  # not merely an unplugged disk
            store.mark_deleted(file.id)
    for file in reversed(store.files("mac", include_deleted=True)):  # the last record of a path is the right one
        if file.path not in paths and (not file.track_id or file.track_id not in here):
            if (library / file.path).is_file():  # of another size when its tags were edited
                store.restore(file.id)
                here.add(file.track_id)
                paths.add(file.path)
    return (here | {f.track_id for f in store.files("phone")}) - {None}


def had_before(store: Store, library: Path, album: Album) -> str | None:
    """What is known of earlier copies of this album's tracks that are gone now."""
    owned = owned_tracks(store, library)  # also notes files removed by hand
    keys = (match_key(album.artist.name), match_key(album.title))
    ours = {
        t.id
        for a in store.albums()
        if (match_key(a.artist.name), match_key(a.title)) == keys
        for t in store.tracks(a.id)
    }
    gone = [
        f
        for location in ("mac", "phone")
        for f in store.files(location, include_deleted=True)
        if f.deleted_at
        and f.track_id not in owned
        and (
            f.track_id in ours
            or (match_key(f.artist or ""), match_key(f.album or "")) == keys
        )
    ]
    if not gone:
        return None
    count = len({f.track_id or f.path for f in gone})
    note = f"you had this before: {count} track{'s' if count > 1 else ''}"
    if dates := [f.downloaded_at for f in gone if f.downloaded_at]:
        note += f", downloaded {min(dates)[:10]}"
    return f"{note}, gone by {max(f.deleted_at for f in gone)[:10]}"


def _folded(path) -> str:
    return unicodedata.normalize("NFC", str(path)).casefold()


def _destination(
    store: Store, library: Path, album: Album, track: Track, extension: str, multi_disc: bool
) -> PurePosixPath:
    """A path that overwrites nothing and shares no folder with another album."""
    wanted = mac_path(album, track, extension, multi_disc)
    ours = {t.id for t in store.tracks(album.id)}
    others = {PurePosixPath(f.path).parent for f in store.files("mac") if f.track_id not in ours}
    folder = wanted.parent
    # the Mac's disk ignores case and how accents are composed
    if _folded(folder) in {_folded(p) for p in others}:
        names = {p.name for p in others if _folded(p.parent) == _folded(folder.parent)}
        folder = folder.parent / unique_name(folder.name, names, str(album.id))
    directory = library / folder
    taken = {p.name for p in directory.iterdir()} if directory.is_dir() else set()
    return folder / unique_name(wanted.stem, taken, str(track.id), wanted.suffix)


def _discard_others(store: Store, library: Path, track_id: int, keep: str) -> None:
    for record in store.files("mac"):
        if record.track_id == track_id and record.path != keep:
            try:
                (library / record.path).unlink(missing_ok=True)
                store.mark_deleted(record.id)
            except OSError:  # open in another program, on Windows: it stays, but as no song of ours
                store.set_file_track(record.id, None)


def download_album(
    source: AudioSource,
    cover: CoverProvider,
    store: Store,
    library: Path,
    album: Album,
    tracks: list[Track],
    matching: Matching,
    progress: Callable[[str], None] = lambda _: None,
    cancelled: Callable[[], bool] = lambda: False,
    playlist_url: str | None = None,
    again: bool = False,  # also what is only on the phone
    replace: frozenset[int] = frozenset(),  # track ids whose Mac file is the wrong song
) -> Report:
    """`album` and `tracks` must come from `save`. A failed track does not stop the rest."""
    report = Report()
    sources: dict[tuple[int, int], SourceTrack] = {
        (p.track.disc, p.track.number): p.source for p in matching.pairs
    }
    multi_disc = any(t.disc > 1 for t in tracks)
    owned = owned_tracks(store, library)
    if again:
        owned = {f.track_id for f in store.files("mac")}  # vanished ones were just dropped
    owned = owned - replace
    temp = library / ".tmp"
    art, art_asked = None, False
    with job(store, "get", album.id, playlist_url) as log:
        for track in tracks:
            found = sources.get((track.disc, track.number))
            if track.id in owned:
                report.owned.append(track)
                continue
            if not found:
                report.missing.append(track)
                log.errors.append(f"{track.number:02} {track.title}: not in the playlist")
                continue
            progress(f"downloading {track.number:02} {track.title}")
            try:
                temp.mkdir(parents=True, exist_ok=True)
                got = source.download(found, temp, cancelled)
                if not art_asked:
                    art, art_asked = cover.cover(album, found.url), True
                    kind = getattr(cover, "used", None)
                    report.stand_in_cover = kind if kind != "album" else None
                tags = Tags(album.artist.name, album.title, track.title, track.number, track.disc)
                write_tags(got.path, tags, art)
                if track.id not in replace and any(
                    f.track_id == track.id and (library / f.path).is_file() for f in store.files("mac")
                ):  # it came from the phone meanwhile, say
                    got.path.unlink()
                    report.owned.append(track)
                    continue
                size = got.path.stat().st_size
                relative = _destination(
                    store, library, album, track, got.path.suffix[1:], multi_disc
                )
                (library / relative).parent.mkdir(parents=True, exist_ok=True)
                got.path.replace(library / relative)
                try:
                    store.add_file(
                        "mac",
                        str(relative),
                        track_id=track.id,
                        size=size,
                        codec=got.codec,
                        bitrate=got.bitrate,
                        source_url=got.source_url,
                        downloaded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    )
                except Exception:  # full disk, say: unknown to us, it would be downloaded again beside this one
                    (library / relative).unlink()
                    raise
                report.downloaded.append(track)
                if track.id in replace:  # only now that the new one is in place
                    _discard_others(store, library, track.id, str(relative))
            except (InterruptedError, SourceBlocked):
                raise
            except Exception as error:  # record it and carry on with the next track
                report.failed.append((track, str(error)))
                log.errors.append(f"{track.number:02} {track.title}: {error}")
    return report
