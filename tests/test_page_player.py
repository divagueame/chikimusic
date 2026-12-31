import threading

from megam.gui.page_player import TYPES, PagePlayer
from megam.usecases.library import AUDIO
from tests.test_gui import fetch_two_songs, video


class Window:
    """Keeps the scripts it is given; `over` is what the page says when asked if the song ended."""

    def __init__(self):
        self.scripts, self.over = [], False
        self.events = type("Events", (), {"closed": threading.Event()})()

    def evaluate_js(self, script):
        self.scripts.append(script)
        return self.over if "audio.ended" in script else None


def test_the_play_bar_drives_the_page(tmp_path, make_audio):
    api, _ = fetch_two_songs(tmp_path, make_audio, [video("Two", "A - Topic")])
    window = Window()
    api._start_player = lambda *a: PagePlayer(window, *a)
    first, second = (s["id"] for s in api.songs(api.status()["items"][0]["id"]))

    api.play(first)
    assert "data:audio/mp4;base64," in window.scripts[0]
    assert api.status()["playing"] == first

    api.pause()
    assert window.scripts[-1].endswith("window.megamAudio?.pause(); })()")
    assert api.status()["player"]["paused"]
    api.pause()
    assert any("megamAudio?.play()" in s for s in window.scripts)
    assert not api.status()["player"]["paused"]

    api.set_volume(30)  # the page changes it while the song goes on
    assert window.scripts[-1].endswith("window.megamAudio.volume = 0.3; })()")

    window.over = True  # the song ran out: the next one starts
    api._advance()
    window.over = False
    assert api.status()["playing"] == second
    # the song before is let go only once this one sounds, or the media keys would go elsewhere
    assert not any("megamAudio?.removeAttribute" in s for s in window.scripts)

    api.stop()
    assert "removeAttribute('src')" in window.scripts[-1]
    assert api.status()["player"] is None


def test_every_format_of_the_library_has_its_type():
    assert AUDIO <= TYPES.keys()


def test_nothing_is_asked_of_a_closed_window(make_audio):
    window = Window()
    window.events.closed.set()
    player = PagePlayer(window, make_audio("song.m4a"))
    player.kill()
    assert player.poll() == 0 and window.scripts == []
