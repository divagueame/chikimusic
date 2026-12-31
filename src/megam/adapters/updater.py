"""Puts a newer ChikiMusic in the place of the packaged one that is running.

`prepare` downloads and tries the new one without touching the old; `swap` leaves a small script
behind that waits for this process to end, changes one for the other and opens it."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from . import releases
from .musicbrainz import MetadataError, http_json

WINDOWS_PARTS = ("ChikiMusic.exe", "_internal")  # all of ours in that folder; the rest is the user's
_QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_MAC = r"""
pid=$1 app=$2 stage=$3 reopen=$4 n=0
while kill -0 "$pid" 2>/dev/null; do
  n=$((n + 1)); [ $n -gt 300 ] && exit 1
  sleep 0.2
done
if mv "$app" "$stage/old.app"; then
  mv "$stage/new.app" "$app" || mv "$stage/old.app" "$app"
fi
[ "$reopen" = yes ] && open "$app"
[ -d "$app" ] && rm -rf "$stage"
"""

_WINDOWS = r"""
param([int]$ProcessId, [string]$App, [string]$Stage, [string]$Reopen)
$ErrorActionPreference = "Stop"
Set-Location $env:TEMP
Wait-Process -Id $ProcessId -Timeout 60 -ErrorAction SilentlyContinue
if (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) { exit 1 }
function Move-Patiently($from, $to) {  # an antivirus may still be reading it
  for ($n = 1; ; $n++) {
    try { Move-Item -LiteralPath $from -Destination $to; return }
    catch { if ($n -ge 30) { throw }; Start-Sleep 1 }
  }
}
$parts = "ChikiMusic.exe", "_internal"
$moved = @()
New-Item -ItemType Directory -Force "$Stage\old" | Out-Null
try {
  foreach ($part in $parts) { Move-Patiently "$App\$part" "$Stage\old\$part"; $moved += $part }
  foreach ($part in $parts) { Move-Patiently "$Stage\new\$part" "$App\$part" }
} catch {
  foreach ($part in $moved) {
    if (Test-Path -LiteralPath "$App\$part") { Move-Patiently "$App\$part" "$Stage\new\$part" }
    Move-Patiently "$Stage\old\$part" "$App\$part"
  }
}
if ($Reopen -eq "yes") { Start-Process -FilePath "$App\ChikiMusic.exe" }
Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
"""


def place() -> Path | None:
    """The app to replace: the .app, or on Windows its folder. None when it is not ours to change."""
    if not getattr(sys, "frozen", False):
        return None  # run from the source
    program = Path(sys.executable).resolve()
    if sys.platform == "win32":
        app, room = program.parent, program.parent
        ours = program.name == WINDOWS_PARTS[0] and (app / WINDOWS_PARTS[1]).is_dir()
    else:
        app, room = program.parents[2], program.parents[3]
        # opened from the disk image, or from where macOS puts an app it does not trust yet
        ours = app.suffix == ".app" and not {"Volumes", "AppTranslocation"} & set(app.parts)
    return app if ours and _writable(room) else None


def _writable(folder: Path) -> bool:
    try:
        with tempfile.TemporaryFile(dir=folder):  # `os.access` does not know Windows' rules
            return True
    except OSError:
        return False


def _stage(app: Path) -> Path:
    """On the same disk, so that the swap is only a change of names."""
    return app / ".update" if sys.platform == "win32" else app.parent / ".ChikiMusic-update"


def prepare(version: str, app: Path, tell=lambda done, total: None, fetch=http_json, open_url=urllib.request.urlopen) -> None:
    """Download that release beside `app`, and see that it is whole and starts."""
    name, digest = releases.asset(version, fetch)
    stage = _stage(app)
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    try:
        package, seen = stage / name, hashlib.sha256()
        with open_url(releases.download(version, name), timeout=30) as answer, package.open("wb") as file:
            total = int(answer.headers.get("Content-Length") or 0)
            while part := answer.read(1024 * 1024):
                file.write(part)
                seen.update(part)
                tell(file.tell(), total)
        if seen.hexdigest() != digest:
            raise MetadataError("the download is damaged")
        new = _unpack(package, stage)
        package.unlink()
        subprocess.run([new, "--check", version], check=True, capture_output=True, timeout=120, env=_clean(), creationflags=_QUIET)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def _unpack(package: Path, stage: Path) -> Path:
    """The program inside `package`, now in `stage`."""
    if sys.platform == "win32":
        with zipfile.ZipFile(package) as zipped:
            zipped.extractall(stage)
        (stage / "ChikiMusic").rename(stage / "new")
        return stage / "new" / WINDOWS_PARTS[0]
    disk = stage / "disk"
    subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", "-mountpoint", disk, package], check=True)
    try:
        subprocess.run(["ditto", disk / "ChikiMusic.app", stage / "new.app"], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", "-force", disk], check=False)
    return stage / "new.app/Contents/MacOS/ChikiMusic"


def _clean() -> dict:
    """The packaged app tells its children about its own files; the new one has others."""
    return os.environ | {"PYINSTALLER_RESET_ENVIRONMENT": "1"}


def swap(app: Path, pid: int | None = None, reopen: bool = True) -> None:
    """Once the process `pid` (this one) has ended, change `app` for what `prepare` left."""
    stage, wait_for = _stage(app), str(pid or os.getpid())
    if sys.platform == "win32":
        script = Path(tempfile.gettempdir()) / "ChikiMusic-update.ps1"
        script.write_text(_WINDOWS, encoding="utf-8")
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
    else:
        command = ["/bin/sh", "-c", _MAC, "sh"]
    subprocess.Popen(
        [*command, wait_for, app, stage, "yes" if reopen else "no"], env=_clean(), start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_QUIET,
    )
