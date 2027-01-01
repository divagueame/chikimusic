"""Real songs that were missing, and what YouTube answered."""

import pytest

from megam.domain.models import Album, Artist, Candidate, SourceTrack, Track
from megam.usecases import repair


def video(title, channel, seconds):
    return Candidate(f"u:{title}:{channel}", title, channel, (SourceTrack("u", title, seconds),))


class Source:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def search_videos(self, query):
        self.asked.append(query)
        return self.answers.pop(0) if self.answers else []


def taken(artist, title, seconds, *videos, album="Album"):
    where, track = Album(Artist(artist), album), Track(title, 1, duration=seconds)
    found = repair.find_song(Source(list(videos)), where, track)
    return [v.title for v, _ in repair.closest(where, track, found)]


@pytest.mark.parametrize("artist, title, seconds, video_", [
    ("Rita Payés", "Loca Mente", 233, video("Rita Payés - Loca Mente", "Rita Payés", 250)),  # their own channel
    ("José González", "Prism Part Blue (Live)", 243, video("Prism Part Blue", "Release - Topic", 244)),
    ("Noir Désir", "Charlie 2 (démo)", 213, video("Charlie 2", "Noir Désir", 212)),
    ("Abe Parker", "numb (unplugged)", 216, video("Abe Parker - numb (unplugged live performance)", "Abe Parker", 217)),
])
def test_songs_that_are_surely_right_are_taken(artist, title, seconds, video_):
    assert taken(artist, title, seconds, video_) == [video_.title]


@pytest.mark.parametrize("artist, title, seconds, video_", [
    ("La Rue Kétanou", "Papa ours", 164, video("Papa ours (Live 2021)", "La Rue Ketanou", 165)),
    ("Jovanotti", "La mia moto", 225, video("La Mia Moto", "Jovanotti", 259)),
    ("Michael Franti", "Soulshine (radio edit)", 193, video("Baby Let Your Soulshine by Michael Franti", "Fancy", 195)),
    *[("Shakira", f"Hips{ours}", 200, video(f"Shakira - Hips{theirs}", "fan", 201)) for ours, theirs in (
        (" (feat. Wyclef)", " (Live)"), (" (feat. Wyclef)", " (Karaoke Version)"), (" (Part 1)", " (Part 2)"),
        (" (Spanish Version)", " (English Version)"), (" (Spanish Version)", ""), (" (Instrumental)", ""),
        (" (Live)", " (Acoustic)"), (" (Live in Rome)", " (Live in Paris)"))],
    ("Sting", "Fragile (Live)", 240, video("Fragile", "Somebody", 240)),
])
def test_those_that_may_be_another_recording_are_left_to_the_user(artist, title, seconds, video_):
    assert taken(artist, title, seconds, video_) == []


def test_a_second_search_names_the_album_when_the_first_gives_nothing_sure():
    source = Source([video("Other", "X", 1)], [video("Finale Dead", "Nice Guys - Topic", 62), video("Other", "X", 1)])
    album, track = Album(Artist("Nice Guys"), "W.S.M."), Track("Finale Dead (Bonus)", 1, duration=61)
    found = repair.find_song(source, album, track)
    assert source.asked == ["Nice Guys Finale Dead (Bonus)", "Nice Guys Finale Dead W.S.M."]
    assert sorted(v.title for v, _ in found) == ["Finale Dead", "Other"]  # each once
    sure = Source([video("Finale Dead (Bonus)", "Nice Guys", 61)])
    repair.find_song(sure, album, track)
    assert len(sure.asked) == 1


def test_only_videos_of_that_song_are_worth_showing_the_likeliest_first():
    album, track = Album(Artist("AnnenMayKantereit"), "AMK"), Track("Wohin Du gehst", 1, duration=240)
    videos = [
        video("Wohin Du Gehst (Live in Köln)", "AnnenMayKantereit", 235),
        video("AnnenMayKantereit - Wohin du gehst", "fan", 181),
        video("Pocahontas", "AnnenMayKantereit", 240),
        video("Wohin du gehst", "The Voice", 240),
        video("Wohin du gehst", "AnnenMayKantereit", 186),
        video("AnnenMayKantereit - Wohin du gehst, whole concert", "fan", 5000),
    ]
    assert [videos.index(v) for v in repair.likely(album, track, videos)] == [4, 1, 0]


def test_a_song_named_like_the_artist_is_not_found_in_everything_they_did():
    album, track = Album(Artist("Tanxugueiras"), "Tanxugueiras"), Track("Tanxugueiras", 1, duration=180)
    own = video("Tanxugueiras - Tanxugueiras", "Tanxugueiras", 181)
    assert repair.likely(album, track, [video("Tanxugueiras - Terra", "Tanxugueiras", 180), own]) == [own]


