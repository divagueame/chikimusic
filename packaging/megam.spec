# PyInstaller: built by build-mac.sh or build-windows.ps1, which put ffmpeg and deno in build/bin
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

version = re.search(r'__version__ = "([^"]+)"', Path(SPECPATH, "../src/megam/__init__.py").read_text())[1]

windows = sys.platform == "win32"
exe_suffix = ".exe" if windows else ""

a = Analysis(
    ["main.py"],
    pathex=["../src"],
    binaries=[(f"build/bin/{tool}{exe_suffix}", "bin") for tool in ("ffmpeg", "deno")],
    datas=collect_data_files("megam") + collect_data_files("yt_dlp_ejs"),
    hiddenimports=collect_submodules("yt_dlp_ejs"),
    excludes=["textual", "megam.tui"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="ChikiMusic", console=False,
          icon="icon.ico" if windows else None)
folder = COLLECT(exe, a.binaries, a.datas, name="ChikiMusic")
if sys.platform == "darwin":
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
