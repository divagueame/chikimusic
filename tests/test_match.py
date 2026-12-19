import pytest

from megam.domain.match import match_key


@pytest.mark.parametrize(
    "a, b",
    [
        ("Beyoncé", "BEYONCE"),
        ("Simon & Garfunkel", "Simon and Garfunkel"),
        ("AC/DC", "AC DC"),
        ("№ 1", "no 1"),
        ("Don't Stop", "Don’t stop"),
        ("  The   Wall. ", "the wall"),
        ("canc\u0327o\u0301", "canço"),  # decomposed, as the phone sends it
    ],
)
def test_same(a, b):
    assert match_key(a) == match_key(b)


@pytest.mark.parametrize(
    "a, b",
    [
        ("Abbey Road", "Abbey Road (Remastered)"),
        ("Unplugged", "Unplugged (Live)"),
        ("か", "が"),
        ("мои", "мой"),
        ("!!!", "???"),
    ],
)
def test_different(a, b):
    assert match_key(a) != match_key(b)


def test_punctuation_only_is_not_empty():
    assert match_key(" !!! ") == "!!!"
