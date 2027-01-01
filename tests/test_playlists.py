import json
from pathlib import Path

from megam.domain.models import Album, Artist, Candidate, SourceTrack, Track
from megam.usecases import playlists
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


def test_recorded_search_needs_only_the_promising_playlists():
    """20 real results for an album; tracklist as MusicBrainz has it."""
    recorded = json.loads((Path(__file__).parent / "fixtures/yt_playlists.json").read_text(encoding="utf-8"))
    candidates = [
        Candidate(c["url"], c["title"], tracks=tuple(SourceTrack(*t) for t in c["tracks"]))
        for c in recorded
    ]
    titles = [
        "15 Step", "Bodysnatchers", "Nude", "Weird Fishes/Arpeggi", "All I Need",
        "Faust Arp", "Reckoner", "House of Cards", "Jigsaw Falling Into Place", "Videotape",
    ]
    fetched = []

    class Counting(FakeSource):
        def with_tracks(self, candidate):
            fetched.append(candidate.title)
            return candidate

    ranked = rank_candidates(
        Counting(candidates),
        Album(Artist("Radiohead"), "In Rainbows"),
        [Track(t, n) for n, t in enumerate(titles, 1)],
    )
    assert ranked[0].exact and len(fetched) == 5


def _of(title, off, album):
    """What is taken for an album from a playlist called `title`, whose songs are `off` seconds longer."""
    tracks = [Track(name, n, duration=200) for n, name in enumerate(("One", "Two", "Three"), 1)]
    songs = tuple(SourceTrack(f"u{t.number}", t.title, 200 + off) for t in tracks)
    album = Album(Artist("A"), album)
    ranked = playlists.rank(Candidate("p", title, "", songs), album, tracks)
    return len(playlists.usable([ranked], album, tracks)[0].pairs)


def test_an_album_of_other_recordings_is_not_taken_from_the_usual_ones():
    assert _of("A - Hits", 6, "Hits") == 3
    for album in ("Hits (Live)", "Hits (Acoustic)", "Hits Remixes"):
        assert _of("A - Hits", 6, album) == 0
        assert _of("A - Hits", 1, album) == _of(f"A - {album}", 6, album) == 3
    # sung or not, a song is as long
    assert _of("A - Hits", 0, "Hits (Instrumentals)") == 0
    assert _of("A - Hits Instrumentals", 0, "Hits (Instrumentals)") == 3
    assert _of("A - Hits (Karaoke)", 0, "Hits") == 0  # said once, for all its songs
    # a live album that does not say so in its title, and the usual one
    assert _of("A - At the Prison (Live)", 1, "At the Prison") == 3 and _of("A - Hits (Live)", 6, "Hits") == 0


def test_a_remastered_album_is_searched_by_its_usual_title():
    asked, listed = [], []
    album = Album(Artist("Kraftwerk"), "Autobahn (2009 Remaster)")
    mixes = [Candidate(f"m{n}", '"Autobahn (2009 Remaster)" and others', "x") for n in range(6)]

    class Source:
        def search_playlists(self, query, limit):
            asked.append(query)
            return [*mixes, Candidate("whole", "Kraftwerk - Autobahn", "y")]

        def with_tracks(self, candidate):
            listed.append(candidate.url)
            return candidate

    rank_candidates(Source(), album, [Track("Autobahn", 1)])
    assert asked == ["Kraftwerk Autobahn"] and listed[0] == "whole"
