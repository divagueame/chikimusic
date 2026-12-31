"""ChikiMusic's releases on GitHub: which is the newest, and what it has for this computer."""

import platform
import re
import sys

from .musicbrainz import MetadataError, http_json

_REPO = "divagueame/chikimusic"
_API = f"https://api.github.com/repos/{_REPO}/releases/"
_HEADERS = {"User-Agent": "ChikiMusic", "Accept": "application/vnd.github+json"}
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def page(version: str) -> str:
    """Where that release is downloaded; built here, so no address from outside is opened."""
    return f"https://github.com/{_REPO}/releases/tag/v{version}"


def latest(fetch=http_json) -> str:
    """The number, like "0.1.2", of the newest release that has the app for this computer."""
    status, body = fetch(_API.rstrip("/") + "?per_page=30", _HEADERS)
    system = "windows" if sys.platform == "win32" else "mac"  # the Mac's is often added hours later
    numbers = [
        tuple(map(int, found.groups()))
        for release in (body if status == 200 else [])
        if (found := _VERSION.fullmatch(str(release.get("tag_name", "")))) and not release.get("prerelease")
        and any(f"-{system}-" in asset["name"] for asset in release.get("assets", []))
    ]
    if not numbers:
        raise MetadataError(f"GitHub: no release found for {system} (HTTP {status})")
    return ".".join(map(str, max(numbers)))


def asset(version: str, fetch=http_json) -> tuple[str, str]:
    """(name, SHA-256) of the file that release has for this computer."""
    name = "ChikiMusic-windows-x64.zip" if sys.platform == "win32" else f"ChikiMusic-mac-{platform.machine()}.dmg"
    status, body = fetch(f"{_API}tags/v{version}", _HEADERS)
    digest = next((a.get("digest") or "" for a in body.get("assets", []) if a["name"] == name), "")
    if status != 200 or not digest.startswith("sha256:"):
        raise MetadataError(f"GitHub: nothing for this computer (HTTP {status})")
    return name, digest.removeprefix("sha256:")


def download(version: str, name: str) -> str:
    """Built here, like `page`."""
    return f"https://github.com/{_REPO}/releases/download/v{version}/{name}"


def newer(version: str, than: str) -> bool:
    numbers = [_VERSION.fullmatch(v) for v in (version, than)]
    if not all(numbers):
        return False
    new, old = (tuple(map(int, n.groups())) for n in numbers)
    return new > old
