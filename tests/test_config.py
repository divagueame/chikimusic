from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from megam.config import ConfigError, load, save


def write(tmp_path, text):
    path = tmp_path / "c.toml"
    path.write_text(text)
    return path


def test_defaults_without_a_file(tmp_path):
    config = load({"MEGAM_CONFIG": str(tmp_path / "none.toml")}, must_exist=False)
    assert config.library_dir == Path.home() / "Music" / "megam"
    assert config.phone_host is None


def test_file_values_and_env_override(tmp_path):
    path = write(tmp_path, 'library_dir = "~/x"\nphone_host = "a"\n')
    config = load({"MEGAM_CONFIG": str(path), "MEGAM_PHONE_HOST": "b"})
    assert config.library_dir == Path.home() / "x"
    assert config.phone_host == "b"


def test_missing_setting_names_it(tmp_path):
    config = load({"MEGAM_CONFIG": str(write(tmp_path, ""))})
    with pytest.raises(ConfigError, match="phone_host.*MEGAM_PHONE_HOST"):
        config.require("phone_host")


@pytest.mark.parametrize(
    "text, message",
    [
        ("phone = 'x'", "unknown setting: phone"),
        ("phone_host = 3", "phone_host must be text"),
        ("phone_host =", "c.toml"),
    ],
)
def test_bad_file(tmp_path, text, message):
    with pytest.raises(ConfigError, match=message):
        load({"MEGAM_CONFIG": str(write(tmp_path, text))})


def test_explicit_path_must_exist(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load({"MEGAM_CONFIG": str(tmp_path / "none.toml")})


def test_quality_is_best_or_small(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('quality = "small"\n')
    assert load({"MEGAM_CONFIG": str(path)}).quality == "small"
    with pytest.raises(ConfigError, match="best or small"):
        load({"MEGAM_CONFIG": str(path), "MEGAM_QUALITY": "tiny"})


def test_settings_survive_a_save_that_fails_half_way(tmp_path, monkeypatch):
    env = {"MEGAM_CONFIG": str(tmp_path / "config.toml")}
    save({"phone_host": "phone.local"}, env)
    write = Path.write_text

    def full_disk(self, text, **options):
        write(self, text[: len(text) // 2], **options)
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", full_disk)
    with pytest.raises(OSError):
        save({"theme": "ocean"}, env)
    assert load(env).phone_host == "phone.local"


def test_settings_saved_at_the_same_time_are_all_kept(tmp_path):
    env = {"MEGAM_CONFIG": str(tmp_path / "config.toml")}
    names = ["contact", "accent", "accent2", "blur", "veil", "theme"]
    with ThreadPoolExecutor(6) as pool:
        for n in range(20):
            list(pool.map(lambda name: save({name: str(n)}, env), names))
            assert {getattr(load(env), name) for name in names} == {str(n)}


def test_a_setting_of_a_newer_version_does_not_keep_the_window_from_opening(tmp_path):
    env = {"MEGAM_CONFIG": str(tmp_path / "c.toml")}
    (tmp_path / "c.toml").write_text('quality = "small"\nfrom_the_future = "yes"\n')
    assert load(env, must_exist=False).quality == "small"
    save({"quality": "best"}, env)
    assert "from_the_future" in (tmp_path / "c.toml").read_text()  # kept for that version
    with pytest.raises(ConfigError, match="from_the_future"):  # on the command line it is a typo
        load(env)


@pytest.mark.parametrize("line", ["new = 2026-01-01", "new = false", "[new]\na = 1", '"a b" = "x"'])
def test_a_setting_that_could_not_be_kept_is_not_passed_over(tmp_path, line):
    (tmp_path / "c.toml").write_text(line)
    with pytest.raises(ConfigError, match="unknown"):
        load({"MEGAM_CONFIG": str(tmp_path / "c.toml")}, must_exist=False)
