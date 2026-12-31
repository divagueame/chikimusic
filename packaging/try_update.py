"""Replace a built app with the one in its package, as an update does, in a temporary folder.

`python try_update.py APP PACKAGE`. "Closed" is a process that ends. On a build server the app
also has to open again; elsewhere it would open on your own music."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from megam.adapters import updater

built, package = (Path(a).resolve() for a in sys.argv[1:])
program = built / ("ChikiMusic.exe" if sys.platform == "win32" else "Contents/MacOS/ChikiMusic")
source = (Path(__file__).parents[1] / "src/megam/__init__.py").read_text(encoding="utf-8")
version = source.split('"')[-2]  # as built
assert subprocess.run([program, "--check", "9.9.9"]).returncode == 1, "takes itself for another version"

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    app = Path(folder).resolve() / built.name
    shutil.copytree(built, app, symlinks=True)
    old = app / ("_internal" if sys.platform == "win32" else "Contents") / "old"
    old.touch()

    def fetch(url, headers):
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        return 200, {"assets": [{"name": package.name, "digest": f"sha256:{digest}"}]}

    class Answer:
        headers = {"Content-Length": package.stat().st_size}

        def __enter__(self):
            self.file = package.open("rb")
            self.read = self.file.read
            return self

        def __exit__(self, *_):
            self.file.close()

    updater.prepare(version, app, fetch=fetch, open_url=lambda url, timeout: Answer())
    assert old.exists(), "changed too early"
    print("new version downloaded, unpacked and started:", version)
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    updater.swap(app, running.pid, reopen=bool(os.environ.get("CI")))
    running.wait()
    for _ in range(600):
        if not updater._stage(app).exists():
            break
        time.sleep(0.1)
    assert not updater._stage(app).exists() and not old.exists(), "not replaced"
    subprocess.run([app / program.relative_to(built), "--check", version], check=True, timeout=120)
    print("replaced, and it starts")
    if os.environ.get("CI"):
        windows = sys.platform == "win32"
        for _ in range(60):
            seen = subprocess.run(["tasklist"] if windows else ["ps", "-axo", "comm"], capture_output=True, text=True).stdout
            if "ChikiMusic.exe" in seen if windows else str(app) in seen:
                break
            time.sleep(0.5)
        else:
            raise SystemExit("it did not open again")
        print("and it opened again")
        subprocess.run(["taskkill", "/F", "/IM", "ChikiMusic.exe"] if windows else ["pkill", "-f", str(app)])
        time.sleep(2)
