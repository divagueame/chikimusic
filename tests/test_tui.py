import asyncio

from textual.widgets import Checkbox, DataTable, Input, Log

from megam.adapters.tags import write_tags
from megam.adapters.vlc import Vlc
from megam.config import Config
from megam.db.store import Store
from megam.domain.models import Album, Artist, Candidate, Downloaded, SourceTrack, Tags, Track
from megam.tui.app import MegamApp
from tests.fakes import FakeCover, FakeMetadata, FakeSource

ARTIST = Artist("A", mbid="a")
ALBUM = Album(ARTIST, "B [Deluxe]", 2000, mbid="g")


class Source(FakeSource):
    def __init__(self, audio):
        super().__init__([Candidate("p", "B [full]", tracks=(SourceTrack("u", "One", 1),))])
        self.audio = audio

    def download(self, track, folder, cancelled):
        path = folder / "x.m4a"
        path.write_bytes(self.audio.read_bytes())
        return Downloaded(path, track.url, "aac", 128)


def app(tmp_path, make_audio, vlc=None, artists=(ARTIST,)):
    config = Config(
        library_dir=tmp_path / "music",
        db_path=tmp_path / "m.db",
        phone_host=vlc.host if vlc else None,
    )
    source = Source(make_audio("a.m4a"))
    return MegamApp(
        config,
        metadata=lambda c: FakeMetadata(artists, [ALBUM], [Track("One", 1, duration=1)]),
        source=lambda c: source,
        cover=lambda c: FakeCover(),
        device=lambda c: Vlc(vlc.host),
    )


def drive(application, steps):
    async def run():
        async with application.run_test(size=(80, 24)) as pilot:

            async def settle():
                await pilot.pause()
                await application.workers.wait_for_complete()
                await pilot.pause()

            await steps(pilot, settle)

    asyncio.run(run())


def log(application):
    return "\n".join(application.query_one(Log).lines)


def rows(application, table):
    widget = application.query_one(table, DataTable)
    return [[str(c) for c in widget.get_row_at(i)] for i in range(widget.row_count)]


def test_find_an_album_and_download_the_chosen_playlist(tmp_path, make_audio):
    application = app(tmp_path, make_audio)

    async def steps(pilot, settle):
        application.query_one("#artist", Input).value = "A"
        await pilot.click("#find")
        await settle()
        assert rows(application, "#results")[0][1] == "B [Deluxe]"  # brackets kept
        assert not list((tmp_path / "music").rglob("*.m4a"))
        application.query_one("#results").focus()
        assert rows(application, "#results")[0][3:5] == ["1", "0:01"]
        await pilot.press("enter")  # the album: now its playlists
        await settle()
        assert "B [full]" in rows(application, "#results")[0]
        await pilot.press("enter")
        await settle()
        assert "downloaded 1" in log(application)
        assert [p.name for p in (tmp_path / "music").rglob("*.m4a")] == ["01 - One.m4a"]
        application.query_one("TabbedContent").active = "jobs"
        await settle()
        assert rows(application, "#job-list")[0][:3] == ["done", "get", "A - B [Deluxe]"]

    drive(application, steps)


def test_same_named_artists_are_chosen_by_the_user(tmp_path, make_audio):
    application = app(tmp_path, make_audio, artists=(ARTIST, Artist("A", mbid="z", disambiguation="other")))

    async def steps(pilot, settle):
        application.query_one("#artist", Input).value = "A"
        await pilot.click("#find")
        await settle()
        assert len(rows(application, "#results")) == 2
        application.query_one("#results").focus()
        await pilot.press("down", "enter")
        await settle()
        assert rows(application, "#results")[0][1] == "B [Deluxe]"

    drive(application, steps)


def test_upload_asks_before_copying(tmp_path, make_audio, vlc):
    application = app(tmp_path, make_audio, vlc)
    path = make_audio("music/A/B/01 - One.m4a")
    write_tags(path, Tags("A", "B", "One", 1, 1))
    with Store(tmp_path / "m.db") as store:
        from megam.usecases.library import scan

        scan(store, tmp_path / "music")

    async def steps(pilot, settle):
        application.query_one("TabbedContent").active = "library"
        await pilot.pause()
        assert rows(application, "#holdings") == [["1", "", "A", "B"]]
        for answer in ("#no", "#yes"):
            assert vlc.files == {}
            await pilot.click("#upload")
            await settle()
            await pilot.click(answer)
            await settle()
        assert len(vlc.files) == 1 and not path.exists()
        assert rows(application, "#holdings") == [["", "1", "A", "B"]]

    drive(application, steps)


def test_an_unreachable_phone_is_reported(tmp_path, make_audio, vlc):
    application = app(tmp_path, make_audio, vlc)
    vlc.close()

    async def steps(pilot, settle):
        application.query_one("TabbedContent").active = "library"
        await pilot.pause()
        await pilot.click("#sync")
        await settle()
        assert "WiFi sharing" in log(application)

    drive(application, steps)


def test_library_filter_and_a_row_that_cannot_be_copied(tmp_path, make_audio, vlc):
    application = app(tmp_path, make_audio, vlc)
    with Store(tmp_path / "m.db") as store:
        store.add_file("phone", "x/loose.mp3", size=1)
        store.add_file("phone", "x/b.mp3", size=1, artist="Zed", album="Songs")

    async def steps(pilot, settle):
        application.query_one("TabbedContent").active = "library"
        await pilot.pause()
        assert [r[2] for r in rows(application, "#holdings")] == ["(not identified)", "Zed"]
        await pilot.click("#upload")
        assert "no artist and album" in log(application)
        application.query_one("#filter", Input).value = "songs"
        await pilot.pause()
        assert rows(application, "#holdings") == [["", "1", "Zed", "Songs"]]

    drive(application, steps)


def test_a_finished_download_offers_to_copy_it_to_the_phone(tmp_path, make_audio, vlc):
    application = app(tmp_path, make_audio, vlc)

    async def steps(pilot, settle):
        application.query_one("#artist", Input).value = "A"
        await pilot.click("#find")
        await settle()
        application.query_one("#results").focus()
        for _ in ("album", "playlist"):
            await pilot.press("enter")
            await settle()
        assert vlc.files == {}  # it asks first
        await pilot.click("#yes")
        await settle()
        assert len(vlc.files) == 1
        assert not list((tmp_path / "music").rglob("*.m4a"))  # verified, so removed

    drive(application, steps)
