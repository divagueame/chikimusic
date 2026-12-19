"""Download the tracks of an album that are not owned yet."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from megam.adapters.tags import write_tags
from megam.db.store import Store
from megam.domain.filenames import mac_path, unique_name
from megam.domain.matching import Matching
from megam.domain.models import Album, SourceTrack, Tags, Track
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


def save(store: Store, album: Album, tracks: list[Track]) -> tuple[Album, list[Track]]:
    saved = store.save_album(album)
    return saved, [store.save_track(saved.id, t) for t in tracks]


def owned_tracks(store: Store, library: Path) -> set[int]:
    """Track ids with a live file. A Mac file that has vanished is noted as deleted."""
    owned = {f.track_id for f in store.files("phone")}
    for file in store.files("mac"):
        if (library / file.path).is_file():
            owned.add(file.track_id)
        elif library.is_dir():  # not merely an unplugged disk
            store.mark_deleted(file.id)
    return owned - {None}


def _destination(
    store: Store, library: Path, album: Album, track: Track, extension: str, multi_disc: bool
) -> PurePosixPath:
    """A path that overwrites nothing and shares no folder with another album."""
    wanted = mac_path(album, track, extension, multi_disc)
    ours = {t.id for t in store.tracks(album.id)}
    others = {PurePosixPath(f.path).parent for f in store.files("mac") if f.track_id not in ours}
    folder = wanted.parent
    if folder in others:
        names = {p.name for p in others if p.parent == folder.parent}
        folder = folder.parent / unique_name(folder.name, names, str(album.id))
    directory = library / folder
    taken = {p.name for p in directory.iterdir()} if directory.is_dir() else set()
    return folder / unique_name(wanted.stem, taken, str(track.id), wanted.suffix)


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
) -> Report:
    """`album` and `tracks` must come from `save`. A failed track does not stop the rest."""
    report = Report()
    sources: dict[tuple[int, int], SourceTrack] = {
        (p.track.disc, p.track.number): p.source for p in matching.pairs
    }
    multi_disc = any(t.disc > 1 for t in tracks)
    owned = owned_tracks(store, library)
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
                size = got.path.stat().st_size
                relative = _destination(
                    store, library, album, track, got.path.suffix[1:], multi_disc
                )
                (library / relative).parent.mkdir(parents=True, exist_ok=True)
                got.path.replace(library / relative)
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
                report.downloaded.append(track)
            except InterruptedError:
                raise
            except Exception as error:  # record it and carry on with the next track
                report.failed.append((track, str(error)))
                log.errors.append(f"{track.number:02} {track.title}: {error}")
    return report
