# PyInstaller: built by build-mac.sh, which puts ffmpeg, deno and the icon in build/
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

version = tomllib.loads(Path(SPECPATH, "..", "pyproject.toml").read_text())["project"]["version"]

a = Analysis(
    ["main.py"],
    pathex=["../src"],
    binaries=[("build/bin/ffmpeg", "bin"), ("build/bin/deno", "bin")],
    datas=collect_data_files("megam") + collect_data_files("yt_dlp_ejs"),
    hiddenimports=collect_submodules("yt_dlp_ejs"),
    excludes=["textual", "megam.tui"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="ChikiMusic", console=False)
folder = COLLECT(exe, a.binaries, a.datas, name="ChikiMusic")
app = BUNDLE(
    folder,
    name="ChikiMusic.app",
    icon="build/icon.icns",
    bundle_identifier="com.chikimusic.app",
    version=version,
    info_plist={
        "CFBundleLocalizations": ["en", "es", "de", "fr", "it", "uk"],
        "NSLocalNetworkUsageDescription": "ChikiMusic copies your albums to your phone over Wi-Fi.",
        "NSHighResolutionCapable": True,
    },
)
