"""Songs a playlist did not give: look for each one on its own."""

from megam.domain.match import match_key
from megam.domain.matching import Matching, Pair, match_tracks
from megam.domain.models import Album, Candidate, Track
from megam.domain.ports import AudioSource

SURE = 0.9  # title and length both agree


def find_song(source: AudioSource, album: Album, track: Track) -> list[tuple[Candidate, float]]:
    """Videos that might be this song, the likeliest first."""
    found = []
    for video in source.search_videos(f"{album.artist.name} {track.title}"):
        pairs = match_tracks([track], list(video.tracks), album.artist.name, album.title).pairs
        found.append((video, pairs[0].score if pairs else 0.0))
    return sorted(found, key=lambda f: -f[1])


def is_sure(album: Album, track: Track, video: Candidate, score: float) -> bool:
    """Good enough to take without asking: it also has to say who is playing."""
    said = match_key(f"{video.title} {video.channel}")
    timed = track.duration and video.tracks[0].duration
    named = f" {match_key(album.artist.name)} " in f" {said} "  # whole words only
    return bool(timed) and score >= SURE and named


def one(track: Track, video: Candidate, score: float = 1.0) -> Matching:
    """What `download_album` needs to fetch just this song."""
    return Matching([Pair(track, video.tracks[0], score)], [], [])
