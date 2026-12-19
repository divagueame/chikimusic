import pytest

from megam.cli import main


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out.startswith("megam ")


def test_config_shows_settings(tmp_path, monkeypatch, capsys):
    path = tmp_path / "c.toml"
    path.write_text('phone_host = "phone.local"\n')
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    assert main(["config"]) == 0
    assert "phone_host = phone.local" in capsys.readouterr().out


def test_bad_config_is_a_clear_error(tmp_path, monkeypatch, capsys):
    path = tmp_path / "c.toml"
    path.write_text('phone = "x"\n')
    monkeypatch.setenv("MEGAM_CONFIG", str(path))
    assert main(["config"]) == 2
    assert "unknown setting: phone" in capsys.readouterr().err
