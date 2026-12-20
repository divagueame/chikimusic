"""Terminal interface. It calls the same use cases as the command line."""

from dataclasses import replace
from datetime import UTC, datetime

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.coordinate import Coordinate
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Input,
    Label,
    Log,
    TabbedContent,
    TabPane,
)
from textual.worker import get_current_worker

from megam.adapters.vlc import DeviceError
from megam.cli import common
from megam.config import Config
from megam.db.store import Store
from megam.domain.match import match_key
from megam.usecases import get, library, phone, playlists, search


def _local_time(utc: str) -> str:
    """The database keeps UTC."""
    return datetime.fromisoformat(utc).replace(tzinfo=UTC).astimezone().strftime("%d %b %H:%M")


class Confirm(ModalScreen[bool]):
    def __init__(self, question: str):
        super().__init__()
        self._question = question

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm"):
            yield Label(self._question, markup=False)
            with Horizontal(classes="row"):
                yield Button("No", id="no")
                yield Button("Yes", id="yes", variant="warning")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")


class MegamApp(App):
    TITLE = "Mega Music"
    CSS = """
    .row { height: auto; }
    .row Input { width: 1fr; }
    TabbedContent { height: 1fr; }
    Log { height: 6; border-top: solid $accent; }
    #library Button, #library Checkbox { margin-right: 2; }
    Confirm { align: center middle; }
    #confirm { width: 70; height: auto; padding: 1 2; background: $surface; border: solid $accent; }
    """
    BINDINGS = [("ctrl+q", "quit", "Quit"), ("escape", "cancel", "Cancel task")]

    def __init__(
        self,
        config: Config,
        metadata=common.make_metadata,
        source=common.make_source,
        cover=common.make_cover,
        device=common.make_device,
    ):
        super().__init__()
        self._config = config
        self._make_metadata, self._make_source = metadata, source
        self._make_cover, self._make_device = cover, device
        self._rows: list = []  # what choosing each row of #results does
        self._shown: list = []  # the holdings in #holdings

    def compose(self) -> ComposeResult:
        with TabbedContent():
            with TabPane("Get", id="get"):
                with Horizontal(classes="row"):
                    yield Input(placeholder="artist", id="artist")
                    yield Input(placeholder="album (empty: list them)", id="album")
                    yield Button("Find", id="find", variant="primary")
                with Horizontal(classes="row"):
                    yield Checkbox("smaller files", self._config.quality == "small", id="small")
                    yield Checkbox("also what is on the phone", id="again")
                yield DataTable(id="results", cursor_type="row")
            with TabPane("Library", id="library"):
                yield Label("Albums still on the Mac come first. Highlight one, then Copy to phone.")
                yield Input(placeholder="filter by artist or album", id="filter", compact=True)
                with Horizontal(classes="row"):
                    yield Button("Copy to phone", id="upload", compact=True)
                    yield Button("Copy to Mac", id="download", compact=True)
                    yield Button("Sync phone", id="sync", compact=True)
                    yield Button("Duplicates", id="duplicates", compact=True)
                with Horizontal(classes="row"):
                    yield Checkbox("all the artist's albums", id="whole", compact=True)
                    yield Checkbox("keep Mac files", id="keep", compact=True)
                yield DataTable(id="holdings", cursor_type="row")
            with TabPane("Jobs", id="jobs"):
                yield DataTable(id="job-list", cursor_type="row")
        yield Log()
        yield Footer()

    # -- shared --

    def _say(self, message: str) -> None:
        self.query_one(Log).write_line(message)

    def _tell(self, message: str) -> None:
        """`_say` from a worker thread."""
        self.call_from_thread(self._say, message)

    def _start(self, task) -> None:
        """Run one task at a time off the screen's thread; show what goes wrong."""
        if any(not w.is_finished and w.group != "sizes" for w in self.workers):
            self._say("wait for the current task, or press Escape to cancel it")
            return

        def run():
            try:
                task()
            except search.ArtistNotResolved as error:
                self.call_from_thread(self._show_artists, error.candidates)
            except InterruptedError:
                self._tell("cancelled")
            except Exception as error:  # a failed task must not close the app
                self._tell(f"error: {error}")

        self.run_worker(run, thread=True)

    def action_cancel(self) -> None:
        self.workers.cancel_all()

    def _show(self, columns: list[str], rows: list[tuple], choices: list) -> None:
        self.workers.cancel_group(self, "sizes")  # they belong to the old rows
        table = self.query_one("#results", DataTable)
        table.clear(columns=True)
        table.add_columns(*columns)
        for row in rows:
            table.add_row(*(Text(str(cell)) for cell in row))
        self._rows = choices
        table.focus()

    @on(DataTable.RowSelected, "#results")
    def _chosen(self, event: DataTable.RowSelected) -> None:
        self._start(self._rows[event.cursor_row])

    # -- get --

    @on(Button.Pressed, "#find")
    @on(Input.Submitted, "#artist, #album")
    def _find(self) -> None:
        name = self.query_one("#artist", Input).value.strip()
        title = self.query_one("#album", Input).value.strip()
        if name:
            self._start(lambda: self._albums(name, title))

    def _show_artists(self, artists: list) -> None:
        title = self.query_one("#album", Input).value.strip()
        if not artists:
            self._say("no artist found")
            return
        self._say("which artist?")
        self._show(
            ["artist", "note"],
            [(a.name, a.disambiguation) for a in artists],
            [lambda a=a: self._albums_of(self._make_metadata(self._config), a, title) for a in artists],
        )

    def _albums(self, name: str, title: str) -> None:
        metadata = self._make_metadata(self._config)
        self._tell(f"looking up {name}...")
        self._albums_of(metadata, search.resolve_artist(metadata, name), title)

    def _albums_of(self, metadata, artist, title: str) -> None:
        with Store(self._config.db_path) as store:
            found = search.albums_with_ownership(metadata, store, artist)
        if title:
            matches = [a for a in found if match_key(a.album.title) == match_key(title)]
            if len(matches) == 1:
                return self._playlists(metadata, matches[0].album)
            found = matches or found
        self.call_from_thread(self._show_albums, metadata, found)

    def _show_albums(self, metadata, found: list) -> None:
        self._show(
            ["year", "album", "type", "tracks", "length", "have"],
            [
                (
                    a.album.year or "",
                    a.album.title,
                    a.album.type,
                    "...",
                    "",
                    " ".join(a.owned + [f"{m}?" for m in a.maybe]),
                )
                for a in found
            ],
            [lambda a=a: self._playlists(metadata, a.album) for a in found],
        )

        def count() -> None:
            worker = get_current_worker()
            for row, item in enumerate(found):
                if worker.is_cancelled:
                    return
                size = search.album_size(metadata, item.album)
                if not worker.is_cancelled:
                    self.call_from_thread(self._show_size, worker, row, *size)

        self.run_worker(count, thread=True, group="sizes", exclusive=True)

    def _show_size(self, worker, row: int, tracks, seconds) -> None:
        if worker.is_cancelled:  # the table has other rows by now
            return
        table = self.query_one("#results", DataTable)
        table.update_cell_at(Coordinate(row, 3), Text(str(tracks or "?")), update_width=True)
        table.update_cell_at(Coordinate(row, 4), Text(common.length_text(seconds)), update_width=True)

    def _playlists(self, metadata, album) -> None:
        self._tell(f"searching playlists for {album.title}...")
        tracks = metadata.tracks(album)
        if not tracks:
            return self._tell("no tracklist found for this album")
        with Store(self._config.db_path) as store:
            if note := get.had_before(store, self._config.library_dir, album):
                self._tell(note)
        ranked = playlists.rank_candidates(self._make_source(self._config), album, tracks)
        if not ranked:
            return self._tell("no playlist found")
        self._tell("Enter on a playlist downloads it")
        self.call_from_thread(
            self._show,
            ["match", "tracks", "playlist", "channel"],
            [
                (
                    f"{r.score:.0%}",
                    f"{len(r.matching.pairs)}/{len(tracks)}",
                    r.candidate.title,
                    r.candidate.channel,
                )
                for r in ranked
            ],
            [lambda r=r: self._download(album, tracks, r) for r in ranked],
        )

    def _download(self, album, tracks, ranked) -> None:
        quality = "small" if self.query_one("#small", Checkbox).value else "best"
        keep = self.query_one("#keep", Checkbox).value
        config = replace(self._config, quality=quality)
        worker = get_current_worker()
        with Store(config.db_path) as store:
            album, tracks = get.save(store, album, tracks)
            report = get.download_album(
                self._make_source(config),
                self._make_cover(config),
                store,
                config.library_dir,
                album,
                tracks,
                ranked.matching,
                progress=self._tell,
                cancelled=lambda: worker.is_cancelled,
                playlist_url=ranked.candidate.url,
                again=self.query_one("#again", Checkbox).value,
            )
        self._tell(f"downloaded {len(report.downloaded)}, already had {len(report.owned)}")
        for track in report.missing:
            self._tell(f"missing: {track.number:02} {track.title}")
        for track, error in report.failed:
            self._tell(f"failed: {track.number:02} {track.title}: {error}")
        if report.stand_in_cover:
            self._tell(f"cover: {report.stand_in_cover} (the album's own was not found)")
        if report.downloaded and config.phone_host:  # the usual next step: offer it
            try:
                self._transfer("upload", album.artist.name, album.title, keep, apply=False)
            except DeviceError as error:
                self._tell(f"{error}. Copy it later from the Library tab")

    # -- library --

    @on(Input.Changed, "#filter")
    def _show_library(self) -> None:
        wanted = self.query_one("#filter", Input).value.strip().casefold()
        table = self.query_one("#holdings", DataTable)
        chosen = None  # stay on the same album when the rows change
        if 0 <= table.cursor_row < len(self._shown):
            chosen = self._shown[table.cursor_row].artist, self._shown[table.cursor_row].album
        with Store(self._config.db_path) as store:
            self._shown = [
                h
                for h in library.holdings(store)
                if wanted in f"{h.artist} {h.album}".casefold()
            ]
        self._shown.sort(key=lambda h: not h.mac)  # those are waiting to be copied
        table.clear(columns=True)
        table.add_columns("Mac", "phone", "artist", "album")
        for h in self._shown:
            cells = (h.mac or "", h.phone or "", h.artist or "(not identified)", h.album)
            table.add_row(*(Text(str(cell)) for cell in cells))
        keys = [(h.artist, h.album) for h in self._shown]
        table.move_cursor(row=keys.index(chosen) if chosen in keys else 0)

    @on(Button.Pressed, "#sync")
    def _sync(self) -> None:
        def task():
            def progress(done, total):
                if done % 100 == 0 or done == total:
                    self._tell(f"read {done}/{total}")

            self._tell("reading the phone...")
            with Store(self._config.db_path) as store:
                r = phone.refresh(store, self._make_device(self._config), progress=progress)
            self._tell(
                f"{r.added} new ({r.unidentified} not linked), {r.linked} linked by name,"
                f" {r.gone} gone, {r.unreadable} unreadable"
            )
            self.call_from_thread(self._show_library)

        self._start(task)

    @on(Button.Pressed, "#duplicates")
    def _duplicates(self) -> None:
        def task():
            with Store(self._config.db_path) as store:
                groups = phone.duplicates(store)
            for keep, *extra in groups:
                self._tell(f"{keep}: delete {', '.join(extra)}")
            self._tell(f"{len(groups)} to clean up in the VLC app" if groups else "no copies found")

        self._start(task)

    @on(Button.Pressed, "#upload, #download")
    def _copy(self, event: Button.Pressed) -> None:
        kind = event.button.id
        row = self.query_one("#holdings", DataTable).cursor_row
        if not 0 <= row < len(self._shown):
            self._say("nothing to copy: the list is empty")
            return
        artist, album = self._shown[row].artist, self._shown[row].album
        if self.query_one("#whole", Checkbox).value:
            album = None
        if not artist or album == "":
            self._say("that row has no artist and album to copy by")
            return
        keep = self.query_one("#keep", Checkbox).value
        self._start(lambda: self._transfer(kind, artist, album, keep, apply=False))

    def _transfer(self, kind, artist, album, keep, apply: bool) -> None:
        options = {"keep": keep} if kind == "upload" else {}
        with Store(self._config.db_path) as store:
            report = getattr(phone, kind)(
                store,
                self._make_device(self._config),
                self._config.library_dir,
                artist,
                album,
                apply=apply,
                **options,
            )
        for name in report.present:
            self._tell(f"already on the phone: {name}")
        for name, reason in report.kept:
            self._tell(f"not copied: {name}: {reason}")
        if apply:
            self.call_from_thread(self._show_library)
            return self._tell(f"copied {len(report.verified)}, failed {len(report.kept)}")
        for name in report.planned:
            self._tell(str(name))
        removes = kind == "upload" and not keep
        where = "to the phone" if kind == "upload" else "to the Mac"
        what = f"{artist} - {album}" if album else f"all of {artist}"
        if not (report.planned or (removes and report.present)):
            return self._tell(f"nothing to copy {where}: {what}")
        question = f"Copy {len(report.planned)} files of {what} {where}?"
        if removes:
            question += " Mac files are removed once verified on the phone."

        def answered(yes: bool | None) -> None:
            if yes:
                self._start(lambda: self._transfer(kind, artist, album, keep, apply=True))

        self.call_from_thread(self.push_screen, Confirm(question), answered)

    # -- jobs --

    @on(TabbedContent.TabActivated)
    def _show_jobs(self, event: TabbedContent.TabActivated) -> None:
        if event.pane.id == "library":
            self._show_library()
        if event.pane.id != "jobs":
            return
        table = self.query_one("#job-list", DataTable)
        table.clear(columns=True)
        table.add_columns("state", "kind", "album", "problem", "started")
        with Store(self._config.db_path) as store:
            names = {a.id: f"{a.artist.name} - {a.title}" for a in store.albums()}
            for job in reversed(store.jobs()):
                cells = (job.state, job.kind, names.get(job.album_id, ""), job.error or "", _local_time(job.created_at))
                table.add_row(*(Text(str(cell)) for cell in cells))
