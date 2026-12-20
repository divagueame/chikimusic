#!/bin/sh
# ChikiMusic.app and a .dmg to hand out, for this Mac's kind of processor.
set -eu
cd "$(dirname "$0")"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"  # apart from the one you work with
# uv's own Python runs on older macOS; Homebrew's only on this one or newer
uv sync -q --group package --managed-python

rm -rf build dist
mkdir -p build/bin
cp "$(.venv/bin/python -c 'import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())')" build/bin/ffmpeg
cp "$(.venv/bin/python -c 'import deno; print(deno.find_deno_bin())')" build/bin/deno
.venv/bin/python icon.py build/icon.icns
.venv/bin/pyinstaller --noconfirm --log-level WARN --workpath build/work --distpath dist megam.spec

mkdir build/dmg
ditto "dist/ChikiMusic.app" "build/dmg/ChikiMusic.app"
ln -s /Applications build/dmg/Applications
hdiutil create -quiet -volname "ChikiMusic" -srcfolder build/dmg -format UDZO \
  "dist/ChikiMusic-mac-$(uname -m).dmg"
ls -lh dist/*.dmg
