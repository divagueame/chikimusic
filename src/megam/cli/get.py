"""`megam get album`, `get list` and `get playlist`."""

import json
import sys
from pathlib import Path

from megam.config import Config
from megam.db.store import Store
from megam.domain.match import match_key
from megam.domain.models import Candidate, SourceBlocked
from megam.usecases import batch, get, playlists, repair, search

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
    album.add_argument("--again", action="store_true", help="also what is already on the phone")
    album.set_defaults(run=_get_album)

    listed = kinds.add_parser("list", help="download `Artist - Album` lines of a file")
    listed.add_argument("file", type=Path)
    listed.add_argument("--again", action="store_true", help="also what is already on the phone")
    listed.set_defaults(run=_get_list)

    playlist = kinds.add_parser("playlist", help="search playlists by name and download them")
    playlist.add_argument("name")
    playlist.add_argument("--pick", help="numbers to download, such as 1,3")
    playlist.set_defaults(run=_get_playlist)

    for kind in (album, listed, playlist):
        kind.add_argument("--quality", choices=["best", "small"], help="overrides the setting")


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
        if (args.album_mbid in (a.mbid, a.ref) if args.album_mbid else match_key(a.title) == match_key(args.title))
    ]
    if len(matches) != 1:
        _say(f"no single album called {args.title!r}; use --album-mbid")
        for a in matches or albums:
            _say(f"  {a.mbid or a.ref}  {a.year or '    '}  {a.title} ({a.type.lower()})")
        return 1
    album = matches[0]
    tracks = metadata.tracks(album)
    if not tracks:
        _say("no tracklist found for this album")
        return 1

    with Store(config.db_path) as store:
        if note := get.had_before(store, config.library_dir, album):
            _say(note)
        if "phone" in set().union(*store.album_locations(album)) and not args.again:
            _say("some of this album is on your phone; --again downloads that too")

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
            playlist_url=chosen.candidate.url,
            again=args.again,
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
                    "stand_in_cover": report.stand_in_cover,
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
    if report.stand_in_cover:
        print(f"cover: {report.stand_in_cover} (the album's own was not found)")


def _get_list(config: Config, args) -> int:
    """No questions asked: each song is taken where it is found close enough."""
    try:
        entries, unclear = batch.parse_album_list(args.file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        _say(f"cannot read {args.file}: {error}")
        return 1
    problems = [f"{line}: unclear line" for line in unclear]
    source = common.make_source(config)
    cover = common.make_cover(config)
    with Store(config.db_path) as store:
        for name, title in entries:
            label = f"{name} - {title}"
            try:
                # nobody is waiting, so be patient; a fresh one each time, so that one
                # busy spell does not send the rest of the list to the other catalogue
                metadata = common.make_metadata(config, attempts=8)
                try:
                    artists = [search.resolve_artist(metadata, name)]
                except search.ArtistNotResolved as error:  # the album may tell them apart
                    artists = [a for a in error.candidates if match_key(a.name) == match_key(name)]
                    if not artists:
                        raise
                found = [
                    a
                    for artist in artists
                    for a in metadata.albums(artist)
                    if match_key(a.title) == match_key(title)
                ]
                if len(found) != 1:
                    problems.append(f"{label}: {len(found)} albums with that title")
                    continue
                if not args.again and "phone" in set().union(*store.album_locations(found[0])):
                    print(f"already have: {label} (on the phone)")
                    continue
                if note := get.had_before(store, config.library_dir, found[0]):
                    print(f"{label}: {note}")
                tracks = metadata.tracks(found[0])
                album, saved = get.save(store, found[0], tracks)
                have = get.owned_tracks(store, config.library_dir)
                if args.again:  # only the Mac counts; vanished files were just dropped
                    have = {f.track_id for f in store.files("mac")}
                if saved and all(t.id in have for t in saved):
                    print(f"already have: {label}")
                    continue
                ranked = playlists.rank_candidates(source, album, saved)
                matching, url = playlists.usable(ranked, album, saved)
                if url:
                    _say(f"{label}: using {next(r.candidate.title for r in ranked if r.candidate.url == url)}")

                def fetch(matching, url, album=album, saved=saved):
                    return get.download_album(
                        source, cover, store, config.library_dir, album, saved,
                        matching, progress=_say, playlist_url=url, again=args.again,
                    )

                report = fetch(matching, url)
                left = report.missing + [t for t, _ in report.failed]
                lost = []
                for track in left:  # what the playlist did not give
                    _say(f"{label}: looking for {track.title}")
                    if not repair.fetch_alone(source, album, track, fetch)[1]:
                        lost.append(track.title)
                if lost:
                    problems.append(f"{label}: missing {', '.join(lost)}")
                else:
                    print(f"done: {label}")
            except SourceBlocked:
                problems.append(f"{label}: YouTube is refusing for now; stopped. Run this again later")
                break
            except search.ArtistNotResolved:
                problems.append(f"{label}: no single artist of that name")
            except Exception as error:  # one album must not end an unattended run
                problems.append(f"{label}: {error}")
    for line in problems:
        print(f"not done: {line}")
    return 1 if problems else 0


def _get_playlist(config: Config, args) -> int:
    source = common.make_source(config)
    found = source.search_playlists(args.name)
    if not found:
        _say("no playlist found")
        return 1
    picks = [int(n) for n in (args.pick or "").split(",") if n.strip().isdigit()]
    if not picks or not all(1 <= n <= len(found) for n in picks):
        for number, candidate in enumerate(found, 1):
            by = f"  · {candidate.channel}" if candidate.channel else ""
            print(f"{number:2}. {candidate.title}{by}\n      {candidate.url}")
        print("run again with --pick 1,3")
        return 1
    complete = True
    with Store(config.db_path) as store:
        for number in picks:
            candidate = source.with_tracks(found[number - 1])
            album, tracks, matching = batch.playlist_album(store, args.name, candidate)
            report = get.download_album(
                source, common.make_cover(config), store, config.library_dir,
                album, tracks, matching, progress=_say,
                playlist_url=candidate.url,
            )
            print(f"{album.title}:")
            _print_report(report, False)
            complete = complete and report.complete
    return 0 if complete else 1
