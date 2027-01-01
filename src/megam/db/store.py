"""The only module that talks to SQLite. Use one Store per thread."""

import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from megam.domain.match import match_key
from megam.domain.models import Album, Artist, Track

# One script per schema version; append, never edit a released one.
MIGRATIONS = [
    """
    CREATE TABLE artist (
        id INTEGER PRIMARY KEY, mbid TEXT UNIQUE, name TEXT NOT NULL,
        match_key TEXT NOT NULL, disambiguation TEXT NOT NULL DEFAULT '');
    CREATE TABLE album (
        id INTEGER PRIMARY KEY, artist_id INTEGER NOT NULL REFERENCES artist,
        mbid TEXT UNIQUE, title TEXT NOT NULL, year INTEGER, type TEXT NOT NULL,
        match_key TEXT NOT NULL);
    CREATE TABLE track (
        id INTEGER PRIMARY KEY, album_id INTEGER NOT NULL REFERENCES album,
        disc INTEGER NOT NULL, number INTEGER NOT NULL, title TEXT NOT NULL,
        duration REAL, UNIQUE (album_id, disc, number));
    CREATE TABLE file (
        id INTEGER PRIMARY KEY, track_id INTEGER REFERENCES track,
        location TEXT NOT NULL CHECK (location IN ('mac', 'phone')), path TEXT NOT NULL,
        size INTEGER, codec TEXT, bitrate INTEGER, source_url TEXT,
        downloaded_at TEXT, verified_at TEXT, deleted_at TEXT);
    CREATE UNIQUE INDEX file_live ON file (location, path) WHERE deleted_at IS NULL;
    CREATE TABLE job (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, album_id INTEGER REFERENCES album,
        state TEXT NOT NULL DEFAULT 'pending'
            CHECK (state IN ('pending', 'running', 'done', 'failed')),
        error TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    """,
    """
    ALTER TABLE job ADD COLUMN source_url TEXT;
    ALTER TABLE job ADD COLUMN pid INTEGER;
    """,
    """
    ALTER TABLE file ADD COLUMN artist TEXT;
    ALTER TABLE file ADD COLUMN album TEXT;
    """,
    """
    ALTER TABLE track ADD COLUMN unwanted INTEGER NOT NULL DEFAULT 0;
    """,
]


