import json
import sys
from pathlib import Path

import pytest

from megam.adapters.musicbrainz import MetadataError, MusicBrainz
from megam.domain.models import Album, Artist
from megam.domain.ports import MetadataProvider

FIXTURES = Path(__file__).parent / "fixtures"
BUSY = {"error": "The MusicBrainz web server is currently busy. Please try again later."}


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class Server:
    """Answers requests in order and records the URLs."""

    def __init__(self, *answers):
        self.answers, self.urls, self.waits = list(answers), [], []

    def client(self):
        def fetch(url, headers):
            self.urls.append(url)
            self.headers = headers
            answer = self.answers.pop(0)
            return (503, BUSY) if answer is BUSY else (200, answer)

        return MusicBrainz("me@example.org", fetch=fetch, sleep=self.waits.append, clock=lambda: 0)


RADIOHEAD = Artist("Radiohead", mbid="a74b")


def test_search_artists():
    server = Server({"artists": [{"id": "a74b", "name": "Radiohead", "disambiguation": "UK"}]})
    client = server.client()
    assert isinstance(client, MetadataProvider)
    assert client.search_artists('AC/DC "x"') == [Artist("Radiohead", "a74b", disambiguation="UK")]
    assert "AC%5C%2FDC" in server.urls[0]  # search syntax is escaped
    assert "me@example.org" in server.headers["User-Agent"]


def test_albums_are_sorted_by_year_with_secondary_type():
    server = Server(fixture("mb_release_groups.json"))
    albums = server.client().albums(RADIOHEAD)
    assert [a.year for a in albums] == sorted(a.year for a in albums)
    assert "Live" in {a.type for a in albums}
    assert {"In Rainbows", "OK Computer"} <= {a.title for a in albums}


def test_tracks_come_from_the_most_common_edition():
    server = Server(fixture("mb_releases.json"))
    tracks = server.client().tracks(Album(RADIOHEAD, "In Rainbows", mbid="r"))
    assert len(tracks) == 10
    assert (tracks[0].title, tracks[0].number, tracks[0].disc, tracks[0].duration) == (
        "15 Step", 1, 1, 238.12,
    )


def test_video_discs_are_ignored():
    release = {
        "date": "2000",
        "media": [
            {"position": 1, "format": "DVD-Video", "tracks": [{"position": 1, "title": "v"}]},
            {"position": 2, "format": "CD", "tracks": [{"position": 1, "title": "a", "length": None}]},
        ],
    }
    tracks = Server({"release-count": 1, "releases": [release]}).client().tracks(
        Album(RADIOHEAD, "x", mbid="r")
    )
    assert [(t.title, t.disc, t.duration) for t in tracks] == [("a", 1, None)]


def test_busy_server_is_retried_and_answers_are_cached():
    server = Server(BUSY, {"artists": []})
    client = server.client()
    assert client.search_artists("x") == [] == client.search_artists("x")
    assert len(server.urls) == 2 and server.waits


def test_gives_up_with_a_clear_error():
    with pytest.raises(MetadataError, match="busy"):
        Server(*[BUSY] * 5).client().search_artists("x")


@pytest.mark.skipif(sys.platform == "win32", reason="no shared lock on Windows")
def test_two_processes_share_the_rate_limit(tmp_path):
    waits = []

    def client():
        return MusicBrainz(
            "c",
            fetch=lambda url, headers: (200, {}),
            sleep=waits.append,
            clock=lambda: 50.0,
            throttle_file=tmp_path / "mb.lock",
        )

    client().search_artists("a")
    assert waits == []
    client().search_artists("b")
    assert waits == [pytest.approx(1.1)]


def test_answers_are_kept_between_runs(tmp_path):
    calls = []

    def fetch(url, headers):
        calls.append(url)
        return 200, {"artists": [{"name": "A", "id": "1"}]}

    for _ in range(2):
        found = MusicBrainz("me", fetch, cache_dir=tmp_path / "catalogue").search_artists("a")
    assert [a.name for a in found] == ["A"] and len(calls) == 1


def test_genres_and_country_of_several_artists_in_one_request():
    server = Server({"artists": [
        {"name": "Muse", "area": {"name": "England", "type": "Subdivision"},
         "tags": [{"name": "rock", "count": 9}, {"name": "british", "count": 9}, {"name": "wrong", "count": 0}]},
        {"name": "Muse", "country": "FR", "tags": [{"name": "jazz", "count": 1}]},  # a namesake
        {"name": "Blur", "country": "GB", "tags": [{"name": "rock", "count": 1}, {"name": "pop", "count": 1}]},
        {"name": "Not asked for", "country": "US", "tags": [{"name": "folk", "count": 1}]},
    ]})
    assert server.client().about(["Muse", 'Bl"ur', "Blur"]) == ("GB", {"rock": 2})
    assert server.client().about([]) == ("", {}) and len(server.urls) == 1


def _asked_about(names):
    server = Server({"artists": []})
    server.client().about(names)
    return server.urls[0]


def test_the_british_are_found_by_their_nation_too():
    server = Server({"artists": []})
    server.client().from_country("GB", {})
    assert "area%3A%22Scotland%22" in server.urls[0]


def test_artists_of_some_genres_from_a_country():
    server = Server({"artists": [{"name": "Phoenix"}, {"name": "Air"}]}, {"artists": []})
    client = server.client()
    assert client.from_country("FR", {"indie rock": 3}) == ["Phoenix", "Air"]
    assert "country%3AFR+AND+tag%3A%28%22indie+rock%22%5E3%29" in server.urls[0]
    assert "%22Bl%5C%22ur%22%5E5+OR+%22Muse%22" in _asked_about(['Bl"ur', "Muse"])  # the first matters most
    client.from_country("FR", {})  # nothing known of the kind: anyone from there
    assert "country%3AFR&" in server.urls[1]


def test_a_server_that_timed_out_is_asked_again():
    answers = [(504, {}), (200, {"artists": []})]
    client = MusicBrainz("me", fetch=lambda url, headers: answers.pop(0), sleep=lambda s: None, clock=lambda: 0)
    assert client.search_artists("x") == [] and not answers
