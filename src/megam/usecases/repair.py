"""Songs a playlist did not give: look for each one on its own."""

from megam.domain.match import match_key
from megam.domain.matching import CLOSE, Matching, Pair, match_tracks
from megam.domain.models import Album, Candidate, SourceBlocked, Track
from megam.domain.ports import AudioSource

SURE = 0.95  # so close that it need not say who is playing


def find_song(source: AudioSource, album: Album, track: Track) -> list[tuple[Candidate, float]]:
    """Videos that might be this song, the likeliest first."""
    found = []
    for video in source.search_videos(f"{album.artist.name} {track.title}"):
        pairs = match_tracks([track], list(video.tracks), album.artist.name, album.title).pairs
        found.append((video, pairs[0].score if pairs else 0.0))
    return sorted(found, key=lambda f: -f[1])


def closest(album: Album, track: Track, found: list) -> list[tuple[Candidate, float]]:
    """The videos to take without asking: those naming the artist first."""
    artist = f" {match_key(album.artist.name)} "  # whole words only
    ranked = []
    for video, score in found:
        named = artist in f" {match_key(f'{video.title} {video.channel}')} "
        timed = track.duration and video.tracks[0].duration
        # without a length to compare, an exact title scores 0.75
        if (named and score >= (CLOSE if timed else 0.75)) or (timed and score >= SURE):
            ranked.append((not named, -score, len(ranked), video, score))
    return [(video, score) for *_, video, score in sorted(ranked)]


def fetch_alone(source: AudioSource, album: Album, track: Track, fetch) -> tuple[list, bool]:
    """Get one song from a video of its own. `fetch(matching, url)` returns a Report.

    Returns what was found, to choose from by hand, and whether the song was got.
    """
    try:
        found = find_song(source, album, track)
    except SourceBlocked:
        raise
    except Exception:  # the search failing leaves it for the user
        return [], False
    for video, score in closest(album, track, found)[:3]:
        report = fetch(one(track, video, score), video.url)
        if track.id in {t.id for t in report.downloaded}:
            return found, True
    return found, False


def one(track: Track, video: Candidate, score: float = 1.0) -> Matching:
    """What `download_album` needs to fetch just this song."""
    return Matching([Pair(track, video.tracks[0], score)], [], [])
