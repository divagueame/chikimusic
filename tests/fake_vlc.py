"""VLC iOS's WiFi sharing as seen on a real phone (docs/spikes.md, 6.0)."""

import re
import threading
import unicodedata
from email.parser import BytesParser
from email.policy import HTTP
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote

ROOT = "/var/mobile/Containers/Data/Application/F9C5149D-0000-4000-8000-000000000001/Documents/"


class FakeVlc:
    def __init__(self):
        self.root = ROOT  # iOS can give an updated app another folder
        self.files: dict[str, bytes] = {}  # names are stored decomposed, like iOS
        self.truncate_uploads = False
        self.lose_uploads = False
        self.reads = 0  # downloads of file content
        self.script = b"$.fileupload({url: 'upload.json'})"  # the page's main.js
        self.listing_lag = 0  # listings served before a new upload shows up
        self._late: list[list] = []
        phone = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _send(self, status, body=b"", headers=()):
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_GET(self):
                if self.path == "/main.js":
                    return self._send(200, phone.script)
                if self.path == "/libMediaVLC.xml":
                    body = phone.listing().encode()
                    phone.catch_up()
                    return self._send(200, body)
                name = unquote(self.path.removeprefix("/download/")).removeprefix(phone.root)
                if not self.path.startswith("/download/") or name not in phone.files:
                    return self._send(404)
                data = phone.files[name]
                if self.command == "GET":
                    phone.reads += 1
                if wanted := re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", "")):
                    start, end = map(int, wanted.groups())
                    return self._send(206, data[start : end + 1])
                self._send(200, data)

            do_HEAD = do_GET

            def do_POST(self):
                head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
                body = self.rfile.read(int(self.headers["Content-Length"]))
                for part in BytesParser(policy=HTTP).parsebytes(head + body).iter_parts():
                    raw = part.get_filename().encode("utf-8", "surrogateescape").decode()
                    if not phone.lose_uploads:
                        data = part.get_payload(decode=True)
                        phone.add(raw, data[:-1] if phone.truncate_uploads else data)
                self._send(200, b'"OK"')

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()

    def add(self, name: str, data: bytes) -> None:
        name = unicodedata.normalize("NFD", name)
        stem, dot, extension = name.rpartition(".")
        number = 0
        while name in self.files:  # never overwrites
            number += 1
            name = f"{stem}-{number}{dot}{extension}"
        self.files[name] = data
        if self.listing_lag:
            self._late.append([self.listing_lag, name])

    def catch_up(self) -> None:
        for entry in list(self._late):
            entry[0] -= 1
            if entry[0] <= 0:
                self._late.remove(entry)

    def listing(self) -> str:
        entries = ['<Media title="" thumb="" duration="" size="" pathfile="" pathSubtitle=""/>']
        unseen = {name for _, name in self._late}
        for name in self.files:
            if name in unseen:
                continue
            url = f"http://phone.local:80/download/{quote(self.root + name, safe='')}"
            entries.append(
                f'<Media title="{escape(quote(name))}" size="1 KB" pathfile="{url}"/>'
            )
        return '<?xml version="1.0"?><MediaContainer>' + "".join(entries) + "</MediaContainer>"

    def close(self):
        self._server.shutdown()
        self._server.server_close()