@dataclass(frozen=True)
class FileRecord:
    id: int
    track_id: int | None
    location: str
    path: str
    size: int | None
    codec: str | None
    bitrate: int | None
    source_url: str | None
    downloaded_at: str | None
    verified_at: str | None
    deleted_at: str | None
    artist: str | None  # as tagged; kept for files not linked to a track
    album: str | None


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    album_id: int | None
    state: str
    error: str | None
    created_at: str
    source_url: str | None
    pid: int | None


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    if sys.platform == "win32":  # there, os.kill(pid, 0) sends Ctrl+C instead of looking
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # query limited information
        if handle:
            kernel.CloseHandle(handle)
        return bool(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._migrate(path)
            self._db.execute("PRAGMA journal_mode = WAL")  # read while another process writes
            self._fail_dead_jobs()
        except BaseException:
            self._db.close()
            raise

    def _migrate(self, path: Path) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(f"{path} was written by a newer megam (schema {version})")
        if 0 < version < len(MIGRATIONS):
            backup = sqlite3.connect(path.with_name(f"{path.name}.v{version}.bak"))
            self._db.backup(backup)
            backup.close()
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            try:
                self._db.executescript(f"BEGIN;{script};PRAGMA user_version = {number};COMMIT;")
            except sqlite3.Error:
                self._db.rollback()
                raise

    def backup(self, label: str) -> Path:
        """A copy of the database beside it, to go back to."""
        target = self._path.with_name(f"{self._path.name}.{label}.bak")
        copy = sqlite3.connect(target)
        self._db.backup(copy)
        copy.close()
        return target

    def rename_track(self, track_id: int, title: str) -> None:
        self._write("UPDATE track SET title = ? WHERE id = ?", title, track_id)

    def _fail_dead_jobs(self) -> None:
        """A crash leaves a job running; one of a live process is left alone."""
        for row in self._rows("SELECT id, pid FROM job WHERE state IN ('pending', 'running')"):
            if not _alive(row["pid"]):
                self.set_job(row["id"], "failed", "interrupted")

    def close(self) -> None:
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _write(self, sql: str, *values) -> sqlite3.Cursor:
        with self._db:
            return self._db.execute(sql, values)

    def _rows(self, sql: str, *values) -> list[sqlite3.Row]:
        return self._db.execute(sql, values).fetchall()

    def _save(self, table: str, known_id: int | None, values: dict) -> int:
        """Update the row with this id or MusicBrainz id, else insert one."""
        if known_id is None and values.get("mbid"):
            found = self._rows(f"SELECT id FROM {table} WHERE mbid = ?", values["mbid"])
            known_id = found[0]["id"] if found else None
        if known_id is None:
            names, marks = ", ".join(values), ", ".join("?" * len(values))
            return self._write(
                f"INSERT INTO {table} ({names}) VALUES ({marks})", *values.values()
            ).lastrowid
        # an unknown mbid must not erase a stored one
        values = {k: v for k, v in values.items() if not (k == "mbid" and v is None)}
        assignments = ", ".join(f"{k} = ?" for k in values)
        self._write(f"UPDATE {table} SET {assignments} WHERE id = ?", *values.values(), known_id)
        return known_id

    # Without an id or mbid, save_* always inserts: equal names are only candidates,
    # so callers look with find_* and decide.

    def save_artist(self, artist: Artist) -> Artist:
        row_id = self._save(
            "artist",
            artist.id,
            {
                "mbid": artist.mbid,
                "name": artist.name,
                "match_key": match_key(artist.name),
                "disambiguation": artist.disambiguation,
            },
        )
        return self._artists("id = ?", row_id)[0]

    def save_album(self, album: Album) -> Album:
        artist = album.artist if album.artist.id else self.save_artist(album.artist)
        row_id = self._save(
            "album",
            album.id,
            {
                "artist_id": artist.id,
                "mbid": album.mbid,
                "title": album.title,
                "year": album.year,
                "type": album.type,
                "match_key": match_key(album.title),
            },
        )
        return self._albums("id = ?", row_id)[0]

    def save_track(self, album_id: int, track: Track) -> Track:
        """A track is identified by album, disc and number."""
        self._write(
            "INSERT INTO track (album_id, disc, number, title, duration) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (album_id, disc, number)"
            " DO UPDATE SET title = excluded.title, duration = excluded.duration",
            album_id,
            track.disc,
            track.number,
            track.title,
            track.duration,
        )
        return next(
            t for t in self.tracks(album_id) if (t.disc, t.number) == (track.disc, track.number)
        )

    def _artists(self, where: str, *values) -> list[Artist]:
        return [
            Artist(r["name"], r["mbid"], r["id"], r["disambiguation"])
            for r in self._rows(f"SELECT * FROM artist WHERE {where} ORDER BY id", *values)
        ]

    def _albums(self, where: str, *values) -> list[Album]:
        return [
            Album(
                self._artists("id = ?", r["artist_id"])[0],
                r["title"],
                r["year"],
                r["type"],
                r["mbid"],
                r["id"],
            )
            for r in self._rows(f"SELECT * FROM album WHERE {where} ORDER BY year, id", *values)
        ]

    def find_artists(self, name: str) -> list[Artist]:
        # not by the key in the row: an older version may have written it by other rules
        return [a for a in self._artists("1") if match_key(a.name) == match_key(name)]

    def find_albums(self, artist_id: int, title: str | None = None) -> list[Album]:
        if title is None:
            return self._albums("artist_id = ?", artist_id)
        return [a for a in self._albums("artist_id = ?", artist_id) if match_key(a.title) == match_key(title)]

    def tracks(self, album_id: int) -> list[Track]:
        rows = self._rows("SELECT * FROM track WHERE album_id = ? ORDER BY disc, number", album_id)
        return [Track(r["title"], r["number"], r["disc"], r["duration"], r["id"]) for r in rows]

    def unwanted(self) -> set[int]:
        """Tracks the user does without: not missing, and not looked for."""
        return {r["id"] for r in self._rows("SELECT id FROM track WHERE unwanted")}

    def set_unwanted(self, track_ids: list[int], unwanted: bool) -> None:
        marks = ", ".join("?" * len(track_ids))
        self._write(f"UPDATE track SET unwanted = ? WHERE id IN ({marks})", unwanted, *track_ids)

    def albums(self) -> list[Album]:
        return self._albums("1")

    def album_of(self, track_id: int) -> Album | None:
        found = self._albums("id = (SELECT album_id FROM track WHERE id = ?)", track_id)
        return found[0] if found else None

    def album_locations(self, album: Album) -> tuple[set[str], set[str]]:
        """Where the album has live files: (certain, only a name match without ids)."""
        return self.albums_locations([album])[0]

    def albums_locations(self, albums: list[Album]) -> list[tuple[set[str], set[str]]]:
        """`album_locations` of each; the files are looked through once."""
        rows = self._rows(
            "SELECT DISTINCT f.location, al.mbid, al.title AS album, ar.name AS artist"
            " FROM file f JOIN track t ON t.id = f.track_id JOIN album al ON al.id = t.album_id"
            " JOIN artist ar ON ar.id = al.artist_id WHERE f.deleted_at IS NULL"
        )
        # phone files without a track still say which album they are from
        tagged = self._rows(
            "SELECT DISTINCT artist, album FROM file WHERE location = 'phone'"
            " AND deleted_at IS NULL AND artist != '' AND album != ''"
        )
        on_phone = {(match_key(r["album"]), match_key(r["artist"])) for r in tagged}
        found = []
        for album in albums:
            keys = (match_key(album.title), match_key(album.artist.name))
            sure = {r["location"] for r in rows if album.mbid and r["mbid"] == album.mbid}
            maybe = {
                r["location"]
                for r in rows
                if (match_key(r["album"]), match_key(r["artist"])) == keys and (not r["mbid"] or not album.mbid)
            }
            if keys in on_phone:
                maybe.add("phone")
            found.append((sure, maybe - sure))
        return found

    def add_file(
        self,
        location: str,
        path: str,
        *,
        track_id: int | None = None,
        size: int | None = None,
        codec: str | None = None,
        bitrate: int | None = None,
        source_url: str | None = None,
        downloaded_at: str | None = None,
        artist: str | None = None,
        album: str | None = None,
    ) -> int:
        return self._write(
            "INSERT INTO file (location, path, track_id, size, codec, bitrate, source_url,"
            " downloaded_at, artist, album) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            location,
            path,
            track_id,
            size,
            codec,
            bitrate,
            source_url,
            downloaded_at,
            artist,
            album,
        ).lastrowid

    def files(self, location: str, include_deleted: bool = False) -> list[FileRecord]:
        live = "" if include_deleted else " AND deleted_at IS NULL"
        rows = self._rows(f"SELECT * FROM file WHERE location = ?{live} ORDER BY id", location)
        return [FileRecord(**r) for r in rows]

    def set_file_track(self, file_id: int, track_id: int | None) -> None:
        self._write("UPDATE file SET track_id = ? WHERE id = ?", track_id, file_id)

    def set_file_path(self, file_id: int, path: str) -> None:
        self._write("UPDATE file SET path = ? WHERE id = ?", path, file_id)

    def mark_verified(self, file_id: int) -> None:
        self._write("UPDATE file SET verified_at = CURRENT_TIMESTAMP WHERE id = ?", file_id)

    def restore(self, file_id: int) -> None:
        """There again, unless another record has its path by now."""
        self._write(
            "UPDATE file SET deleted_at = NULL WHERE id = ? AND NOT EXISTS (SELECT 1 FROM file other"
            " WHERE other.location = file.location AND other.path = file.path"
            " AND other.deleted_at IS NULL AND other.id != file.id)",
            file_id,
        )

    def mark_deleted(self, file_id: int) -> None:
        self._write("UPDATE file SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?", file_id)

    def add_job(
        self, kind: str, album_id: int | None = None, source_url: str | None = None
    ) -> int:
        return self._write(
            "INSERT INTO job (kind, album_id, source_url, pid) VALUES (?, ?, ?, ?)",
            kind,
            album_id,
            source_url,
            os.getpid(),
        ).lastrowid

    def set_job(self, job_id: int, state: str, error: str | None = None) -> None:
        self._write("UPDATE job SET state = ?, error = ? WHERE id = ?", state, error, job_id)

    def jobs(self, state: str | None = None) -> list[Job]:
        where, values = ("WHERE state = ?", (state,)) if state else ("", ())
        return [Job(**r) for r in self._rows(f"SELECT * FROM job {where} ORDER BY id", *values)]
