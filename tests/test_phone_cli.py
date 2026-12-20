from megam.db.store import Store
from megam import cli
from megam.adapters.tags import write_tags
from megam.domain.models import Tags


def test_phone_commands(tmp_path, monkeypatch, capsys, vlc, make_audio):
    (tmp_path / "c.toml").write_text(
        f'db_path = "{tmp_path.as_posix()}/m.db"\nlibrary_dir = "{tmp_path.as_posix()}/music"\nphone_host = "{vlc.host}"\n'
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


def test_upload_all_sends_every_album_on_the_mac(tmp_path, monkeypatch, make_audio, vlc):
    from megam.usecases.library import scan

    monkeypatch.setenv("MEGAM_DB_PATH", str(tmp_path / "m.db"))
    monkeypatch.setenv("MEGAM_LIBRARY_DIR", str(tmp_path / "music"))
    monkeypatch.setenv("MEGAM_PHONE_HOST", vlc.host)
    for name in ("B", "C"):
        write_tags(make_audio(f"music/A/{name}/01 - One.m4a"), Tags("A", name, "One", 1, 1))
    with Store(tmp_path / "m.db") as store:
        scan(store, tmp_path / "music")
    assert cli.main(["phone", "upload"]) == 2
    assert cli.main(["phone", "upload", "--all", "--apply"]) == 0
    assert len(vlc.files) == 2
    assert not list((tmp_path / "music").rglob("*.m4a"))
