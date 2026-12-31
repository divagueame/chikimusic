"""Sound through the window itself, where there is no `afplay`.

It offers what `Api` asks of the Mac's process: `kill`, `send_signal` and `poll`.
"""

import base64
import json
from pathlib import Path

from .api import signal_of

TYPES = {".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".opus": "audio/ogg", ".ogg": "audio/ogg", ".webm": "audio/webm",
         ".flac": "audio/flac"}


class PagePlayer:
    def __init__(self, window, path: Path, start: float = 0, volume: float = 1):
        self._window, self.at = window, None  # seconds into the song, as the page said last
        # the song travels inside the script: the page has no access to the disk, and nothing is served
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        source = f"data:{TYPES.get(path.suffix.lower(), 'audio/mp4')};base64,{data}"
        self._run(
            # a new element for each song, and the old one let go only when the new one is sounding:
            # loading into the same one leaves a moment with nothing, and the system then gives
            # the media keys to another app
            "const old = window.megamAudio, audio = window.megamAudio = new Audio();"
            f"audio.src = {json.dumps(source)}; audio.currentTime = {float(start)}; audio.volume = {float(volume)};"
            "audio.addEventListener('playing', () => { old?.removeAttribute('src'); old?.load(); }, { once: true });"
            "audio.play().catch(() => {});"
        )

    def _run(self, body: str):
        """Run in the page; None once the window is gone, as it would never answer."""
        if self._window.events.closed.is_set():
            return None
        return self._window.evaluate_js(f"(() => {{ {body} }})()")

    def kill(self) -> None:
        # the song stays loaded until the next one sounds, or `release`
        self._run("window.megamAudio?.pause();")

    def release(self) -> None:
        """Nothing more to play: let go of the song, and of the media keys."""
        self._run("window.megamAudio?.removeAttribute('src'); window.megamAudio?.load();")

    def send_signal(self, number) -> None:
        if number == signal_of("SIGSTOP"):
            self._run("window.megamAudio?.pause();")
        else:
            self._run("window.megamAudio?.play().catch(() => {});")

    def set_volume(self, volume: float) -> None:
        self._run(f"if (window.megamAudio) window.megamAudio.volume = {float(volume)};")

    def poll(self) -> int | None:
        """None while there is a song to go on with, as with a process still running; 1 if it failed."""
        over, self.at = self._run(
            "const audio = window.megamAudio;"
            "return [audio?.error ? 'failed' : !audio || audio.ended, audio?.currentTime ?? null];"
        ) or (True, None)
        return None if over is False else 1 if over == "failed" else 0
