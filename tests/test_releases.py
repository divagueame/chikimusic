import runpy
import tomllib
from pathlib import Path

import pytest

from megam import __version__
from megam.adapters import releases
from megam.adapters.musicbrainz import MetadataError


def release(*names, version="0.2.0"):
    return {"tag_name": f"v{version}", "prerelease": False, "assets": [{"name": n} for n in names]}


def github(*found):
    return lambda url, headers: (200, list(found))


@pytest.mark.parametrize(("platform", "mine", "other"), [
    ("darwin", "ChikiMusic-mac-arm64.dmg", "ChikiMusic-windows-x64.zip"),
    ("win32", "ChikiMusic-windows-x64.zip", "ChikiMusic-mac-arm64.dmg"),
])
def test_the_newest_release_with_the_app_for_this_computer_counts(monkeypatch, platform, mine, other):
    monkeypatch.setattr("sys.platform", platform)
    old, new = release(other, mine, version="0.2.9"), release(other, mine, version="0.2.10")
    assert releases.latest(github(old, new)) == "0.2.10"
    # GitHub can be short of Macs for hours: until then, the one before
    assert releases.latest(github(release(other, version="0.3.0"), new, old)) == "0.2.10"
    assert releases.latest(github(new | {"prerelease": True}, old)) == "0.2.9"
    with pytest.raises(MetadataError):
        releases.latest(github(release(other)))


@pytest.mark.parametrize("answer", [(404, {}), (200, []), (200, [{"tag_name": "nightly"}])])
def test_no_usable_release_is_an_error(answer):
    with pytest.raises(MetadataError):
        releases.latest(lambda url, headers: answer)


def test_versions_are_compared_as_numbers():
    assert releases.newer("0.1.10", "0.1.9")
    assert not releases.newer("0.1.1", "0.1.1")
    assert not releases.newer("0.1.0", "0.1.1")
    assert not releases.newer("", "0.1.1")


def test_from_the_source_no_release_is_newer():
    assert not releases.newer("99.0.0", __version__)


next_version = runpy.run_path(str(Path(__file__).parents[1] / "packaging" / "next_version.py"))["next_version"]


@pytest.mark.parametrize(("subjects", "number"), [
    (["fix: a", "test: b"], "0.1.10"),
    (["fix: a", "feat(gui): b"], "0.2.0"),
    (["fix!: a"], "0.2.0"),
    (["test: a", "ci: b", "docs: c", "fixing things", "Merge pull request #1"], ""),
    ([], ""),
])
def test_the_commits_decide_the_next_version(subjects, number):
    assert next_version("v0.1.9", subjects)[0] == number


def test_the_notes_say_what_is_new_and_what_is_fixed():
    notes = next_version("v0.1.9", ["fix: `$(x)` no longer hangs", "feat: hearts", "ci: quiet"])[1]
    assert notes.startswith("## New\n- Hearts\n\n## Fixed\n- `$(x)` no longer hangs\n\n")
    assert "quiet" not in notes


def test_the_app_knows_the_version_it_is_built_as():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == project["project"]["version"]
