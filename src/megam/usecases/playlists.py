"""Find playlists for an album and rank them against its tracklist."""

import logging
from dataclasses import dataclass

from megam.domain.matching import Matching, match_tracks
from megam.domain.models import Album, Candidate, Track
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


def rank_candidates(
    source: AudioSource, album: Album, tracks: list[Track], limit: int = 8
) -> list[Ranked]:
    ranked = []
    for found in source.search_playlists(f"{album.artist.name} {album.title}", limit):
        try:
            ranked.append(rank(source.with_tracks(found), album, tracks))
        except Exception as error:  # one broken playlist must not lose the others
            log.warning("skipped playlist %s: %s", found.url, error)
    return sorted(ranked, key=lambda r: -r.score)
