"""Pair an album's tracklist with a playlist. Unsure pairs are left unmatched."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .match import match_key, same_alphabet
from .models import SourceTrack, Track

NOISE = set(
    "official video audio hd hq lyrics lyric full remaster remastered"
    " oficial officiel ufficiale offizielles videoclip clip visualizer visualiser офіційне офіційний відео аудіо кліп"
    " официальный официальное видео аудио клип".split()
)
NOISE |= set(same_alphabet(" ".join(NOISE))[0].split())  # as compared with other alphabets
# a different recording, unless the track or album says so itself
_VERSIONS = set("live remix instrumental karaoke cover acoustic demo".split())
_ELSEWHERE = {
    "live": r"\b(наживо|вживу|живьем|живьём|концерт)\b|(?<!ド)ライブ(?!ラ)", "remix": r"\b(remixes|remixed|rmx)\b|\bрем[іи]кс\b|リミックス",
    "karaoke": r"\bкараоке\b|カラオケ", "cover": r"\bкавер\b|カバー", "instrumental": r"\binstrumentals\b|\b[іи]нструментал\b",
    "acoustic": r"\b(acoustique|acustic[oa]|akustik|akustisch|акустик\w*|акустичн\w*)\b",
    "demo": r"\b(demos|maquetas?|maquettes?|чернов(ик\w*|ая|ой))\b", "sped up": r"\b(sped up|speed up|nightcore)\b", "slowed": r"\bslowed\b",
}
VOICELESS = {"instrumental", "karaoke"}
_LIVE = re.compile(  # as `match_key` writes it
    r"\b(live|unplugged|tour|directo(?! al?\b)|(en|dal|ao|al) vivo|en direct[oe]?|en concierto|en concert|in concerto)\b"
)
MAX_SECONDS_OFF = 30
SAME_LENGTH = 2.5  # seconds: hardly two recordings of a song are this alike
CLOSE = 0.8  # title and length near enough to take without asking
# who else plays on it, or which pressing: catalogues and videos rarely say it alike
_ASIDE = re.compile(
    r"\s*[\(\[](feat|ft|featuring|with)\b[^\)\]]*[\)\]]"
    r"|\s*[\(\[][^\)\]]*r[ei]master[^\)\]]*[\)\]]"
    r"|\s*[\(\[]((album|studio) version|version (album|studio)|explicit)\b(?![^\)\]]*\b(edited|clean|edit|mix|remix|dub|live|instrumental|acoustic)\b)[^\)\]]*[\)\]]"
    r"|\s*[\(\[]from\s[^\)\]]*(soundtrack|motion picture)[^\)\]]*[\)\]]"
    r"|\s-\s(\d{4}\s)?(digital(ly)?\s)?r[ei]master\w*(\sversion)?(\s(en\s)?\d{4})?$"
    r"|\s(\d{4}\s)?(digital(ly)?\s)?r[ei]master(ed|izad[oa]|is[ée]e?|izzat[oa])(\sversion)?(\s(en\s)?\d{4})?$"
    r"|\s(feat|ft)\.\s.*$",
    re.I,
)


_PART = "part|pt|parte|partie|teil|часть|частина"
_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}  # the others are letters too


def plain(title: str) -> str:
    """An album's, without which pressing it is; whole if that would hide that it is live, say."""
    bare = _ASIDE.sub("", title)
    return bare if bare and versions(bare) == versions(title) else title


def digits(text: str) -> str:
    """The key of a title, with Part II as part 2."""
    key = re.sub(rf"\b({_PART}) i\b", r"\1 1", match_key(text))
    return " ".join(_ROMAN.get(word, word) for word in key.split())


def other_part(title: str, other: str) -> bool:
    """Both say which part they are, and it is not the same."""
    one, two = (set(re.findall(rf"\b(?:{_PART}) (\d+)\b", digits(text))) for text in (title, other))
    return bool(one and two and not one & two)


@dataclass(frozen=True)
class Pair:
    track: Track
    source: SourceTrack
    score: float  # 0..1


@dataclass(frozen=True)
class Matching:
    pairs: list[Pair]
    missing: list[Track]
    extra: list[SourceTrack]


def versions(text: str) -> set[str]:
    """Which kinds of recording a title speaks of; "live" in whatever language."""
    key = match_key(text)
    return _VERSIONS & set(key.split()) | ({"live"} if _LIVE.search(key) else set()) | {
        name for name, said in _ELSEWHERE.items() if re.search(said, key)
    }


def as_long(track: Track, source: SourceTrack) -> bool:
    return bool(track.duration and source.duration and abs(track.duration - source.duration) <= SAME_LENGTH)


def doubtful(track: Track, source: SourceTrack, album: str, said: str = "") -> bool:
    """The song is live, acoustic... and neither the source nor `said` tells it is: it may be the
    usual recording. Only the length can show it is not, and for one without the voice not even that."""
    unsaid = versions(f"{track.title} {album}") - versions(f"{source.title} {said}")
    return bool(unsaid & VOICELESS or unsaid and not as_long(track, source))


def _score(track: Track, source: SourceTrack, artist: str, album: str) -> float:
    if versions(source.title) - versions(f"{track.title} {album} {artist}"):
        return 0
    texts = _ASIDE.sub("", track.title) or track.title, _ASIDE.sub("", source.title) or source.title, artist
    wanted, found, by = same_alphabet(*map(digits, texts))
    found = f" {found} "
    bare = found.replace(f" {by} ", " ") if artist else found
    words = [w for w in bare.split() if w not in NOISE or w in wanted.split()]
    cleaned = " ".join(words)
    if cleaned == wanted:
        title = 1.0
    elif f" {wanted} " in found:
        title = 0.85
    else:
        ratio = SequenceMatcher(None, wanted, cleaned).ratio()
        numbers = {w for w in wanted.split() if w.isdigit()}  # part 1 is not part 2
        title = 0.8 if ratio >= 0.88 and numbers <= set(words) else 0
    if not title:
        return 0
    if track.duration is None or source.duration is None:
        return (title + 0.5) / 2
    off = abs(track.duration - source.duration)
    return 0 if off > MAX_SECONDS_OFF else (title + 1 - off / MAX_SECONDS_OFF) / 2


def match_tracks(
    tracks: list[Track], sources: list[SourceTrack], artist: str = "", album: str = ""
) -> Matching:
    scored = sorted(
        (
            (score, i, j)
            for i, track in enumerate(tracks)
            for j, source in enumerate(sources)
            if (score := _score(track, source, artist, album))
        ),
        key=lambda s: (-s[0], s[1], s[2]),
    )
    pairs: dict[int, Pair] = {}
    used: set[int] = set()
    for score, i, j in scored:
        if i not in pairs and j not in used:
            pairs[i] = Pair(tracks[i], sources[j], score)
            used.add(j)
    return Matching(
        [pairs[i] for i in sorted(pairs)],
        [t for i, t in enumerate(tracks) if i not in pairs],
        [s for j, s in enumerate(sources) if j not in used],
    )
