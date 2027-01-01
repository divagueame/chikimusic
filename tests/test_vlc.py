import socket
import threading

import pytest

from megam.adapters.tags import read_remote, write_tags
from megam.adapters.vlc import DeviceError, Vlc
from megam.domain.models import Tags
from megam.domain.ports import Device


def test_status_list_size_and_tags(vlc, make_audio):
    path = make_audio("a.m4a")
    write_tags(path, Tags("A", "B", "Té", 1, 1))
    vlc.add("Té & more.m4a", path.read_bytes())
    phone = Vlc(vlc.host)
    assert isinstance(phone, Device) and phone.is_online()
    (file,) = phone.list_files()  # the empty entry is skipped
    assert file.name == "Té & more.m4a" and file.name != list(vlc.files)[0]  # composed
    assert phone.size(file) == path.stat().st_size
    tags, codec, _ = read_remote(phone.open(file))
    assert tags == Tags("A", "B", "Té", 1, 1) and codec == "aac"


def test_upload_keeps_the_name_and_never_overwrites(vlc, tmp_path):
    local = tmp_path / "x"
    local.write_bytes(b"12345")
    phone = Vlc(vlc.host)
    phone.upload(local, "Ü 1.mp3")
    phone.upload(local, "Ü 1.mp3")
    assert sorted(f.name for f in phone.list_files()) == ["Ü 1-1.mp3", "Ü 1.mp3"]
    with phone.open(phone.list_files()[0]) as stream:
        assert stream.read() == b"12345"


def test_deleting_is_not_possible(vlc):
    vlc.add("a.mp3", b"x")
    phone = Vlc(vlc.host)
    with pytest.raises(DeviceError, match="VLC app"):
        phone.delete(phone.list_files()[0])


def test_unreachable():
    phone = Vlc("127.0.0.1:1")
    assert not phone.is_online()
    with pytest.raises(DeviceError, match="VLC"):
        phone.list_files()


def test_another_device_on_that_address_is_not_the_phone(vlc):
    vlc.script = b"a router's admin page"
    assert not Vlc(vlc.host).is_online()


def test_a_mistyped_address_is_not_the_phone():
    assert not Vlc("phone.local:eighty").is_online()


def test_the_address_can_be_pasted_as_vlc_shows_it(vlc):
    assert Vlc(f"http://{vlc.host}/").is_online()
    assert Vlc(f"HTTP://{vlc.host}").is_online() and Vlc(f"https://{vlc.host}/").is_online()  # typed by hand
    assert Vlc(f" http://{vlc.host} ").list_files() == Vlc(vlc.host).list_files()


@pytest.mark.parametrize("answer", [b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n<Media x", b"garbage\r\n\r\n"])
def test_a_phone_that_goes_away_halfway_is_said_in_plain_words(answer):
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve():
            connection, _ = server.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(answer)

        threading.Thread(target=serve, daemon=True).start()
        with pytest.raises(DeviceError, match="Is VLC open"):
            Vlc(f"127.0.0.1:{server.getsockname()[1]}").list_files()


@pytest.mark.parametrize("host", ["my phone.local", "phone.local:eighty", "[::1", "Ana’s-iPhone.local"])
def test_an_address_that_cannot_be_one_is_said_in_plain_words(host):
    assert not Vlc(host).is_online()
    with pytest.raises(DeviceError, match="Is VLC open"):
        Vlc(host).list_files()
