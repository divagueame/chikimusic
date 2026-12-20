"""Find playlists for an album and rank them against its tracklist."""

import logging
from dataclasses import dataclass

from megam.domain.match import match_key
from megam.domain.matching import CLOSE, Matching, match_tracks
from megam.domain.models import Album, Candidate, SourceBlocked, Track
from megam.domain.ports import AudioSource

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Ranked:
    candidate: Candidate
    matching: Matching
    score: float

    @property
    def exact(self) -> bool:
        """Every track found and nothing else in the playlist."""
        return bool(self.matching.pairs) and not self.matching.missing and not self.matching.extra


def rank(candidate: Candidate, album: Album, tracks: list[Track]) -> Ranked:
    matching = match_tracks(tracks, list(candidate.tracks), album.artist.name, album.title)
    found = sum(p.score for p in matching.pairs) / max(len(tracks), 1)
    return Ranked(candidate, matching, max(0.0, found - 0.02 * len(matching.extra)))


def _promise(candidate: Candidate, album: Album) -> int:
    """How likely the title alone makes it that this is the album."""
    title = f" {match_key(candidate.title)} "
    wanted = match_key(album.title)
    other_part = {"disk", "disc", "sides"} & set(title.split()) - set(wanted.split())
    return 2 * (f" {wanted} " in title) + (f" {match_key(album.artist.name)} " in title) - bool(other_part)


def rank_candidates(
    source: AudioSource, album: Album, tracks: list[Track], search: int = 20, fetch: int = 5
) -> list[Ranked]:
    """Listing a playlist takes about a second, so only the `fetch` likeliest are listed."""
    found_all = source.search_playlists(f"{album.artist.name} {album.title}", search)
    ranked = []
    for found in sorted(found_all, key=lambda c: -_promise(c, album))[:fetch]:
        try:
            ranked.append(rank(source.with_tracks(found), album, tracks))
        except SourceBlocked:
            raise
        except Exception as error:  # one broken playlist must not lose the others
            log.warning("skipped playlist %s: %s", found.url, error)
    return sorted(ranked, key=lambda r: -r.score)


def usable(ranked: list[Ranked], tracks: list[Track]) -> tuple[Matching, str | None]:
    """What to take from the best playlist, and its address; the rest go song by song.

    Only close songs, and only if there are enough to show it is this album.
    """
    pairs = [p for p in ranked[0].matching.pairs if p.score >= CLOSE] if ranked else []
    if not pairs or 2 * len(pairs) < len(tracks):
        return Matching([], list(tracks), []), None
    return Matching(pairs, [], []), ranked[0].candidate.url
