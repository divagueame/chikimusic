"""`megam get album`."""

import json
import sys

from megam.config import Config
from megam.db.store import Store
from megam.domain.match import match_key
from megam.domain.models import Candidate
from megam.usecases import get, playlists, search

from . import common


def add_commands(commands) -> None:
    group = commands.add_parser("get", help="download music")
    kinds = group.add_subparsers(dest="kind", required=True)
    album = kinds.add_parser("album", help="download the tracks of an album you lack")
    album.add_argument("artist")
    album.add_argument("title")
    album.add_argument("--mbid", help="choose between artists with the same name")
    album.add_argument("--album-mbid", help="choose between albums with the same title")
    album.add_argument("--url", help="use this playlist instead of searching")
    album.add_argument("--pick", type=int, help="number of the playlist to use")
    album.add_argument("--json", action="store_true")
    album.set_defaults(run=_get_album)


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _describe(number: int, ranked: playlists.Ranked, total: int) -> str:
    matching, candidate = ranked.matching, ranked.candidate
    extra = f", {len(matching.extra)} extra" if matching.extra else ""
    by = f"  · {candidate.channel}" if candidate.channel else ""
    return (
        f"{number:2}. {ranked.score:4.0%}  {len(matching.pairs)}/{total} tracks{extra}"
        f"  {candidate.title}{by}\n      {candidate.url}"
    )


def _choose(args, ranked: list[playlists.Ranked], total: int) -> playlists.Ranked | None:
    """The playlist the user named. Never picks on its own."""
    if args.url:
        return ranked[0]
    if args.pick is None:
        print("\n".join(_describe(n, r, total) for n, r in enumerate(ranked, 1)))
        if not sys.stdin.isatty() or args.json:
            print("run again with --pick N")
            return None
        answer = input("playlist number (Enter to cancel): ").strip()
        args.pick = int(answer) if answer.isdigit() else 0
    if 1 <= args.pick <= len(ranked):
        return ranked[args.pick - 1]
    _say("nothing downloaded")
    return None


def _get_album(config: Config, args) -> int:
    metadata = common.make_metadata(config)
    artist = search.resolve_artist(metadata, args.artist, args.mbid)
    albums = metadata.albums(artist)
    matches = [
        a
        for a in albums
        if (a.mbid == args.album_mbid if args.album_mbid else match_key(a.title) == match_key(args.title))
    ]
    if len(matches) != 1:
        _say(f"no single album called {args.title!r}; use --album-mbid")
        for a in matches or albums:
            _say(f"  {a.mbid}  {a.year or '    '}  {a.title} ({a.type.lower()})")
        return 1
    album = matches[0]
    tracks = metadata.tracks(album)
    if not tracks:
        _say("MusicBrainz has no tracklist for this album")
        return 1

    source = common.make_source(config)
    if args.url:
        candidate = source.with_tracks(Candidate(args.url, args.url))
        ranked = [playlists.rank(candidate, album, tracks)]
    else:
        _say("searching playlists...")
        ranked = playlists.rank_candidates(source, album, tracks)
    if not ranked:
        _say("no playlist found; pass one with --url")
        return 1
    chosen = _choose(args, ranked, len(tracks))
    if not chosen:
        return 1

    with Store(config.db_path) as store:
        album, tracks = get.save(store, album, tracks)
        report = get.download_album(
            source,
            common.make_cover(config),
            store,
            config.library_dir,
            album,
            tracks,
            chosen.matching,
            progress=_say,
        )
    _print_report(report, args.json)
    return 0 if report.complete else 1


def _print_report(report: get.Report, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(
                {
                    "downloaded": [t.title for t in report.downloaded],
                    "owned": [t.title for t in report.owned],
                    "missing": [t.title for t in report.missing],
                    "failed": [{"title": t.title, "error": e} for t, e in report.failed],
                },
                ensure_ascii=False,
            )
        )
        return
    print(f"downloaded {len(report.downloaded)}, already had {len(report.owned)}")
    for track in report.missing:
        print(f"missing: {track.number:02} {track.title}")
    for track, error in report.failed:
        print(f"failed: {track.number:02} {track.title}: {error}")
