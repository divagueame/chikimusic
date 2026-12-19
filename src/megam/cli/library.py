"""`megam scan`, `import` and `status`."""

import json
from dataclasses import asdict
from pathlib import Path

from megam.config import Config
from megam.db.store import Store
from megam.usecases import library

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


def _status(config: Config, args) -> int:
    with Store(config.db_path) as store:
        rows = library.status(store, args.artist)
    if args.json:
        print(json.dumps([asdict(r) for r in rows], ensure_ascii=False))
        return 0
    for row in rows:
        quality = f"  {', '.join(row.quality)}" if row.quality else ""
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
