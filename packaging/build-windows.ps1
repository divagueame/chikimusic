# ChikiMusic for Windows: a folder with ChikiMusic.exe, zipped to hand out. Needs uv.
$ErrorActionPreference = "Stop"
function Check { if ($LASTEXITCODE) { exit $LASTEXITCODE } }
Set-Location $PSScriptRoot
$env:UV_PROJECT_ENVIRONMENT = "$PWD\.venv"  # apart from the one you work with
uv sync -q --group package --managed-python; Check

Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force build\bin | Out-Null
Copy-Item (.venv\Scripts\python -c "import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())") build\bin\ffmpeg.exe; Check
Copy-Item (.venv\Scripts\python -c "import deno; print(deno.find_deno_bin())") build\bin\deno.exe; Check
.venv\Scripts\pyinstaller --noconfirm --log-level WARN --workpath build\work --distpath dist megam.spec; Check

Compress-Archive -Path dist\ChikiMusic -DestinationPath dist\ChikiMusic-windows-x64.zip
