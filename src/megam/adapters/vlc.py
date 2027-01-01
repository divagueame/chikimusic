"""VLC for iOS over its WiFi sharing. It can list, download and upload, not delete."""

import html
import io
import re
import unicodedata
import urllib.request
import uuid
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote, unquote

from megam.domain.models import RemoteFile

_MEDIA = re.compile(r"<Media\s[^>]*>", re.IGNORECASE)
_PATH = re.compile(r'pathfile="([^"]*)"', re.IGNORECASE)
BLOCK = 64 * 1024
_FAILS = (OSError, HTTPException, ValueError)  # no answer, one cut short, or an address that cannot be one


class DeviceError(Exception):
    pass


class Vlc:
    def __init__(self, host: str):
        # VLC shows the address as http://name.local, and that is what gets pasted
        self._host = re.sub("^https?://", "", host.strip(), flags=re.IGNORECASE).rstrip("/")

    def _request(self, path: str, timeout: float = 60, **options):
        try:
            request = urllib.request.Request(f"http://{self._host}{path}", **options)
            return urllib.request.urlopen(request, timeout=timeout)
        except _FAILS as error:
            raise self._gone(error) from error

    def _gone(self, error: Exception) -> DeviceError:
        return DeviceError(f"phone at {self._host}: {error}. Is VLC open with WiFi sharing on?")

    def _file_url(self, file: RemoteFile) -> str:
        return f"/download/{quote(file.path, safe='')}"

    def is_online(self) -> bool:
        # any device can hold that address. main.js is VLC's upload script, and small:
        # its home page and listing are megabytes, too heavy to ask for this often
        try:
            with self._request("/main.js", timeout=2) as response:
                return b"upload.json" in response.read(BLOCK)
        except (DeviceError, *_FAILS):
            return False

    def list_files(self) -> list[RemoteFile]:
        try:
            with self._request("/libMediaVLC.xml") as response:
                listing = response.read().decode("utf-8", errors="replace")
        except _FAILS as error:
            raise self._gone(error) from error
        files = []
        for tag in _MEDIA.findall(listing):
            found = _PATH.search(tag)
            if not found or "/download/" not in found[1]:
                continue
            path = unquote(html.unescape(found[1]).split("/download/", 1)[1])
            name = unicodedata.normalize("NFC", path.rsplit("/", 1)[-1])
            files.append(RemoteFile(name, path))
        return files

    def size(self, file: RemoteFile) -> int | None:
        with self._request(self._file_url(file), method="HEAD") as response:
            length = response.headers.get("Content-Length")
        return int(length) if length and length.isdigit() else None

    def open(self, file: RemoteFile) -> "RemoteReader":
        size = self.size(file)
        if size is None:
            raise DeviceError(f"the phone does not say how long {file.name} is")
        return RemoteReader(self, file, size)

    def upload(self, local: Path, name: str) -> None:
        boundary = uuid.uuid4().hex
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        body = head + local.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        kind = f"multipart/form-data; boundary={boundary}"
        with self._request("/upload.json", 600, data=body, headers={"Content-Type": kind}):
            pass

    def delete(self, file: RemoteFile) -> None:
        raise DeviceError(f"VLC cannot delete over WiFi: remove {file.name} in the VLC app")


class RemoteReader(io.RawIOBase):
    """A seekable file on the phone, fetched in ranges as it is read."""

    def __init__(self, phone: Vlc, file: RemoteFile, size: int):
        self._phone, self._url, self._size = phone, phone._file_url(file), size
        self.name = file.name
        self._at = 0
        self._blocks: dict[int, bytes] = {}

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._at

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._at, io.SEEK_END: self._size}[whence]
        if base + offset < 0:
            raise OSError("seek before the start")
        self._at = base + offset
        return self._at

    def _fetch(self, start: int, end: int) -> bytes:
        headers = {"Range": f"bytes={start}-{end - 1}"}
        try:
            with self._phone._request(self._url, headers=headers) as response:
                return response.read()
        except _FAILS as error:
            raise DeviceError(f"reading {self.name}: {error}") from error

    def read(self, size=-1):
        end = self._size if size is None or size < 0 else min(self._size, self._at + size)
        if end <= self._at:
            return b""
        if end - self._at > 4 * BLOCK:  # a whole download: one request
            data = self._fetch(self._at, end)
        else:
            parts = []
            for number in range(self._at // BLOCK, (end - 1) // BLOCK + 1):
                if number not in self._blocks:
                    stop = min(self._size, (number + 1) * BLOCK)
                    self._blocks[number] = self._fetch(number * BLOCK, stop)
                parts.append(self._blocks[number])
            skip = self._at % BLOCK
            data = b"".join(parts)[skip : skip + end - self._at]
        self._at += len(data)
        return data
