"""Building the real modules, and printing shared by the commands."""

from megam.adapters.cover import CoverArtArchive, CoverChain, Thumbnail
from megam.adapters.musicbrainz import MusicBrainz
from megam.adapters.youtube import YouTube
from megam.config import Config


def make_metadata(config: Config):
    return MusicBrainz(config.require("contact"))


def make_source(config: Config):
    return YouTube()


def make_cover(config: Config):
    return CoverChain([CoverArtArchive(), Thumbnail()])


def artist_line(artist) -> str:
    note = f" ({artist.disambiguation})" if artist.disambiguation else ""
    return f"{artist.mbid}  {artist.name}{note}"
