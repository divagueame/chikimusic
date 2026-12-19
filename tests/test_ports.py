from megam.domain.models import Album, Artist, SourceTrack
from megam.domain.ports import AudioSource, CoverProvider, Device, MetadataProvider

from tests.fakes import FakeCover, FakeDevice, FakeMetadata, FakeSource


def test_fakes_satisfy_the_interfaces():
    assert isinstance(FakeMetadata(), MetadataProvider)
    assert isinstance(FakeSource(), AudioSource)
    assert isinstance(FakeCover(), CoverProvider)
    assert isinstance(FakeDevice(), Device)


def test_device_round_trip(tmp_path):
    local = tmp_path / "a.m4a"
    local.write_bytes(b"audio")
    device = FakeDevice()
    device.upload(local, "A - B - 01 - C.m4a")
    (remote,) = device.list_files()
    assert device.size(remote) == 5
    with device.open(remote) as stream:
        assert stream.read() == b"audio"
    device.delete(remote)
    assert device.list_files() == []


def test_source_download(tmp_path):
    result = FakeSource().download(SourceTrack("u", "t"), tmp_path, lambda: False)
    assert result.path.parent == tmp_path and result.path.exists()


def test_models_are_values():
    assert Album(Artist("A"), "B") == Album(Artist("A"), "B")
