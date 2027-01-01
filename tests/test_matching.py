import pytest

from megam.domain.matching import CLOSE, match_tracks, plain, versions
from megam.domain.models import SourceTrack, Track

EXPECTED = [Track("15 Step", 1, duration=238), Track("Nude", 2, duration=255)]


def source(*pairs):
    return [SourceTrack(f"u{i}", title, seconds) for i, (title, seconds) in enumerate(pairs)]


def matched(matching):
    return {p.track.title: p.source.title for p in matching.pairs}


def test_noisy_titles_in_any_order():
    result = match_tracks(
        EXPECTED,
        source(("Radiohead - Nude [HD]", 258), ("Radiohead - 15 Step (Official Audio)", 239)),
        artist="Radiohead",
    )
    assert matched(result) == {
        "15 Step": "Radiohead - 15 Step (Official Audio)",
        "Nude": "Radiohead - Nude [HD]",
    }
    assert result.missing == [] and result.extra == []


def test_wrong_length_or_version_is_flagged_not_guessed():
    result = match_tracks(EXPECTED, source(("15 Step", 600), ("Nude (Live)", 255)))
    assert result.pairs == [] and len(result.missing) == 2 and len(result.extra) == 2


def test_live_album_accepts_live_titles():
    result = match_tracks([Track("Nude", 1)], source(("Nude (Live)", None)), album="Live in Paris")
    assert len(result.pairs) == 1


def test_short_title_prefers_the_exact_one():
    result = match_tracks(
        [Track("Go", 1, duration=100), Track("Let Me Go", 2, duration=100)],
        source(("Let Me Go", 100), ("Go", 101)),
    )
    assert matched(result) == {"Go": "Go", "Let Me Go": "Let Me Go"}


@pytest.mark.parametrize(
    ("wanted", "found"),
    [("Song (feat. Someone)", "Song"), ("Song", "Song (ft. Someone)"), ("Song - 2011 Remaster", "Song")],
)
def test_asides_do_not_count(wanted, found):
    matching = match_tracks([Track(wanted, 1, duration=100)], [SourceTrack("u", found, 101)])
    assert matching.pairs and matching.pairs[0].score >= CLOSE


@pytest.mark.parametrize("said", [
    "Live", "En Vivo", "En directo", "En directe", "Dal vivo", "Ao Vivo", "Unplugged", "en concierto", "en concert", "Tour 2026"])
def test_a_live_version_in_any_language_is_only_for_a_live_album(said):
    track, source = Track("Luna", 1, duration=200), SourceTrack("u", f"Ana - Luna ({said})", 201)
    assert not match_tracks([track], [source], "Ana", "Disco").pairs
    assert match_tracks([track], [source], "Ana", "Live in Rome").pairs
    assert match_tracks([track], [source], "Ana", "En directo en Madrid").pairs


def test_a_song_that_only_sounds_live_is_itself():
    for title in ("Vivo", "Tour de France", "Directo al corazón"):
        assert match_tracks([Track(title, 1, duration=200)], [SourceTrack("u", f"Ana - {title}", 201)], "Ana", "Disco").pairs


@pytest.mark.parametrize("artist, title, found", [
    ("Океан Ельзи", "Обійми", "Okean Elzy - Obiymy"), ("Okean Elzy", "Obiymy", "Океан Ельзи - Обійми"),
    ("DakhaBrakha", "Єлена", "ДахаБраха - Yelena"), ("СКАЙ", "Подаруй світло", "СКАЙ - Подаруй світло (Офіційне відео)"),
    ("YOASOBI", "夜に駆ける", "YOASOBI「夜に駆ける」 Official Music Video"), ("Ana", "ドライブ", "Ana - ドライブ")])
def test_other_alphabets_match_in_either_spelling(artist, title, found):
    (pair,) = match_tracks([Track(title, 1, duration=200)], [SourceTrack("u", found, 201)], artist, "Disco").pairs
    assert pair.score >= CLOSE


@pytest.mark.parametrize("said", ["Наживо", "Вживу", "Концерт", "кавер", "Караоке", "ремікс", "ライブ", "カラオケ", "弾いてみたカバー"])
def test_other_versions_are_known_in_other_alphabets(said):
    track = Track("Обійми", 1, duration=200)
    assert not match_tracks([track], [SourceTrack("u", f"Обійми ({said})", 201)], "Океан Ельзи", "Disco").pairs


def test_latin_letters_are_not_confused_among_themselves():
    assert not match_tracks([Track("Gold", 1, duration=200)], [SourceTrack("u", "Hold", 200)], "Ana").pairs


