"""File and folder names. Generated from known data, safe on the Mac and the phone."""

import hashlib
import sys
import unicodedata
from pathlib import PurePosixPath

from .models import Album, Track

MAX_BYTES = 200
# Windows refuses these as names, with or without an extension
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{d}{n}" for d in ("COM", "LPT") for n in range(1, 10))}
_UNSAFE = str.maketrans({c: "-" for c in '/\\:*?"<>|'})


def _cut(text: str, max_bytes: int) -> str:
    return text.encode()[:max_bytes].decode(errors="ignore").strip(" .")


def sanitize(name: str, max_bytes: int = MAX_BYTES) -> str:
    """One safe path component."""
    name = unicodedata.normalize("NFC", name).translate(_UNSAFE)
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cs"))
    name = _cut(name.strip(" ."), max_bytes) or "_"
    return f"_{name}" if name.split(".")[0].strip().upper() in _RESERVED else name


def _with_extension(stem: str, extension: str) -> str:
    return f"{sanitize(stem, MAX_BYTES - len(extension.encode()) - 1)}.{extension}"


def _number(track: Track, multi_disc: bool) -> str:
    return f"{track.disc}-{track.number:02}" if multi_disc else f"{track.number:02}"


def mac_path(album: Album, track: Track, extension: str, multi_disc: bool = False) -> PurePosixPath:
    folder = f"{album.title} ({album.year})" if album.year else album.title
    file = _with_extension(f"{_number(track, multi_disc)} - {track.title}", extension)
    path = PurePosixPath(sanitize(album.artist.name), sanitize(folder), file)
    if sys.platform == "win32" and len(str(path)) > 165:  # Windows takes 260, with the music folder's and `library.ASIDE`
        artist, folder, stem = (part[:50].strip(" .") for part in (*path.parts[:2], path.stem))
        path = PurePosixPath(artist, folder, f"{stem}.{extension}")
    return path


def phone_name(album: Album, track: Track, extension: str, multi_disc: bool = False) -> str:
    parts = (album.artist.name, album.title, _number(track, multi_disc), track.title)
    return _with_extension(" - ".join(parts), extension)


def _folded(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def unique_name(stem: str, taken: set[str], seed: str, extension: str = "") -> str:
    """`stem` + `extension` (with its dot), plus a short id if that name is taken.

    Case is ignored, as on the Mac. Folders pass no extension.
    """
    used = {_folded(n) for n in taken}
    name = _cut(stem, MAX_BYTES - len(extension.encode())) + extension
    attempt = 0
    while _folded(name) in used:
        tag = f" [{hashlib.sha1(f'{seed}/{attempt}'.encode()).hexdigest()[:4]}]"
        name = _cut(stem, MAX_BYTES - len((tag + extension).encode())) + tag + extension
        attempt += 1
    return name
