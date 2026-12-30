import tomllib
from pathlib import Path

import pytest

from megam import __version__
from megam.adapters import releases
from megam.adapters.musicbrainz import MetadataError


def test_the_newest_release_is_read_from_its_tag():
    assert releases.latest(lambda url, headers: (200, {"tag_name": "v0.2.0"})) == "0.2.0"


@pytest.mark.parametrize("answer", [(404, {}), (200, {}), (200, {"tag_name": "nightly"})])
def test_no_usable_release_is_an_error(answer):
    with pytest.raises(MetadataError):
        releases.latest(lambda url, headers: answer)


def test_versions_are_compared_as_numbers():
    assert releases.newer("0.1.10", "0.1.9")
    assert not releases.newer("0.1.1", "0.1.1")
    assert not releases.newer("0.1.0", "0.1.1")
    assert not releases.newer("", "0.1.1")


def test_the_app_knows_the_version_it_is_built_as():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == project["project"]["version"]
