import pytest

from megam.adapters.deezer import DeezerCatalog, artist_photo
from megam.adapters.fallback import Fallback
from megam.adapters.musicbrainz import MetadataError
from megam.domain.models import Album, Artist, ArtistNotResolved, Track
from megam.domain.ports import MetadataProvider
from tests.fakes import FakeMetadata


def catalog(*answers, sleeps=None):
    left = list(answers)
    urls = []

    def fetch(url, headers):
        urls.append(url)
        return 200, left.pop(0)

    return DeezerCatalog(fetch, sleep=(sleeps if sleeps is not None else []).append), urls


def test_artists_albums_and_tracks():
    deezer, urls = catalog(
        {
            "data": [
                {"id": 399, "name": "Radiohead", "nb_fan": 5, "nb_album": 45},
                {"id": 8, "name": "Radiohead", "nb_fan": 1, "nb_album": 0},
            ]
        },
        {
            "data": [
                {"id": 2, "title": "Later", "release_date": "2011-02-18", "record_type": "album", "fans": 7},
                {"id": 3, "title": "A single", "release_date": "2008-01-01", "record_type": "single"},
            ],
            "next": "https://api.deezer.com/artist/399/albums?index=2",
        },
        {"data": [{"id": 1, "title": "Short", "release_date": "1992-01-01", "record_type": "ep"}]},
        {"data": [{"title": "Airbag", "track_position": 1, "disk_number": 1, "duration": 287}]},
    )
    assert isinstance(deezer, MetadataProvider)
    (artist,) = deezer.search_artists("Radiohead")
    assert (artist.ref, artist.mbid, artist.disambiguation) == ("dz:399", None, "Deezer, 5 fans")
    albums = deezer.albums(artist)
    assert [(a.title, a.year, a.type, a.ref, a.fans) for a in albums] == [
        ("Short", 1992, "EP", "dz:1", 0),
        ("Later", 2011, "Album", "dz:2", 7),
    ]
    assert albums[1].released == "2011-02-18"
    assert deezer.tracks(albums[0]) == [Track("Airbag", 1, 1, 287)]
    assert "/album/1/tracks" in urls[-1]


def test_waits_when_over_quota_and_reports_other_errors():
    sleeps = []
    deezer, _ = catalog({"error": {"code": 4}}, {"data": []}, sleeps=sleeps)
    assert deezer.search_artists("x") == [] and sleeps == [5]
    deezer, _ = catalog({"error": {"code": 800, "message": "no data"}})
    with pytest.raises(MetadataError, match="no data"):
        deezer.search_artists("x")


class Busy:
    calls = 0

    def search_artists(self, *_):
        self.calls += 1
        raise MetadataError("MusicBrainz is busy")

    albums = tracks = search_artists


MB_ARTIST = Artist("Radiohead", mbid="a-1")
DZ_ARTIST = Artist("Radiohead", ref="dz:399")


def second(*albums, artists=(DZ_ARTIST,)):
    return FakeMetadata(artists, albums, [Track("Airbag", 1)])


def test_first_catalogue_is_used_while_it_answers():
    first = FakeMetadata([MB_ARTIST])
    assert Fallback(first, second()).search_artists("radiohead") == [MB_ARTIST]


def test_falls_back_and_stops_asking_the_broken_one():
    busy = Busy()
    both = Fallback(busy, second(Album(DZ_ARTIST, "OK Computer", 1997, ref="dz:1")))
    (artist,) = both.search_artists("radiohead")
    (album,) = both.albums(artist)
    assert artist == DZ_ARTIST and both.tracks(album) and busy.calls == 1


def test_a_musicbrainz_record_is_looked_up_by_name():
    editions = (
        Album(DZ_ARTIST, "OK Computer", 1997, ref="dz:1"),
        Album(DZ_ARTIST, "OK Computer", 2009, ref="dz:2"),
    )
    both = Fallback(Busy(), second(*editions))
    assert [a.artist for a in both.albums(MB_ARTIST)] == [MB_ARTIST, MB_ARTIST]
    assert both.tracks(Album(MB_ARTIST, "OK computer", 1997, mbid="g-1"))  # year decides
    with pytest.raises(MetadataError, match="busy.*2 albums"):
        both.tracks(Album(MB_ARTIST, "OK Computer", mbid="g-1"))


def test_two_artists_of_that_name_are_not_guessed():
    other = Artist("Radiohead", ref="dz:7")
    both = Fallback(Busy(), second(artists=(DZ_ARTIST, other)))
    with pytest.raises(ArtistNotResolved) as unclear:
        both.albums(MB_ARTIST)
    assert unclear.value.candidates == [DZ_ARTIST, other]


