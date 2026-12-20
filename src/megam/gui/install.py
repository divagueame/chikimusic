"""Make `ChikiMusic.app`, so the window opens from Spotlight. macOS only.

It starts this checkout with this Python: move the folder and it has to be made again.
"""

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from .app import HERE, NAME

IDENTIFIER = "local.megam.gui"


def _make_icon(target: Path) -> None:
    from AppKit import NSBitmapImageFileTypePNG, NSBitmapImageRep, NSImage

    image = NSImage.alloc().initWithContentsOfFile_(str(HERE / "logo.svg"))
    rep = NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
    png = target.with_suffix(".png")
    rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(
        str(png), True
    )
    iconset = target.with_suffix(".iconset")
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in ((1, ""), (2, "@2x")):
            out = iconset / f"icon_{size}x{size}{suffix}.png"
            pixels = str(size * scale)
            command = ["sips", "-s", "format", "png", "-z", pixels, pixels, png, "--out", out]
            subprocess.run(command, check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", target], check=True, capture_output=True)
    shutil.rmtree(iconset)
    png.unlink()


def install(folder: Path, icon=_make_icon) -> Path:
    app = folder / f"{NAME}.app"
    info = app / "Contents" / "Info.plist"
    if app.exists():
        if not info.is_file() or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != IDENTIFIER:
            raise FileExistsError(f"{app} is not ours, so it stays")
        shutil.rmtree(app)
    for part in ("MacOS", "Resources"):
        (app / "Contents" / part).mkdir(parents=True)
    info.write_bytes(
        plistlib.dumps(
            {
                "CFBundleName": NAME,
                "CFBundleIdentifier": IDENTIFIER,
                "CFBundleExecutable": "launcher",
                "CFBundleIconFile": "icon",
                "CFBundlePackageType": "APPL",
                "NSHighResolutionCapable": True,
            }
        )
    )
    launcher = app / "Contents" / "MacOS" / "launcher"
    # an app gets a bare PATH: hand it this one, or ffmpeg and uv are not found
    launcher.write_text(
        "#!/bin/sh\n"
        f"export PATH={shlex.quote(os.environ.get('PATH', ''))}\n"
        'mkdir -p "$HOME/Library/Logs"\n'
        f"exec {shlex.quote(sys.executable)} -m megam.cli gui"
        ' >> "$HOME/Library/Logs/ChikiMusic.log" 2>&1\n'
    )
    launcher.chmod(0o755)
    icon(app / "Contents" / "Resources" / "icon.icns")
    return app
