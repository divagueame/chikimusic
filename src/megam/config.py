"""Settings from a TOML file, each overridable by MEGAM_<NAME>. Frozen contract."""

import json
import os
import re
import threading
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path

DEFAULT_PATH = "~/.config/megam/config.toml"
_saving = threading.Lock()  # the window saves from several threads


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    library_dir: Path = Path.home() / "Music" / "megam"
    db_path: Path = Path.home() / ".local" / "share" / "megam" / "megam.db"
    phone_host: str | None = None
    contact: str | None = None  # sent to MusicBrainz, which asks for one
    quality: str = "best"  # of downloads: best or small
    auto_copy: str = "no"  # yes: the window copies each album to the phone as it finishes
    remove_sent: str = "yes"  # no: the window keeps the files it has copied to the phone
    favourites: str = "no"  # yes: the window has hearts, and the songs and albums they keep
    side_column: str = "no"  # yes: on a wide window the player and the album's songs are beside the Library
    playlists: str = "no"  # yes: the window has a Playlists tab, and a + on songs and albums
    language: str = ""  # of the window: en, es, de, fr, it; empty follows the computer
    theme: str = ""  # colours of the window: ocean, forest, sunset, paper, cover, custom; empty is violet
    accent: str = ""  # of the custom theme: "#rrggbb"; empty is violet's
    accent2: str = ""  # its second colour
    appearance: str = ""  # of the window, but Paper: light or dark; empty follows the computer
    blur: str = ""  # of its background picture, 0 to 20; empty is 3
    veil: str = ""  # how much the theme covers the picture, 30 to 95 percent; empty is 70

    def require(self, name: str) -> str:
        value = getattr(self, name)
        if not value:
            raise ConfigError(
                f"missing setting {name}: add it to {DEFAULT_PATH} or set MEGAM_{name.upper()}"
            )
        return value


def load(env: Mapping[str, str] = os.environ, must_exist: bool = True) -> Config:
    """Read settings. A file named by MEGAM_CONFIG must exist; the default one need not.

    Without `must_exist` neither has to, and settings that are not known are passed over."""
    explicit = env.get("MEGAM_CONFIG")
    path = Path(explicit or DEFAULT_PATH).expanduser()
    values: dict = {}
    if path.exists():
        try:
            values = tomllib.loads(path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise ConfigError(f"{path}: {error}") from error
    elif explicit and must_exist:
        raise ConfigError(f"config file not found: {path}")

    names = [f.name for f in fields(Config)]
    if unknown := sorted(set(values) - set(names)):
        # a newer version's, say: passed over if `save` can keep it as it is
        if must_exist or not all(re.fullmatch(r"[\w-]+", n, re.ASCII) and values[n] and isinstance(values[n], str) for n in unknown):
            raise ConfigError(f"{path}: unknown setting: {', '.join(unknown)}")
        values = {name: value for name, value in values.items() if name in names}
    values |= {n: env[f"MEGAM_{n.upper()}"] for n in names if env.get(f"MEGAM_{n.upper()}")}
    for name, value in values.items():
        if not isinstance(value, str):
            raise ConfigError(f"{name} must be text")
    for name in ("library_dir", "db_path"):
        if name in values:
            values[name] = Path(values[name]).expanduser()
    if values.get("quality", "best") not in ("best", "small"):
        raise ConfigError("quality must be best or small")
    for name in ("auto_copy", "remove_sent", "favourites", "side_column", "playlists"):
        if values.get(name, "no") not in ("yes", "no"):
            raise ConfigError(f"{name} must be yes or no")
    return Config(**values)


def save(changes: Mapping[str, str], env: Mapping[str, str] = os.environ) -> None:
    """Keep these settings in the file, with the rest; an empty one is removed.

    Comments in the file are not kept.
    """
    path = Path(env.get("MEGAM_CONFIG") or DEFAULT_PATH).expanduser().resolve()  # a link stays one
    with _saving:
        values = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        values |= changes
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in values.items() if v]
        partial = path.with_suffix(".tmp")  # all of it or nothing: a broken file would stop the start
        partial.write_text("".join(lines), encoding="utf-8")
        os.replace(partial, path)