def test_the_album_tells_same_named_artists_apart():
    other = Artist("Radiohead", ref="dz:7")

    class TwoArtists(FakeMetadata):
        def albums(self, artist):
            title = "OK Computer" if artist == other else "Else"
            return [Album(artist, title, ref=f"dz:{artist.ref}")]

    both = Fallback(Busy(), TwoArtists((DZ_ARTIST, other), [], [Track("Airbag", 1)]))
    assert both.tracks(Album(MB_ARTIST, "OK Computer", mbid="g-1"))


def test_a_deezer_id_goes_straight_to_deezer():
    from megam.usecases.search import resolve_artist

    both = Fallback(FakeMetadata([MB_ARTIST]), second())
    assert resolve_artist(both, "Radiohead", "dz:399") == DZ_ARTIST


def test_the_photo_is_the_one_of_the_artist_called_exactly_that():
    named = lambda name, picture: {"id": 1, "name": name, "nb_album": 1, "picture_medium": picture}
    silhouette = "https://img/images/artist//250.jpg"
    found = {"data": [named("Ana Maria", "https://img/other"), named("Aná", "https://img/ana")]}
    assert artist_photo("Ana", catalog(found)[0], download=str.encode) == b"https://img/ana"
    assert artist_photo("Bob", catalog(found)[0], download=str.encode) == b""
    assert artist_photo("Ana", catalog({"data": [named("Ana", silhouette)]})[0], download=str.encode) == b""


def test_artists_by_the_name_of_an_album():
    def hit(ident, artist, title):
        return {"title": title, "artist": {"id": ident, "name": artist, "picture_medium": f"p{ident}"}}

    deezer, urls = catalog({"data": [
        hit(1, "The Beatles", "Abbey Road (Remastered)"),
        hit(2, "Some Band", "A tribute to Abbey Road"),  # not what was typed
        hit(1, "The Beatles", "Abbey Road (Super Deluxe Edition)"),
        hit(5080, "Various Artists", "Beatles Abbey Road"),
    ]}, {"data": []})
    [artist] = deezer.artists_of_album("beatles abbey road")
    assert (artist.name, artist.ref, artist.picture, artist.disambiguation) == (
        "The Beatles", "dz:1", "p1", "Abbey Road (Remastered)")
    assert "search/album?q=beatles+abbey+road" in urls[0]


def listed(ident, title, day, kind="album", fans=0):
    return {"id": ident, "title": title, "release_date": day, "record_type": kind, "fans": fans}


def test_an_album_listed_twice_is_shown_once_as_the_better_known():
    deezer, _ = catalog({"data": [
        listed(1, "Viva", "2008-05-01", fans=3), listed(2, "VIVA!", "2008-11-01", fans=9),
        listed(3, "Viva", "2018-01-01"), listed(4, "Viva", "2008-01-01", "ep"),
    ]})
    assert sorted(a.ref for a in deezer.albums(Artist("A", ref="dz:1"))) == ["dz:2", "dz:3", "dz:4"]


def test_an_artist_with_only_singles_has_those():
    deezer, _ = catalog({"data": [listed(1, "Song", "2024-01-01", "single"), listed(2, "Hits", "2024-01-01", "compile")]})
    assert [a.title for a in deezer.albums(Artist("A", ref="dz:1"))] == ["Song"]


def test_a_lost_connection_is_tried_once_more():
    left = [MetadataError("unreachable"), {"data": [{"id": 1, "name": "A"}]}, MetadataError("one"), MetadataError("two")]

    def fetch(url, headers):
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return 200, answer

    deezer = DeezerCatalog(fetch, sleep=lambda seconds: None)
    assert [a.name for a in deezer.search_artists("A")] == ["A"]
    with pytest.raises(MetadataError, match="two"):
        deezer.search_artists("A")


def test_what_deezer_leaves_out_does_not_empty_the_list():
    odd = {"id": 1, "title": "Odd", "record_type": "album", "release_date": "0000-00-00", "fans": None, "cover_medium": None}
    deezer, _ = catalog({"data": [odd, listed(2, "Fine", "2001-01-01"), {"id": 3, "record_type": "album", "title": ""}]},
                        {"data": [{"title": "T", "track_position": None, "duration": 0}, {"title": "U"}]},
                        {"data": [{"id": 1, "name": "A", "nb_fan": None, "picture_medium": None}, {"id": 2, "name": ""}]})
    albums = deezer.albums(Artist("A", ref="dz:1"))
    assert [(a.title, a.year, a.fans, a.picture) for a in albums] == [("Fine", 2001, 0, ""), ("Odd", None, 0, "")]
    assert [(t.title, t.number, t.disc, t.duration) for t in deezer.tracks(albums[0])] == [("T", 1, 1, None), ("U", 2, 1, None)]
    assert [(a.name, a.fans, a.picture) for a in deezer.search_artists("A")] == [("A", 0, "")]


