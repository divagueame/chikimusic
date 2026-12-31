"""Read and write tags of m4a, mp3, opus and ogg files."""

import base64
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, PictureType
from mutagen.mp4 import MP4, MP4Cover

from megam.domain.models import Tags


class TagError(Exception):
    pass


def _open(path, easy: bool = True):
    """`path` is a path, or an open file that has a `name`."""
    try:
        audio = mutagen.File(path, easy=easy)
        name = Path(path.name).name
    except Exception as error:  # a damaged file makes mutagen stumble in ways of its own
        raise TagError(f"cannot read {Path(path.name).name}: {error}") from error
    if audio is None:
        raise TagError(f"not an audio file: {name}")
    return audio


def _number(audio, key: str) -> int | None:
    text = audio.get(key, [""])[0].split("/")[0]
    return int(text) if text.isdigit() and int(text) else None


def _tags(audio) -> Tags:
    return Tags(
        *(audio.get(key, [""])[0].strip() for key in ("artist", "album", "title")),
        _number(audio, "tracknumber"),
        _number(audio, "discnumber"),
    )


def read_tags(path: Path) -> Tags:
    return _tags(_open(path))


def read_remote(stream) -> tuple[Tags, str, int | None]:
    """Tags, codec and kbps from an open file, reading only what mutagen needs."""
    audio = _open(stream)
    rate = getattr(audio.info, "bitrate", None)
    return _tags(audio), _codec(audio), round(rate / 1000) if rate else None


def _codec(audio) -> str:
    kind = type(audio).__name__.lower().removeprefix("easy")
    names = {"mp4": "aac", "mp3": "mp3", "oggopus": "opus", "oggvorbis": "vorbis"}
    return names.get(kind, kind)


def write_tags(path: Path, tags: Tags, cover: bytes | None = None) -> None:
    """Set the non-empty values (and the cover); leave the rest as it is."""
    audio = _open(path)
    if audio.tags is None:
        audio.add_tags()
    for key, value in (
        ("artist", tags.artist),
        ("album", tags.album),
        ("title", tags.title),
        ("tracknumber", tags.number),
        ("discnumber", tags.disc),
    ):
        if value:
            audio[key] = str(value)
    try:
        audio.save()
        if cover:
            _write_cover(path, cover)
    except mutagen.MutagenError as error:
        raise TagError(f"cannot write {path.name}: {error}") from error


def _write_cover(path: Path, data: bytes) -> None:
    png = data.startswith(b"\x89PNG")
    mime = "image/png" if png else "image/jpeg"
    audio = _open(path, easy=False)
    if isinstance(audio, MP4):
        image = MP4Cover.FORMAT_PNG if png else MP4Cover.FORMAT_JPEG
        audio["covr"] = [MP4Cover(data, imageformat=image)]
    elif isinstance(audio.tags, ID3):
        audio.tags.setall("APIC", [APIC(mime=mime, type=PictureType.COVER_FRONT, data=data)])
    else:  # flac, opus, ogg
        picture = Picture()
        picture.data, picture.mime, picture.type = data, mime, PictureType.COVER_FRONT
        if isinstance(audio, FLAC):
            audio.clear_pictures()
            audio.add_picture(picture)
        else:
            audio["metadata_block_picture"] = [base64.b64encode(picture.write()).decode()]
    audio.save()


def has_cover(path: Path) -> bool:
    audio = _open(path, easy=False)
    if isinstance(audio.tags, ID3):
        return bool(audio.tags.getall("APIC"))
    tags = audio.tags or {}
    return bool(getattr(audio, "pictures", None)) or "covr" in tags or "metadata_block_picture" in tags


def read_cover(path: Path) -> bytes | None:
    """The picture inside the file."""
    audio = _open(path, easy=False)
    if isinstance(audio.tags, ID3):
        return next((p.data for p in audio.tags.getall("APIC")), None)
    if pictures := getattr(audio, "pictures", None):  # flac
        return pictures[0].data
    tags = audio.tags or {}
    if "covr" in tags:
        return bytes(tags["covr"][0])
    if "metadata_block_picture" in tags:
        try:
            return Picture(base64.b64decode(tags["metadata_block_picture"][0])).data
        except (ValueError, mutagen.MutagenError) as error:
            raise TagError(f"damaged cover in {path.name}: {error}") from error
    return None


def audio_length(path: Path) -> float | None:
    """Seconds, or None if the file cannot say."""
    try:
        return getattr(_open(path, easy=False).info, "length", None) or None
    except TagError:
        return None


def audio_info(path: Path) -> tuple[str, int | None]:
    """(codec, kbps). Opus does not say its bitrate, so it is worked out from the size."""
    audio = _open(path, easy=False)
    codec = _codec(audio)
    rate = getattr(audio.info, "bitrate", None)
    if not rate and audio.info.length:
        rate = path.stat().st_size * 8 / audio.info.length
    return codec, round(rate / 1000) if rate else None
