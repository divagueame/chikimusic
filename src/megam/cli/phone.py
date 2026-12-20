"""`megam phone …`."""

import sys
from pathlib import Path

from megam.config import Config
from megam.db.store import Store
from megam.usecases import library, phone

from . import common


def add_commands(commands) -> None:
    group = commands.add_parser("phone", help="the music on the phone")
    kinds = group.add_subparsers(dest="kind", required=True)

    def command(name, run, help_):
        sub = kinds.add_parser(name, help=help_)
        sub.set_defaults(run=run)
        return sub

    command("status", _status, "is the phone reachable")
    sync = command("sync", _sync, "read what is on the phone into the database")
    sync.add_argument("--accept-matches", action="store_true", help="trust equal names")
    export = command("export", _export, "write an `Artist - Album` list of the phone")
    export.add_argument("file", type=Path, nargs="?", default=Path("phone_albums.txt"))
    for name, run, help_ in (
        ("upload", _upload, "copy to the phone, then remove the local copy"),
        ("download", _download, "copy from the phone to the Mac"),
    ):
        sub = command(name, run, help_)
        sub.add_argument("artist", nargs=None if name == "download" else "?")
        sub.add_argument("album", nargs="?")
        sub.add_argument("--apply", action="store_true", help="do it; without it only preview")
        if name == "upload":
            sub.add_argument("--keep", action="store_true", help="keep the local files")
            sub.add_argument("--all", action="store_true", help="every album on the Mac")
    command("duplicates", _duplicates, "list copies to delete by hand in VLC")


def _status(config: Config, args) -> int:
    online = common.make_device(config).is_online()
    print("phone connected" if online else "phone not reachable: is VLC WiFi sharing on?")
    return 0 if online else 1


def _progress(done: int, total: int) -> None:
    if done % 100 == 0 or done == total:
        print(f"read {done}/{total}", file=sys.stderr, flush=True)


def _sync(config: Config, args) -> int:
    with Store(config.db_path) as store:
        report = phone.refresh(
            store, common.make_device(config), args.accept_matches, _progress
        )
    print(
        f"{report.added} new ({report.unidentified} not linked to a track),"
        f" {report.linked} linked by name, {report.gone} gone, {report.unreadable} unreadable"
    )
    return 0


def _export(config: Config, args) -> int:
    with Store(config.db_path) as store:
        albums = phone.album_list(store)
    if not albums:
        print("nothing indexed; run `megam phone sync` first")
        return 1
    args.file.write_text("".join(f"{a}\n" for a in albums), encoding="utf-8")
    print(f"{len(albums)} albums written to {args.file}")
    return 0


def _report(report: phone.CopyReport, apply: bool, verb: str) -> int:
    if not report.matched:
        where = "Mac" if verb == "upload" else "phone"
        print(f"megam: nothing by that artist and album on the {where}", file=sys.stderr)
        return 1
    for name in report.present:
        print(f"already on the phone: {name}")
    if not (report.planned or report.present or report.kept):
        print(f"nothing to {verb}")
        return 0
    if not apply:
        for name, reason in report.kept:
            print(f"will stay: {name}: {reason}")
        print("\n".join(map(str, report.planned)))
        print(f"{len(report.planned)} files; run again with --apply to {verb}")
        return 0
    for name, reason in report.kept:
        print(f"not copied: {name}: {reason}")
    print(f"copied {len(report.verified)}, failed {len(report.kept)}")
    return 1 if report.kept else 0


def _upload(config: Config, args) -> int:
    if args.all == bool(args.artist):
        print("megam: name an artist, or use --all", file=sys.stderr)
        return 2
    total = phone.CopyReport()
    with Store(config.db_path) as store:
        device = common.make_device(config)
        names = [(args.artist, args.album)]
        if args.all:
            names = [
                (h.artist, h.album)
                for h in library.holdings(store)
                if h.mac and h.artist and h.album
            ]
        for artist, album in names:
            if args.all:
                print(f"{artist} - {album}", file=sys.stderr, flush=True)
            report = phone.upload(
                store, device, config.library_dir, artist, album, args.apply, args.keep
            )
            total.matched += report.matched
            for part in ("present", "planned", "verified", "kept"):
                getattr(total, part).extend(getattr(report, part))
    if (total.planned or total.present) and not args.apply and not args.keep:
        print("local copies are removed once verified on the phone (--keep to hold on to them)")
    return _report(total, args.apply, "upload")


def _download(config: Config, args) -> int:
    with Store(config.db_path) as store:
        report = phone.download(
            store,
            common.make_device(config),
            config.library_dir,
            args.artist,
            args.album,
            args.apply,
        )
    return _report(report, args.apply, "download")


def _duplicates(config: Config, args) -> int:
    with Store(config.db_path) as store:
        groups = phone.duplicates(store)
    for keep, *extra in groups:
        print(f"{keep}: delete {', '.join(extra)}")
    print(f"{len(groups)} to clean up in the VLC app" if groups else "no copies found")
    return 0
