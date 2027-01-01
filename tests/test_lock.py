import re
import tomllib
from importlib.metadata import requires
from pathlib import Path


def test_the_solver_in_the_apps_is_one_this_yt_dlp_accepts():
    """yt-dlp refuses a yt-dlp-ejs of another major.minor, and the two are updated by themselves."""
    lock = tomllib.loads((Path(__file__).parents[1] / "uv.lock").read_text(encoding="utf-8"))
    locked = next(p["version"] for p in lock["package"] if p["name"] == "yt-dlp-ejs")
    wanted = next(m[1] for r in requires("yt-dlp") if (m := re.match(r"yt-dlp-ejs==([\d.]+)", r)))
    assert locked.split(".")[:2] == wanted.split(".")[:2]
