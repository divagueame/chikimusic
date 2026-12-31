"""What the commits since the last release make of the next one: its number, and notes for GitHub.

`python next_version.py NOTES` prints the number and writes the notes to that file;
nothing is printed when no commit is a `feat` or a `fix`.
"""

import re
import subprocess
import sys
from pathlib import Path

_KIND = re.compile(r"(feat|fix|perf)(?:\([^)]*\))?(!?): (.+)")
_FOOT = "The apps are not signed, so the first time you open one your computer asks you to confirm."


def next_version(last: str, subjects: list[str]) -> tuple[str, str]:
    """("0.2.0", notes) after `last`, like "v0.1.9"; ("", "") when there is nothing to release."""
    found = [m.groups() for s in subjects if (m := _KIND.fullmatch(s))]
    if not found:
        return "", ""
    major, minor, patch = map(int, last.removeprefix("v").split("."))
    bigger = any(kind == "feat" or breaking for kind, breaking, _ in found)
    number = f"{major}.{minor + 1}.0" if bigger else f"{major}.{minor}.{patch + 1}"
    parts = []
    for title, kinds in (("New", ("feat",)), ("Fixed", ("fix", "perf"))):
        if lines := [f"- {text[0].upper()}{text[1:]}" for kind, _, text in found if kind in kinds]:
            parts.append(f"## {title}\n" + "\n".join(lines))
    return number, "\n\n".join([*parts, _FOOT]) + "\n"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, encoding="utf-8").stdout.strip()


if __name__ == "__main__":
    tag = _git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*")
    version, notes = next_version(tag, _git("log", "--no-merges", "--format=%s", f"{tag}..HEAD").splitlines())
    if version:
        Path(sys.argv[1]).write_text(notes, encoding="utf-8")
        print(version)
