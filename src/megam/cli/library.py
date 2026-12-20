"""`megam scan`, `import` and `status`."""

import json
from dataclasses import asdict
from pathlib import Path

from megam.config import Config
from megam.db.store import Store
from megam.usecases import batch, library

from . import common


def add_commands(commands) -> None:
    scan = commands.add_parser("scan", help="bring the database in line with the library folder")
    scan.add_argument("--accept-matches", action="store_true", help="trust equal names")
    scan.set_defaults(run=_scan)

    importing = commands.add_parser("import", help="copy an old music folder into the library")
    importing.add_argument("folder", type=Path)
    importing.add_argument("--apply", action="store_true", help="copy; without it only preview")
    importing.add_argument("--accept-matches", action="store_true", help="trust equal names")
    importing.set_defaults(run=_import)

    status = commands.add_parser("status", help="what is owned, missing or failed")
    status.add_argument("artist", nargs="?")
    status.add_argument("--json", action="store_true")
    status.set_defaults(run=_status)

    titles = commands.add_parser("titles", help='remove the "-1" old phone files gave titles')
    titles.add_argument("--apply", action="store_true", help="rename; without it only preview")
    titles.set_defaults(run=_titles)

    missing = commands.add_parser("missing", help="what of an album list is not downloaded yet")
    missing.add_argument("file", type=Path, help="`Artist - Album` lines, as `phone export` writes")
    missing.set_defaults(run=_missing)

    commands.add_parser("suspects", help="albums that hold the same songs").set_defaults(
        run=_suspects
    )


def _scan(config: Config, args) -> int:
    with Store(config.db_path) as store:
        report = library.scan(store, config.library_dir, args.accept_matches)
    for path in report.unidentified:
        print(f"unidentified: {path}")
    for path in report.removed:
        print(f"gone: {path}")
    print(
        f"added {len(report.added)}, unidentified {len(report.unidentified)},"
        f" gone {len(report.removed)}"
    )
    return 0


def _import(config: Config, args) -> int:
    if not args.folder.is_dir():
        print(f"no such folder: {args.folder}")
        return 1
    with Store(config.db_path) as store:
        report = library.import_folder(
            store,
            config.library_dir,
            args.folder,
            args.apply,
            args.accept_matches,
            common.make_cover(config),
        )
    for source, target in report.copies:
        print(f"{source}  ->  {target}")
    for source, reason in report.skipped:
        print(f"skipped: {source}: {reason}")
    verb = "copied" if args.apply else "would copy"
    print(
        f"{verb} {len(report.copies)}, already owned {len(report.owned)},"
        f" skipped {len(report.skipped)}"
    )
    if report.copies and not args.apply:
        print("run again with --apply to copy")
    return 0


def _titles(config: Config, args) -> int:
    with Store(config.db_path) as store:
        fixes = library.title_fixes(store)
        for album, track, clean in fixes:
            print(f"{album.artist.name} - {album.title}: {track.title}  ->  {clean}")
        if args.apply and fixes:
            print(f"copy of the database before the change: {store.backup('before-titles')}")
            for _, track, clean in fixes:
                store.rename_track(track.id, clean)
    print(f"{'renamed' if args.apply else 'would rename'} {len(fixes)} titles")
    if fixes and not args.apply:
        print("run again with --apply to rename; files are not touched")
    return 0


def _suspects(config: Config, args) -> int:
    with Store(config.db_path) as store:
        found = library.suspects(store)
    for artist, titles, songs in found:
        print(f"{artist}: {', '.join(titles)}  (the same {songs} songs)")
    print(f"{len(found)} groups to check")
    return 0


def _missing(config: Config, args) -> int:
    try:
        entries, unclear = batch.parse_album_list(args.file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        print(f"cannot read {args.file}: {error}")
        return 1
    with Store(config.db_path) as store:
        found = library.still_missing(store, entries)
        unnamed = library.unnamed_on_phone(store)
    partial = [(artist, album, songs) for artist, album, songs in found if songs]
    for artist, album, songs in found:
        if songs is None:
            print(f"not downloaded: {artist} - {album}")
    for artist, album, songs in partial:
        print(f"{artist} - {album}, missing {len(songs)}: {', '.join(songs)}")
    for line in unclear:
        print(f"unclear line: {line}")
    print(
        f"{len(entries) - len(found)} of {len(entries)} albums complete,"
        f" {len(partial)} with songs missing, {len(found) - len(partial)} not downloaded"
    )
    if unnamed:
        print(f"{unnamed} phone files have no artist or album, so the list cannot hold them")
    return 0


def _quality_range(qualities: list[str]) -> str:
    """["mp3 48k", "mp3 80k", "aac"] as "aac, mp3 48-80k"."""
    rates: dict[str, list[int]] = {}
    for quality in qualities:
        codec, _, rate = quality.partition(" ")
        rates.setdefault(codec, []).extend([int(rate.rstrip("k"))] if rate else [])
    parts = []
    for codec, found in sorted(rates.items()):
        low, high = (min(found), max(found)) if found else (None, None)
        span = "" if low is None else f" {low}k" if low == high else f" {low}-{high}k"
        parts.append(codec + span)
    return ", ".join(parts)


def _status(config: Config, args) -> int:
    with Store(config.db_path) as store:
        rows = library.status(store, args.artist)
    if args.json:
        print(json.dumps([asdict(r) for r in rows], ensure_ascii=False))
        return 0
    for row in rows:
        quality = f"  {_quality_range(row.quality)}" if row.quality else ""
        print(
            f"{row.artist} - {row.title}: {row.tracks - len(row.missing)}/{row.tracks}"
            f" (mac {row.mac}, phone {row.phone}){quality}"
        )
        if row.missing:
            print(f"    missing: {', '.join(row.missing)}")
        if row.error:
            print(f"    last download failed: {row.error}")
            if row.playlist:
                print(f"    playlist used: {row.playlist}")
    if not rows:
        print("nothing recorded")
    return 0
