"""Songs a playlist did not give: look for each one on its own."""

import re
from dataclasses import replace
from difflib import SequenceMatcher

from megam.domain.match import BRACKETS, match_key, same_alphabet, without_brackets
from megam.domain.matching import CLOSE, MAX_SECONDS_OFF, NOISE, SAME_LENGTH, Matching, Pair, digits, doubtful, match_tracks, other_part, versions
from megam.domain.models import Album, Candidate, SourceBlocked, Track
from megam.domain.ports import AudioSource

SURE = 0.95  # so close that it need not say who is playing
EXACT = 0.75  # the score of an exact title when there is no length to compare
STRANGER_OFF = 60  # seconds: beyond this, a video that is not the artist's is likely another song
_ABOUT = {"tutorial", "lesson", "reaction", "reaccion"}  # videos about a song
# what a video often leaves out of its title; the rest (part 2, instrumental) is another recording
_UNSAID = {"live", "vivo", "directo", "demo", "unplugged", "bonus", "edit"}
_TELLING = {"instrumental", "karaoke", "version", "part", "remix", "cover", "acoustic"}
_NO_SUBTITLE = _UNSAID | _TELLING | {"mix", "reprise", "radio", "extended", "intro", "outro", "interlude"} | set(
    "dub acapella cappella stripped orchestral remixed remezcla remaster".split()
)
_PART = {"part", "pt", "parte", "ii", "iii", "iv", "2", "3", "4"}


def _asides(title: str) -> list[set[str]]:
    """The words of each bracket."""
    return [set(match_key(aside).split()) for aside in BRACKETS.findall(title)]


def _same_asides(title: str, video: str) -> bool:
    """The brackets of a song and of a video do not speak of different recordings."""
    ours, theirs = _asides(title), _asides(video)
    said = [a for a in ours if any(a <= b for b in theirs)]
    unsaid = [a for a in ours if a not in said]
    return all(any(a <= b for a in said) or b <= NOISE for b in theirs) and all(
        a & _UNSAID and not a & _TELLING for a in unsaid
    )


def _subtitled(title: str) -> bool:
    """Its brackets are more of the title, not which recording it is: (à ton étoile), (The Tale Part 2)."""
    return not any(a & (_NO_SUBTITLE - _PART if len(a) > 2 else _NO_SUBTITLE | _PART) for a in _asides(title))


def _score(album: Album, track: Track, video: Candidate) -> float:
    pairs = match_tracks([track], list(video.tracks), album.artist.name, album.title).pairs
    return pairs[0].score if pairs else 0.0


def own(album: Album, video: Candidate) -> bool:
    """On the artist's own channel."""
    channel, artist = same_alphabet(
        re.sub(r" (topic|vevo|official|oficial)$", "", match_key(video.channel)), album.artist.name
    )
    return channel.replace(" ", "") == artist.replace(" ", "")


def _named(album: Album, video: Candidate) -> bool:
    artist, said = same_alphabet(album.artist.name, f"{video.title} {video.channel}")
    return f" {artist} " in f" {said} " or own(album, video)  # whole words only


def other_versions(album: Album, track: Track, video: Candidate) -> set[str]:
    """What the video says it is and the album does not: live, a cover..."""
    return versions(video.title) - versions(f"{track.title} {album.title} {album.artist.name}")


def find_song(source: AudioSource, album: Album, track: Track, errors: list | None = None) -> list[tuple[Candidate, float]]:
    """Videos that might be this song, the likeliest first. `errors` gets that of a search that failed."""
    artist, found = album.artist.name, {}
    # the second only when the first gives nothing sure
    for query in (f"{artist} {track.title}", f"{artist} {without_brackets(track.title)} {album.title}"):
        try:
            videos = source.search_videos(query)
        except SourceBlocked:
            raise
        except Exception as error:
            if not found:
                raise
            if errors is not None:
                errors.append(error)
            break  # what the first one gave will do
        for video in videos:
            found.setdefault(video.url, (video, _score(album, track, video)))
        if closest(album, track, list(found.values())):
            break
    return sorted(found.values(), key=lambda f: -f[1])


def closest(album: Album, track: Track, found: list) -> list[tuple[Candidate, float]]:
    """The videos to take without asking: those naming the artist first,
    then those `_surely` right."""
    ranked = []
    for video, score in found:
        named = _named(album, video)
        timed = track.duration and video.tracks[0].duration
        aside = set().union(*_asides(video.title)) - set(match_key(track.title).split())
        if aside & {"part", "parte", "version"} and not aside & {"album", "original"}:
            continue  # part 2, or in English: as long as the song, and not it
        if doubtful(track, video.tracks[0], album.title):
            continue
        if (named and score >= (CLOSE if timed else EXACT)) or (timed and score >= SURE):
            ranked.append((not named, -score, len(ranked), video, score))
        elif timed and _surely(album, track, video):
            ranked.append((2, abs(track.duration - timed), len(ranked), video, score))  # after the others
    return [(video, score) for *_, video, score in sorted(ranked, key=lambda r: r[:3])]


