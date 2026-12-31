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
    """The number of the newest release, like "0.1.2", once it has the app for this computer."""
    status, body = fetch(_API + "latest", _HEADERS)
    found = _VERSION.fullmatch(str(body.get("tag_name", "")))
    if status != 200 or not found:
        raise MetadataError(f"GitHub: no release found (HTTP {status})")
    system = "windows" if sys.platform == "win32" else "mac"  # the Mac's is often added later
    if not any(f"-{system}-" in asset["name"] for asset in body.get("assets", [])):
        raise MetadataError(f"release {found[0]} has nothing for {system} yet")
    return ".".join(found.groups())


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