def test_a_song_about_a_lesson_is_not_taken_for_one():
    album, track = Album(Artist("Diana Ross"), "Eaten Alive"), Track("Chain Reaction", 1, duration=230)
    own, about = video("Chain Reaction", "Diana Ross", 230), video("Diana Ross Chain Reaction tutorial", "fan", 230)
    assert repair.likely(album, track, [about, own]) == [own]


def test_a_second_search_that_fails_keeps_what_the_first_found():
    class Tired(Source):
        def search_videos(self, query):
            if self.asked:
                raise TimeoutError
            return super().search_videos(query)

    album, track = Album(Artist("A"), "B"), Track("One", 1, duration=100)
    assert len(repair.find_song(Tired([video("One", "A", 180)]), album, track)) == 1


@pytest.mark.parametrize("title, seconds, sure", [
    ("Ana - Luna (En Vivo)", 204, True), ("Ana - Luna (En Vivo)", 209, False),  # maybe another concert
    ("Luna", 202, True),  # further off it is most likely the studio one
    ("Luna", 209, False), ("Luna", None, False)])
def test_a_live_album_wants_its_own_recording(title, seconds, sure):
    assert bool(taken("Ana", "Luna", 200, video(title, "Ana", seconds), album="Live in Rome")) is sure


def test_a_live_version_is_still_suggested():
    album, track = Album(Artist("Ana"), "Disco"), Track("Luna", 1, duration=200)
    live, studio = video("Luna (En directo)", "Ana", 201), video("Ana - Luna", "fan", 260)
    assert repair.likely(album, track, [live, studio]) == [studio, live]


def test_an_artist_spelled_in_another_alphabet_is_the_same():
    album, track = Album(Artist("DakhaBrakha"), "На добраніч"), Track("Єлена", 1, duration=184)
    live, other = video("ДахаБраха - 18. Єлена (live audio) (2006)", "fan", 184), video("Єлена", "Хтось", 184)
    assert repair.likely(album, track, [other, live]) == [live]
    assert repair.closest(album, track, [(live, 0.0)]) == []
    assert taken("DakhaBrakha", "Єлена", 184, video("Yelena", "ДахаБраха", 190))


@pytest.mark.parametrize("title, channel, seconds, sure", [
    ("Ana - Luna (Video Oficial)", "Ana", 211, True),
    ("Ana - Luna [Videoclip Oficial]", "Ana", 211, True),
    ("Luna (In the Hands of Bob) (Cover Audio)", "Ana", 202, True),  # the same length on their own channel
    ("Luna [The Weeknd Cover]", "Ana", 201, True),
    ("Luna [The Weeknd Cover]", "Ana", 211, False),
    ("Luna [The Weeknd Cover]", "fan", 201, False),
    ("Luna (Live 2021)", "Ana", 201, False),
    ("Luna (Remix)", "Ana", 201, False),
    ("Luna (Instrumental)", "Ana", 200, False),
    ("Luna (Part 2)", "Ana", 200, False),
    ("Luna (English Version)", "Ana", 200, False),
    ("Luna (Album Version)", "Ana", 200, True),
    ("Ana - Luna (Video Oficial)", "Ana", 250, False)])
def test_the_artists_own_video_is_taken_when_it_fits(title, channel, seconds, sure):
    assert bool(taken("Ana", "Luna", 200, video(title, channel, seconds))) is sure


SUFJAN = "Riffs and Variations on a Single Note for Jelly Roll, Earl Hines, Louis Armstrong, Baby Dodds, and the King"


@pytest.mark.parametrize(("artist", "title", "seconds", "video_", "taken"), [
    ("Sufjan Stevens", SUFJAN, 47, video(SUFJAN[:88] + "...", "Sufjan Stevens", 47), True),  # cut by YouTube
    ("Dope Lemon", "The Midnight Slow", 204, video("DOPE LEMON - Midnight Slow (Official Visualiser)", "Dope Lemon", 205), True),
    ("José González", "Suggestions", 160, video("José González - Against the Dying of the Light", "José González", 160), False),
    ("Junip", "Dilettante", 234, video("Junip- Dilettante vinyl", "David Stefanow", 249), True),
    ("Public Works", "Follow Me", 320, video("Maddy O'Neal - Follow Me @ Public Works SF", "JesSTS9", 220), False),
    ("Radiohead", "Just", 234, video("Radiohead - Just (Karaoke Version)", "Sing King", 236), False),
    ("Radiohead", "Just", 234, video("Radiohead - Just instrumental", "Radiohead", 234), False),
    ("Radiohead", "Just", 234, video("Radiohead - Just guitar cover", "Bob", 250), False),
    ("Radiohead", "Just", 234, video("Radiohead - Just (Live at Glastonbury)", "A fan", 250), True),  # it is them
    ("James", "Say", 220, video("Say - James", "James", 300), True),  # their own, whatever its length
])
def test_a_video_good_enough_not_to_ask_about(artist, title, seconds, video_, taken):
    album, track = Album(Artist(artist), "Album"), Track(title, 1, duration=seconds)
    assert repair.good_enough(album, track, [video_]) == ([video_] if taken else [])