def _surely(album: Album, track: Track, video: Candidate) -> bool:
    """Right in spite of a low score. Call with both lengths known."""
    off = abs(track.duration - video.tracks[0].duration)
    if own(album, video) and off <= MAX_SECONDS_OFF and _score(album, replace(track, duration=None), video) >= EXACT:
        return True
    plain = replace(video, tracks=(replace(video.tracks[0], title=without_brackets(video.title)),))
    if own(album, video) and off <= SAME_LENGTH and _score(album, track, plain) >= SURE:
        # their own cover of somebody is the song; their remix or live version is not
        said = set().union(*_asides(video.title))
        return not said & _TELLING - {"cover"} and not other_versions(album, track, video) - {"cover"}
    # the album says "(live)" or "(demo)" and the video does not; never the other way round
    bare = without_brackets(track.title)
    if off > SAME_LENGTH or bare == track.title:
        return False
    if own(album, video) and _subtitled(track.title) and not versions(track.title):
        said = match_key(video.title)
        if match_key(bare) in (said, re.sub(r"^\d\d? ", "", said)):  # "09 Song", as on the record
            return True
    if not _same_asides(track.title, video.title):
        return False
    trusted = _named(album, video) or match_key(video.channel).endswith(" topic")
    return trusted and _score(album, replace(track, title=bare), plain) >= SURE  # the very title


def likely(album: Album, track: Track, videos: list[Candidate]) -> list[Candidate]:
    """Those that are the song by its name, whatever their version: the ones worth showing.
    Extracts and whole concerts are left out. The artist's own come first, and other versions last."""
    artist, wanted = match_key(album.artist.name), match_key(without_brackets(track.title))
    ranked = []
    for n, video in enumerate(videos):
        said, seconds = f" {match_key(video.title)} ", video.tracks[0].duration
        if wanted == artist:
            said = said.replace(f" {artist} ", " ", 1)
        alike = wanted != artist and _score(album, replace(track, duration=None), video)
        if not _named(album, video) or not (f" {wanted} " in said or alike) or _ABOUT & set(said.split()) - set(wanted.split()):
            continue
        off = 0
        if track.duration and seconds:
            off = abs(track.duration - seconds)
            if not track.duration / 2 <= seconds <= track.duration * 2:
                continue  # an extract, or a whole concert
        ranked.append((bool(other_versions(album, track, video)), not own(album, video), off, n, video))
    return [video for *_, video in sorted(ranked, key=lambda r: r[:4])]


def _nearly(album: Album, track: Track, video: Candidate) -> bool:
    """The artist's own, as long as the song, with its title cut short or spelled a little differently."""
    seconds = video.tracks[0].duration
    if not (own(album, video) and track.duration and seconds and abs(track.duration - seconds) <= SAME_LENGTH):
        return False
    if other_versions(album, track, video):
        return False
    words = [w for w in match_key(video.title).split() if w not in NOISE]
    numbers = {w for w in digits(track.title).split() if w.isdigit()}
    if len(video.title) < 95 and not numbers <= set(digits(video.title).split()):
        return False  # Henry VII
    said = "".join(words).replace(match_key(album.artist.name).replace(" ", ""), "", 1)
    wanted = match_key(track.title).replace(" ", "")
    if len(said) >= 20:  # YouTube cuts titles at 100 letters
        wanted = wanted[: len(said)]
    return SequenceMatcher(None, wanted, said).ratio() >= 0.8


def good_enough(album: Album, track: Track, videos: list[Candidate]) -> list[Candidate]:
    """What to take, when none is the `closest`, rather than ask: the user nearly always took the first
    of the `likely`. Not a stranger's video of another length: that is where the wrong songs were.
    Nor one without the singer, or by somebody else; the artist playing it live will do."""

    def off(video: Candidate) -> float:
        seconds = video.tracks[0].duration
        return abs(track.duration - seconds) if track.duration and seconds else 0

    def fits(video: Candidate) -> bool:
        if other_part(track.title, video.title):
            return False
        others = other_versions(album, track, video)
        if own(album, video):
            return not others & {"karaoke", "instrumental"}
        return off(video) <= STRANGER_OFF and not others & {"karaoke", "instrumental", "cover", "remix"}

    near = [v for v in videos if _nearly(album, track, v)]
    return near + [v for v in likely(album, track, videos) if v not in near and fits(v)]


def fetch_alone(source: AudioSource, album: Album, track: Track, fetch) -> tuple[list, bool, bool]:
    """Get one song from a video of its own. `fetch(matching, url)` returns a Report.

    Returns what was found, to choose from by hand, whether the song was got, and whether
    the search was whole: only then does nothing good mean that there is nothing.
    """
    errors = []
    try:
        found = find_song(source, album, track, errors)
    except SourceBlocked:
        raise
    except Exception:  # the search failing leaves it for the user
        return [], False, False
    sure = closest(album, track, found)[:3]
    tried = {video.url for video, _ in sure}
    guesses = [v for v in good_enough(album, track, [v for v, _ in found]) if v.url not in tried][:2]
    for video, score in sure + [(v, EXACT) for v in guesses]:
        report = fetch(one(track, video, score), video.url)
        if track.id in {t.id for t in report.downloaded + report.owned}:  # owned: it came from elsewhere meanwhile
            return found, True, True
    return found, False, not errors


def one(track: Track, video: Candidate, score: float = 1.0) -> Matching:
    """What `download_album` needs to fetch just this song."""
    return Matching([Pair(track, video.tracks[0], score)], [], [])
