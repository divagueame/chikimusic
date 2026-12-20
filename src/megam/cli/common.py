"""Building the real modules, and printing shared by the commands."""

from megam.adapters.cover import chain
from megam.adapters.deezer import DeezerCatalog
from megam.adapters.fallback import Fallback
from megam.adapters.musicbrainz import MusicBrainz
from megam.adapters.vlc import Vlc
from megam.adapters.youtube import YouTube
from megam.config import Config


def make_metadata(config: Config, attempts: int = 5):
    brainz = MusicBrainz(
        config.require("contact"),
        throttle_file=config.db_path.with_name("musicbrainz.lock"),
        attempts=attempts,
        cache_dir=config.db_path.with_name("catalogue"),
    )
    return Fallback(brainz, DeezerCatalog())


def make_source(config: Config):
    return YouTube(quality=config.quality)


def make_cover(config: Config):
    return chain()


def make_device(config: Config):
    return Vlc(config.require("phone_host"))


def artist_line(artist) -> str:
    note = f" ({artist.disambiguation})" if artist.disambiguation else ""
    return f"{artist.mbid or artist.ref}  {artist.name}{note}"


def length_text(seconds: float | None) -> str:
    if not seconds:
        return ""
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}:{rest:02}"
