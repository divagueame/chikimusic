"""In-memory stand-ins for the interfaces in megam.domain.ports."""

from io import BytesIO

from megam.domain.models import Candidate, Downloaded, RemoteFile


class FakeMetadata:
    def __init__(self, artists=(), albums=(), tracks=(), related=None, popular=()):
        self._artists, self._albums, self._tracks = list(artists), list(albums), list(tracks)
        self._related, self._popular = related or {}, list(popular)

    def related(self, artist):
        return self._related.get(artist.name, [])

    def popular(self):
        return self._popular

    def search_artists(self, query):
        return list(self._artists)

    def artists_of_album(self, text):
        return []

    def albums(self, artist):
        return list(self._albums)

    def tracks(self, album):
        return list(self._tracks)


class FakeSource:
    def __init__(self, candidates=()):
        self.candidates: list[Candidate] = list(candidates)

    def search_playlists(self, query, limit=20):
        return self.candidates[:limit]

    def with_tracks(self, candidate):
        return candidate

    def search_videos(self, query, limit=8):
        return getattr(self, "videos", [])[:limit]

    def download(self, track, folder, cancelled):
        if cancelled():
            raise InterruptedError("cancelled")
        path = folder / f"{len(list(folder.iterdir()))}.m4a"
        path.write_bytes(b"audio")
        return Downloaded(path, track.url, "aac", 128)


class FakeCover:
    def __init__(self, data=None):
        self.data = data

    def cover(self, album, source_url=None):
        return self.data


class FakeDevice:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.online = True

    def is_online(self):
        return self.online

    def list_files(self):
        return [RemoteFile(name, name) for name in self.files]

    def open(self, file):
        return BytesIO(self.files[file.path])

    def size(self, file):
        return len(self.files[file.path])

    def upload(self, local, name):
        self.files[name] = local.read_bytes()

    def delete(self, file):
        del self.files[file.path]