def test_a_song_listed_twice_is_one_and_two_songs_never_share_a_number():
    def song(title, number, disc=1):
        return {"title": title, "track_position": number, "disk_number": disc, "duration": 100}

    deezer, _ = catalog({"data": [
        song("One", 1), song("One", 1), song("Two", 2), song("two", 2), song("Other", 2), song("Other", 2), song("One", 1, 2), song("Three", 3),
    ]})
    found = [(t.title, t.disc, t.number) for t in deezer.tracks(Album(Artist("A"), "B", ref="dz:1"))]
    assert found == [("One", 1, 1), ("Two", 1, 2), ("Other", 1, 4), ("One", 2, 1), ("Three", 1, 3)]


def test_albums_the_artists_list_leaves_out_are_found_by_searching():
    nina, asked = Artist("Nina Simone", ref="dz:744"), []
    row = lambda id, title, artist=744, kind="album": {"id": id, "title": title, "record_type": kind, "artist": {"id": artist}}
    details = {3: 3648, 4: 39, 8: 5000}

    def fetch(url, headers):
        asked.append(url)
        if "artist/744/albums" in url:
            return 200, {"data": [row(1, "Gold") | {"release_date": "2003-01-01", "fans": 9}]}
        if "search/album" in url:
            return 200, {"data": [
                row(1, "Gold"), row(2, "Gold (Deluxe)"), row(3, "Pastel Blues"), row(4, "Hardly Known"), row(5, "Pastel Blues"),
                row(6, "By Another", artist=9), row(7, "A Song", kind="single"), row(8, "Silent"), {"id": 9, "title": None}]}
        ident = int(url.rsplit("/", 1)[1])
        if ident == 8:
            return 200, {"error": {"code": 800, "message": "no data"}}
        return 200, row(ident, "Pastel Blues" if ident == 3 else "x") | {"release_date": "1965-10-01", "fans": details[ident]}

    deezer = DeezerCatalog(fetch, sleep=lambda seconds: None)
    listed = deezer.albums(nina)
    assert [a.title for a in listed] == ["Gold"] and len(asked) == 1  # the daily look for news asks no more
    both = deezer.with_unlisted(nina, listed)
    assert [(a.title, a.year, a.ref) for a in both] == [("Pastel Blues", 1965, "dz:3"), ("Gold", 2003, "dz:1")]
    assert sorted(u.rsplit("/", 1)[1] for u in asked[2:]) == ["3", "4", "8"]  # only what is missing


def test_the_list_is_enough_when_the_search_fails():
    deezer = DeezerCatalog(lambda url, headers: (500, {}), sleep=lambda seconds: None)
    listed = [Album(Artist("A", ref="dz:1"), "One")]
    assert deezer.with_unlisted(listed[0].artist, listed) == listed


def _leaving_out(rows, answer, waits=None):
    """A catalogue whose list is empty and whose search gives `rows`: (id, title)."""
    asked, waits = [], [] if waits is None else waits

    def fetch(url, headers):
        asked.append(url)
        if "search/album" in url:
            return 200, {"data": [{"id": i, "title": t, "record_type": "album", "artist": {"id": 1}} for i, t in rows]}
        return answer(int(url.rsplit("/", 1)[1]))

    shown = DeezerCatalog(fetch, sleep=waits.append).with_unlisted(Artist("A", ref="dz:1"), [])
    return sorted(a.title for a in shown), len(asked), waits


def test_a_hardly_known_edition_does_not_hide_the_album_left_out():
    fans = {1: 5, 2: 50_000}
    album = lambda i: (200, {"id": i, "title": "X", "record_type": "album", "fans": fans[i]})
    assert _leaving_out([(1, "X (Karaoke)"), (2, "X")], album)[0] == ["X"]


def test_collections_are_not_what_was_left_out():
    album = lambda i: (200, {"id": i, "title": f"Album {i}", "record_type": "album", "fans": 9000})
    rows = [(1, "The Very Best of A"), (2, "30 Greatest Hits"), (3, "The Essential A"), (4, "The Atlantic Albums Collection"), (5, "Soul '69")]
    assert _leaving_out(rows, album)[0] == ["Album 5"]


def test_the_window_waits_once_for_a_catalogue_over_its_limit():
    busy = (200, {"error": {"code": 4, "message": "Quota limit exceeded"}})
    rows = [(i, f"Album {i}") for i in range(1, 41)]
    for refusal, pauses in ((busy, [5]), ((500, {}), []), ((429, {}), [5])):
        shown, asked, waits = _leaving_out(rows, lambda i: refusal)
        assert shown == [] and asked <= 16 and waits == pauses
    seen, waits = [], []

    def after_ten(i):  # then it is over its limit, until some time has passed
        seen.append(i)
        return busy if len(seen) > 10 and not waits else (200, {"id": i, "title": f"Album {i}", "record_type": "album", "fans": 9000})

    shown, *_ = _leaving_out(rows, after_ten, waits)
    assert len(shown) == 40 and waits == [5]


