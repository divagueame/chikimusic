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

# Only one of these may work on a stage, which holds the only copy of an app while names change.
_MAC = r"""
pid=$1 app=$2 stage=$3 reopen=$4 n=0
mkdir "$stage/claimed" || exit 1
while kill -0 "$pid" 2>/dev/null; do
  n=$((n + 1)); [ $n -gt 300 ] && exit 1
  sleep 0.2
done
if mv "$app" "$stage/old.app"; then
  mv "$stage/new.app" "$app" || mv "$stage/old.app" "$app"
fi
[ -d "$app" ] || exit 1
[ "$reopen" = yes ] && open "$app"
rm -rf "$stage"
"""

# Values come in the environment: no quoting, and no script file for a policy to refuse.
_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$app = $env:CHIKI_APP; $stage = $env:CHIKI_STAGE; $id = [int]$env:CHIKI_PID
$parts = 'ChikiMusic.exe', '_internal'
[IO.File]::Open([IO.Path]::Combine($stage, 'claimed'), 'CreateNew').Close()
Wait-Process -Id $id -Timeout 60 -ErrorAction SilentlyContinue
if (Get-Process -Id $id -ErrorAction SilentlyContinue) { exit 1 }
function Move-Part($from, $to, $part) {
  for ($n = 1; ; $n++) {
    try { [IO.Directory]::Move([IO.Path]::Combine($from, $part), [IO.Path]::Combine($to, $part)); return }
    catch { if ($n -ge 20) { throw }; Start-Sleep 1 }  # an antivirus may still be reading it
  }
}
function Test-Part($folder, $part) {
  $path = [IO.Path]::Combine($folder, $part)
  [IO.File]::Exists($path) -or [IO.Directory]::Exists($path)
}
$old = [IO.Path]::Combine($stage, 'old'); $new = [IO.Path]::Combine($stage, 'new'); $bad = [IO.Path]::Combine($stage, 'bad')
[void][IO.Directory]::CreateDirectory($old); [void][IO.Directory]::CreateDirectory($bad)
try {
  foreach ($part in $parts) { if (-not (Test-Part $new $part)) { throw "no new $part" } }
  foreach ($part in $parts) { Move-Part $app $old $part }
  foreach ($part in $parts) { Move-Part $new $app $part }
} catch {
  Write-Output "$_"
  foreach ($part in $parts) {
    if (-not (Test-Part $old $part)) { continue }
    try {
      if (Test-Part $app $part) { Move-Part $app $bad $part }
      Move-Part $old $app $part
    } catch { Write-Output "$_" }
  }
}
foreach ($part in $parts) { if (-not (Test-Part $app $part)) { exit 1 } }
if ($env:CHIKI_REOPEN -eq 'yes') { [void][Diagnostics.Process]::Start([IO.Path]::Combine($app, 'ChikiMusic.exe')) }
Start-Sleep 1
[IO.Directory]::Delete($stage, $true)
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
    stage, wait_for, again = _stage(app), str(pid or os.getpid()), "yes" if reopen else "no"
    env = _clean()
    if sys.platform == "win32":
        env |= {"CHIKI_APP": str(app), "CHIKI_STAGE": str(stage), "CHIKI_PID": wait_for, "CHIKI_REOPEN": again}
        command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS]
    else:
        command = ["/bin/sh", "-c", _MAC, "sh", wait_for, app, stage, again]
    with (Path(tempfile.gettempdir()) / "ChikiMusic-update.log").open("w") as said:
        subprocess.Popen(command, env=env, cwd=tempfile.gettempdir(), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=said, stderr=said, creationflags=_QUIET)