@pytest.mark.parametrize("title", ["Hits (Acoustic)", "Hits: The Remixes, Remix", "Early Demo", "Hits (Live)"])
def test_of_another_recording_a_video_that_does_not_say_so_is_taken_only_by_its_length(title):
    album, track = Album(Artist("Radiohead"), title), Track("Creep", 1, duration=240)
    plain = lambda seconds: Source([video("Radiohead - Creep", "Radiohead", seconds)])
    assert repair.closest(album, track, repair.find_song(plain(239), album, track))
    assert not repair.closest(album, track, repair.find_song(plain(234), album, track))


@pytest.mark.parametrize("artist, title, seconds, video_title, channel, there", [
    # picked by hand by a user, the right one each time
    ("Joe Strummer", "Yalla Yalla (Album Version)", 417, "Joe Strummer - Yalla Yalla", "Resist Stance", 417),
    ("Jovanotti", "L'Estate Addosso (From \"L'Estate Addosso\" Soundtrack)", 233, "Jovanotti - L'Estate Addosso", "Cherub", 234),
    ("Eminem", "Amityville (Album Version Explicit)", 254, "Eminem - Amityville", "x", 254),
    ("Noir Désir", "Hasta tu estrella (à ton étoile)", 200, "Hasta Tu Estrella", "Noir Désir", 199),
    ("Ortiga", "Ayemé (Flötenlied)", 180, "09 Ayeme", "Ortiga oficial", 179),
    ("Ortiga", "Oración (Guardián del fuego azul Part 2)", 180, "10 Oración", "Ortiga oficial", 181),
])
def test_what_a_bracket_adds_to_the_title_is_not_another_recording(artist, title, seconds, video_title, channel, there):
    album, track = Album(Artist(artist), "Album"), Track(title, 1, duration=seconds)
    found = repair.find_song(Source([video(video_title, channel, there)]), album, track)
    assert repair.closest(album, track, found)


@pytest.mark.parametrize("title, video_title, channel, there", [
    ("Song (Part 2)", "Song", "Ortiga", 180), ("Song (Reprise)", "Song", "Ortiga", 180),
    ("Song (Sloy Mix)", "Song", "Ortiga", 180), ("Song (Flute)", "Song", "Ortiga", 190),
    ("Song (Pt. 2)", "Song", "Ortiga", 180), ("Song (Dub)", "Song", "Ortiga", 180), ("Song (II)", "Song", "Ortiga", 180),
    ("Song (Explicit Club Mix)", "Ortiga - Song", "x", 180), ("Song (Album Version / Edit)", "Ortiga - Song", "x", 180),
    ("Song (Flute)", "Song", "Somebody", 180), ("Song", "Ortiga - Song (Directo MTV)", "x", 180),
    ("Song", "Ortiga - Song RMX", "x", 180), ("Song (Flute)", "Song (Guitar)", "Ortiga", 180),
])
def test_what_a_bracket_says_of_the_recording_still_counts(title, video_title, channel, there):
    album, track = Album(Artist("Ortiga"), "Album"), Track(title, 1, duration=180)
    found = repair.find_song(Source([video(video_title, channel, there)]), album, track)
    assert not repair.closest(album, track, found)


def test_the_censored_one_is_not_taken_before_the_song():
    album, track = Album(Artist("Kanye West"), "Album"), Track("All Of The Lights", 1, duration=300)
    source = Source([video("All Of The Lights (Album Version (Edited))", "Kanye West", 300),
                     video("Kanye West - All of the Lights", "RevollineumRadio", 300)])
    found = repair.closest(album, track, repair.find_song(source, album, track))
    assert found[0][0].channel == "RevollineumRadio"


def test_another_part_is_not_good_enough():
    album = Album(Artist("Pink Floyd"), "The Wall")

    def taken(title, video):
        found = Candidate("u", video, "Pink Floyd - Topic", (SourceTrack("u", video, 200),))
        return bool(repair.good_enough(album, Track(title, 1, duration=200), [found]))

    for title, video in [
        ("Another Brick in the Wall, Part II", "Another Brick in the Wall, Part I"),
        ("Another Brick in the Wall (Part 2)", "Another Brick in the Wall, Pt. 1"),
        ("Another Brick in the Wall (Part 2)", "Another Brick in the Wall (Part III)"),
    ]:
        assert not taken(title, video), (title, video)
    assert taken("Another Brick in the Wall (Part 2)", "Another Brick in the Wall, Pt. II")
    assert taken("Another Brick in the Wall (Part 2)", "Another Brick in the Wall")