def test_a_famous_song_finds_its_artist_and_the_album_it_is_on():
    def found(albums, songs, text="Nevermind"):
        deezer = DeezerCatalog(lambda url, headers: (200, {"data": songs if "search/track" in url else albums}))
        return [(a.name, a.disambiguation) for a in deezer.artists_of_album(text)]

    album = lambda name, kind, title="Nevermind": {"title": title, "record_type": kind, "artist": {"id": name, "name": name}}
    song = lambda name, title, on, rank: {"title": title, "rank": rank, "album": {"title": on}, "artist": {"id": name, "name": name}}
    lloyd = song("Dennis Lloyd", "Nevermind", "A Single", 897_000)
    assert found([album("Nirvana", "album")], [lloyd]) == [("Nirvana", "Nevermind"), ("Dennis Lloyd", "A Single")]
    teen = "Smells Like Teen Spirit"
    covers = [album("Malia J", "single", teen)]
    nirvana = song("Nirvana", teen, "Nevermind", 985_000)
    assert found(covers, [nirvana], teen) == [("Nirvana", "Nevermind"), ("Malia J", teen)]
    assert found([], [nirvana], "teen spirit nirvana") == [("Nirvana", "Nevermind")]
    assert found(covers, [song("Somebody", teen, "x", 100_000)], teen) == [("Malia J", teen)]  # hardly known
    assert found(covers, [song("Somebody", "Another Song", "x", 999_000)], teen) == [("Malia J", teen)]
    assert found([album("Nirvana", "album")], [song("Nirvana", "Nevermind", "Live", 800_000)]) == [("Nirvana", "Nevermind")]


def test_albums_called_so_are_found_although_the_song_search_fails():
    albums = {"data": [{"title": "Nevermind", "record_type": "album", "artist": {"id": 1, "name": "Nirvana"}}]}
    for refusal in ((500, {}), (200, {"error": {"code": 4}})):
        waits = []
        deezer = DeezerCatalog(lambda url, headers: refusal if "search/track" in url else (200, albums), sleep=waits.append)
        assert [a.name for a in deezer.artists_of_album("Nevermind")] == ["Nirvana"] and waits == []


def test_an_odd_song_does_not_spoil_the_search():
    albums = [{"title": "T", "record_type": "album", "artist": {"id": 1, "name": "One"}}]
    whole = {"title": "T", "rank": 900_000, "album": {"title": "On"}, "artist": {"id": 2, "name": "Two"}}
    for odd in ({"album": None}, {"artist": None}, {"artist": {"id": 2, "name": None}}, {"title": None}):
        deezer = DeezerCatalog(lambda url, headers: (200, {"data": [whole | odd] if "search/track" in url else albums}))
        assert [a.name for a in deezer.artists_of_album("T")] == ["One"]


def test_the_album_typed_is_the_note_although_its_song_is_famous():
    rows = lambda *kinds: [{"title": "T", "record_type": kind, "artist": {"id": i, "name": f"A{i}"}} for i, kind in enumerate(kinds)]
    song = {"title": "T", "rank": 900_000, "album": {"title": "Another"}, "artist": {"id": 2, "name": "A2"}}
    for kinds, note in ((("album", "album", "album"), "T"), (("album", "album", "ep"), "Another")):
        deezer = DeezerCatalog(lambda url, headers: (200, {"data": [song] if "search/track" in url else rows(*kinds)}))
        assert [(a.name, a.disambiguation) for a in deezer.artists_of_album("T")] == [("A0", "T"), ("A2", note), ("A1", "T")]


def test_a_song_typed_with_its_artist_needs_no_fame():
    row = lambda name, title, rank: {"title": title, "rank": rank, "album": {"title": "On"}, "artist": {"id": name, "name": name}}
    songs = [row("Extremoduro", "So payaso", 388_056), row("Payaso", "Payaso", 380_000), row("Fan", "So payaso (Extremoduro cover)", 90)]
    found = lambda text: [a.name for a in DeezerCatalog(
        lambda url, headers: (200, {"data": songs if "search/track" in url else []})).artists_of_album(text)]
    assert found("extremoduro so payaso") == found("So payaso by Extremoduro") == ["Extremoduro"]
    songs.append(row("Death by Stereo", "Wasted Words", 400_000))
    assert found("death by stereo wasted words") == ["Death by Stereo"]
    assert found("so payaso") == found("payaso") == found("by") == []  # a song nobody named the artist of
