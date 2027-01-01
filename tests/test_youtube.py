import os
from pathlib import Path

import pytest
import yt_dlp

from megam.adapters.youtube import SourceError, YouTube
from megam.domain.models import Candidate, SourceBlocked, SourceTrack
from megam.domain.ports import AudioSource

TRACK = SourceTrack("https://www.youtube.com/watch?v=abc", "t")


def fake(info=None, error=None):
    """A stand-in for yt_dlp.YoutubeDL."""
    calls = []

    class Fake:
        def __init__(self, options):
            self.options = options
            calls.append(options)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def extract_info(self, url, download):
            calls.append(url)
            if not download:
                return info
            path = Path(self.options["paths"]["home"]) / "abc.m4a"
            path.write_bytes(b"half")
            for hook in self.options["progress_hooks"]:
                hook({"status": "downloading"})
            if error:
                raise error
            return {"requested_downloads": [{"filepath": str(path), "acodec": "mp4a.40.2", "abr": 129.4}]}

    return Fake, calls


def test_search_and_list():
    ydl, calls = fake(
        {
            "entries": [
                {"title": "One", "url": "u1", "duration": 10, "channel": "c"},
                {"title": "[Private video]", "url": "u2"},
                None,
            ]
        }
    )
    source = YouTube(ydl)
    assert isinstance(source, AudioSource)
    (found,) = source.search_playlists("a b&c", limit=5)
    assert (found.url, found.title, found.channel) == ("u1", "One", "c")
    assert "search_query=a+b%26c" in calls[1]
    assert source.with_tracks(Candidate("p", "p")).tracks == (SourceTrack("u1", "One", 10),)


def test_download_returns_a_finished_file(tmp_path):
    ydl, _ = fake()
    result = YouTube(ydl).download(TRACK, tmp_path, lambda: False)
    assert result.path == tmp_path / "abc.m4a" and result.path.read_bytes() == b"half"
    assert (result.codec, result.bitrate) == ("aac", 129)
    assert list((tmp_path / ".part").iterdir()) == []


@pytest.mark.parametrize(
    "cancelled, error, raised",
    [
        (True, None, InterruptedError),
        (False, yt_dlp.utils.DownloadError("boom"), SourceError),
    ],
)
def test_failed_download_leaves_no_finished_file(tmp_path, cancelled, error, raised):
    ydl, _ = fake(error=error)
    with pytest.raises(raised):
        # stopped once it is under way
        YouTube(ydl).download(TRACK, tmp_path, lambda: cancelled and any(tmp_path.rglob("abc.m4a")))
    assert not (tmp_path / "abc.m4a").exists()
    assert list((tmp_path / ".part").rglob("abc.m4a"))  # kept for resuming


def test_a_finished_song_is_kept_when_its_folder_cannot_be_removed_yet(tmp_path, monkeypatch):
    def held(path, *args, **kwargs):  # an antivirus reading it, on Windows
        raise PermissionError("used by another process")

    monkeypatch.setattr(os, "rmdir", held)
    ydl, _ = fake()
    assert YouTube(ydl).download(TRACK, tmp_path, lambda: False).path.exists()


def test_a_passing_refusal_is_retried(tmp_path):
    ydl, _ = fake()
    original, failures = ydl.extract_info, [yt_dlp.utils.DownloadError("HTTP Error 403")]

    def flaky(self, url, download):
        if failures:
            raise failures.pop()
        return original(self, url, download)

    ydl.extract_info = flaky
    assert YouTube(ydl).download(TRACK, tmp_path, lambda: False).path.exists()


def test_quality_picks_the_format_and_never_resumes_the_other_one(tmp_path):
    seen = []
    for quality in ("best", "small"):
        ydl, calls = fake(error=yt_dlp.utils.DownloadCancelled())
        with pytest.raises(InterruptedError):
            YouTube(ydl, quality).download(TRACK, tmp_path, lambda: False)
        seen.append(calls[0])
    assert seen[0]["format"].startswith("bestaudio[ext=m4a]")
    assert seen[1]["format"].startswith("worstaudio[ext=m4a]")
    assert seen[0]["paths"]["home"] != seen[1]["paths"]["home"]


def test_videos_are_searched_one_song_each():
    asked = []

    class Ydl:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def extract_info(self, url, download):
            asked.append(url)
            return {"entries": [{"url": "u", "title": "T", "channel": "C", "duration": 3}]}

    (found,) = YouTube(Ydl).search_videos("a song")
    assert asked == ["ytsearch8:a song"] and found.tracks[0].duration == 3


def test_a_block_is_not_hammered(tmp_path):
    ydl, calls = fake(error=yt_dlp.utils.DownloadError("Sign in to confirm you’re not a bot"))
    with pytest.raises(SourceBlocked):
        YouTube(ydl).download(SourceTrack("u", "One"), tmp_path, lambda: False)
    assert calls.count("u") == 1  # not tried three times


def test_downloads_are_spaced_out(tmp_path):
    seen = []

    class Ydl:
        def __init__(self, options):
            seen.append(options)

        def __enter__(self):
            raise yt_dlp.utils.DownloadError("nope")

        def __exit__(self, *_):
            pass

    with pytest.raises(SourceError):
        YouTube(Ydl).download(SourceTrack("u", "One"), tmp_path, lambda: False)
    assert seen[0]["sleep_interval"] >= 5 and seen[0]["sleep_interval_requests"] > 0


@pytest.mark.parametrize("said, times", [
    ("Video unavailable. This video is not available", 1),
    ("Sign in to confirm your age. This video may be inappropriate for some users.", 1),
    ("unable to download video data: HTTP Error 403: Forbidden", 6),
    ("the connection was lost", 3),
])
def test_how_often_a_video_is_asked_for_depends_on_what_is_said(tmp_path, said, times):
    ydl, calls = fake(error=yt_dlp.utils.DownloadError(said))
    with pytest.raises(SourceError):
        YouTube(ydl).download(TRACK, tmp_path, lambda: False)
    assert calls.count(TRACK.url) == times


def test_a_download_stopped_meanwhile_is_not_begun(tmp_path):
    ydl, calls = fake(error=yt_dlp.utils.DownloadError("HTTP Error 403"))
    with pytest.raises(InterruptedError):
        YouTube(ydl).download(TRACK, tmp_path, lambda: True)
    assert calls == []
