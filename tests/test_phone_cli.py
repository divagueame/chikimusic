from megam import cli
from megam.adapters.tags import write_tags
from megam.domain.models import Tags


def test_phone_commands(tmp_path, monkeypatch, capsys, vlc, make_audio):
    (tmp_path / "c.toml").write_text(
        f'db_path = "{tmp_path}/m.db"\nlibrary_dir = "{tmp_path}/music"\nphone_host = "{vlc.host}"\n'
    )
    monkeypatch.setenv("MEGAM_CONFIG", str(tmp_path / "c.toml"))
    path = make_audio("one.m4a")
    write_tags(path, Tags("A", "B", "One", 1))
    vlc.add("one.m4a", path.read_bytes())

    def run(*argv):
        code = cli.main(["phone", *argv])
        return code, capsys.readouterr().out

    assert "connected" in run("status")[1]
    assert "1 new" in run("sync")[1]
    assert run("export", str(tmp_path / "list.txt"))[0] == 0
    assert (tmp_path / "list.txt").read_text() == "A - B\n"
    assert "--apply" in run("download", "A")[1] and not (tmp_path / "music").exists()
    assert "copied 1" in run("download", "A", "B", "--apply")[1]
    assert "no copies" in run("duplicates")[1]
    assert "already on the phone: one.m4a" in run("upload", "A")[1]

    vlc.close()
    assert cli.main(["phone", "sync"]) == 1
    assert "WiFi sharing" in capsys.readouterr().err