def test_other_speeds_and_acoustic_in_other_languages_are_other_recordings():
    said = {
        "Love (Sped Up)": {"sped up"}, "Love nightcore": {"sped up"}, "Love (slowed + reverb)": {"slowed"},
        "Amor (Acústico)": {"acoustic"}, "Amour [session acoustique]": {"acoustic"}, "Amore (versione acustica)": {"acoustic"},
        "Liebe (Akustik)": {"acoustic"}, "Любов (акустика)": {"acoustic"}, "Slow Down, Speed of Sound": set(),
    }
    assert {title: versions(title) for title in said} == said


def test_the_name_of_the_artist_says_nothing_about_the_recording():
    source = SourceTrack("u", "Grupo Acústica - Luna", 200)
    assert match_tracks([Track("Luna", 1, duration=200)], [source], "Grupo Acústica", "Noche").pairs
    assert not match_tracks([Track("Luna", 1, duration=200)], [source], "Otros", "Noche").pairs


def test_parts_numbered_in_roman_are_told_apart():
    def taken(title, video, off=3):
        return bool(match_tracks([Track(title, 1, duration=200)], [SourceTrack("u", video, 200 + off)]).pairs)

    for title, video in [
        ("Untouchable Part II", "Untouchable Part I"), ("Untouchable, Part I", "Untouchable, Part II"),
        ("Henry VIII", "Henry VII"), ("Symphony No. 5: III. Scherzo", "Symphony No. 5: II. Scherzo"),
    ]:
        assert not taken(title, video), (title, video)
    for title, video in [
        ("Untouchable Part II", "Untouchable, Part 2"), ("Untouchable Part I", "Untouchable Part 1"),
        ("Часть II", "Часть 2"), ("Henry VIII", "Henry VIII (Official Video)"), ("I Feel You", "I Feel You"),
    ]:
        assert taken(title, video), (title, video)
    assert not match_tracks([Track("Song, Part II", 1, duration=200)], [SourceTrack("u", "Song, Part I", 200)], "Кіно").pairs
    (pair,) = match_tracks([Track("Thank You", 1, duration=200)], [SourceTrack("u", "Boyz II Men - Thank You", 200)], "Boyz II Men").pairs
    assert pair.score == 1


def test_a_remixed_record_is_not_the_usual_one():
    remixed = [SourceTrack("u", "Metallica - Leper Messiah (Remixed and Remastered)", 340)]
    song = [Track("Leper Messiah", 6, duration=340)]
    assert not match_tracks(song, remixed, "Metallica", "Master Of Puppets (Remastered)").pairs
    assert match_tracks(song, remixed, "Metallica", "Master Of Puppets (Remixed)").pairs


def test_a_draft_is_not_the_song_in_any_language():
    for title, video in [("Спокойная ночь", "03-06. Спокойная ночь (черновик)"), ("Amor", "Amor (maqueta)"), ("Amour", "Amour (maquette)")]:
        assert not match_tracks([Track(title, 1, duration=200)], [SourceTrack("u", video, 200)]).pairs
    assert match_tracks([Track("Ніч", 1, duration=200)], [SourceTrack("u", "Ніч (муз. А. Чернова)", 200)]).pairs
    assert match_tracks([Track("Amor", 1, duration=200)], [SourceTrack("u", "Amor (maqueta)", 200)], album="Las maquetas").pairs


def test_remastered_in_any_language_is_the_same_song():
    for title in ("De Música Ligera Remasterizado 2007", "De Música Ligera - Remasterizado 2007", "De Música Ligera (Remasterizado en 2007)",
                  "De Música Ligera - 2007 Remaster", "De Música Ligera Remastered", "De Música Ligera - Remastered Version",
                  "De Música Ligera (Remasterisé)", "De Música Ligera - Rimasterizzato"):
        for other in ("De Música Ligera", "Soda Stereo - De Música Ligera (Remasterizado)"):
            (pair,) = match_tracks([Track(title, 1, duration=213)], [SourceTrack("u", other, 213)], "Soda Stereo").pairs
            assert pair.score == 1, (title, other)
    assert not match_tracks([Track("Remastered", 1, duration=213)], [SourceTrack("u", "Ligera", 213)]).pairs


@pytest.mark.parametrize("title, said", [
    ("Autobahn (2009 Remaster)", "Autobahn"), ("Autobahn - 2009 Digital Remaster", "Autobahn"), ("Signos Remastered", "Signos"),
    # what the word belongs to, or what would no longer be told
    ("Led Zeppelin Remasters", "Led Zeppelin Remasters"), ("The Remaster", "The Remaster"),
    ("Alive (Live, Remastered)", "Alive (Live, Remastered)"), ("(Remastered)", "(Remastered)"),
])
def test_the_usual_title_of_an_album(title, said):
    assert plain(title) == said
