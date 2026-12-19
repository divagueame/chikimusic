"""Command line entry point."""

import argparse
import logging
import sys
from dataclasses import asdict
from importlib.metadata import version

from megam.config import ConfigError, load


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="megam", description="Private music manager.")
    parser.add_argument("--version", action="version", version=f"megam {version('megam')}")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug messages")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("config", help="show the settings in use")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        config = load()
    except ConfigError as error:
        print(f"megam: {error}", file=sys.stderr)
        return 2
    for name, value in asdict(config).items():
        print(f"{name} = {value if value is not None else '(not set)'}")
    return 0
