from megam.domain.models import Album, Artist, Candidate, SourceTrack, Track
from megam.usecases.playlists import rank_candidates

from tests.fakes import FakeSource

ALBUM = Album(Artist("A"), "B")
TRACKS = [Track("One", 1, duration=100), Track("Two", 2, duration=200)]


def playlist(name, *tracks):
    return Candidate(name, name, tracks=tuple(SourceTrack(f"{name}/{t}", t, d) for t, d in tracks))


def test_right_playlist_ranks_first():
    source = FakeSource(
        [
            playlist("full-video", ("A - B full album", 300)),
            playlist("partial", ("One", 100)),
            playlist("padded", ("One", 100), ("Two", 200), ("Interview", 900)),
            playlist("exact", ("A - One", 101), ("A - Two", 199)),
        ]
    )
    ranked = rank_candidates(source, ALBUM, TRACKS)
    assert [r.candidate.title for r in ranked] == ["exact", "padded", "partial", "full-video"]
    assert ranked[0].exact and not ranked[1].exact


def test_an_unreadable_playlist_is_skipped():
    class Broken(FakeSource):
        def with_tracks(self, candidate):
            if candidate.title == "bad":
                raise OSError("gone")
            return candidate

    source = Broken([playlist("bad"), playlist("ok", ("One", 100))])
    assert [r.candidate.title for r in rank_candidates(source, ALBUM, TRACKS)] == ["ok"]
