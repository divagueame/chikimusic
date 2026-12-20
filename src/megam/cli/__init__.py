"""Command line entry point."""

import argparse
import json
import logging
import sys
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path

from megam.adapters.musicbrainz import MetadataError
from megam.adapters.vlc import DeviceError
from megam.adapters.youtube import SourceError
from megam.config import Config, ConfigError, load
from megam.db.store import Store
from megam.usecases import search

from . import common, get, library, phone


def _show_config(config: Config, args) -> int:
    for name, value in asdict(config).items():
        print(f"{name} = {value if value is not None else '(not set)'}")
    return 0


def _search_artist(config: Config, args) -> int:
    artists = common.make_metadata(config).search_artists(args.name)
    if args.json:
        print(json.dumps([asdict(a) for a in artists], ensure_ascii=False))
    else:
        print("\n".join(map(common.artist_line, artists)) or "no artist found")
    return 0 if artists else 1


def _search_albums(config: Config, args) -> int:
    metadata = common.make_metadata(config)
    artist = search.resolve_artist(metadata, args.name, args.mbid)
    with Store(config.db_path) as store:
        albums = search.albums_with_ownership(metadata, store, artist)
    rows = []
    for item in albums:  # printed one by one: each tracklist is its own request
        album = item.album
        tracks, seconds = search.album_size(metadata, album)
        if args.json:
            rows.append(
                {
                    "mbid": album.mbid,
                    "ref": album.ref,
                    "title": album.title,
                    "year": album.year,
                    "type": album.type,
                    "tracks": tracks,
                    "seconds": seconds,
                    "owned": item.owned,
                    "maybe": item.maybe,
                }
            )
            continue
        marks = item.owned + [f"{m}?" for m in item.maybe]
        kind = "" if album.type == "Album" else f" ({album.type.lower()})"
        owned = f"  [{', '.join(marks)}]" if marks else ""
        size = f"  {tracks} tracks" if tracks else "  ? tracks"
        size += f", {common.length_text(seconds)}" if seconds else ""
        print(f"{album.year or '    '}  {album.title}{kind}{size}{owned}", flush=True)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    return 0


def _tui(config: Config, args) -> int:
    from megam.tui.app import MegamApp  # only this command needs the interface

    MegamApp(config).run()
    return 0


def _gui(config: Config, args) -> int:
    from megam.gui.app import run  # only this command needs the window

    run(config)
    return 0


def _install_app(config: Config, args) -> int:
    if sys.platform != "darwin":
        print("only for macOS so far")
        return 1
    from megam.gui.install import install

    try:
        app = install(Path.home() / "Applications")
    except FileExistsError as error:
        print(error)
        return 1
    print(f"made {app}; search Spotlight for ChikiMusic")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="megam", description="Private music manager.")
    parser.add_argument("--version", action="version", version=f"megam {version('megam')}")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug messages")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(group, name, run, help_):
        sub = group.add_parser(name, help=help_)
        sub.set_defaults(run=run)
        return sub

    command(commands, "config", _show_config, "show the settings in use")
    command(commands, "tui", _tui, "open the terminal interface")
    command(commands, "gui", _gui, "open the window")
    command(commands, "install-app", _install_app, "add ChikiMusic to your applications")

    searching = commands.add_parser("search", help="look up artists and albums")
    kinds = searching.add_subparsers(dest="kind", required=True)
    for name, run, help_ in (
        ("artist", _search_artist, "artists matching a name"),
        ("albums", _search_albums, "albums of an artist, with owned markers"),
    ):
        sub = command(kinds, name, run, help_)
        sub.add_argument("name")
        sub.add_argument("--json", action="store_true")
        if name == "albums":
            sub.add_argument("--mbid", help="choose between artists with the same name")
    get.add_commands(commands)
    library.add_commands(commands)
    phone.add_commands(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        config = load()
        if quality := getattr(args, "quality", None):
            config = replace(config, quality=quality)
        return args.run(config, args)
    except search.ArtistNotResolved as error:
        print(f"megam: no single artist called {error.name!r}; use --mbid", file=sys.stderr)
        for artist in error.candidates:
            print(f"  {common.artist_line(artist)}", file=sys.stderr)
        return 1
    except ConfigError as error:
        print(f"megam: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("megam: cancelled", file=sys.stderr)
        return 130
    except (MetadataError, SourceError, DeviceError) as error:
        print(f"megam: {error}", file=sys.stderr)
        return 1
