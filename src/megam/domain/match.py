"""Comparison keys for names. For matching only: never display or use as a file name."""

import re
import unicodedata
from functools import lru_cache

BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def without_brackets(title: str) -> str:
    return BRACKETS.sub("", title).strip() or title


def _spoken(text: str) -> str:
    """Its letters and digits, with spaces between the words."""
    return " ".join("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split())


@lru_cache(maxsize=50_000)  # the Library asks for thousands of names each time
def match_key(text: str) -> str:
    # normalize first: it can produce capitals (the numero sign becomes "No")
    decomposed = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", text).casefold())
    kept: list[str] = []
    base = ""
    for char in decomposed:
        if unicodedata.combining(char):
            # only Latin accents go: elsewhere the mark makes a different letter
            if "a" <= base <= "z" and "\u0300" <= char <= "\u036f":
                continue
        else:
            base = char
        kept.append(char)
    text_ = unicodedata.normalize("NFC", "".join(kept)).replace("&", " and ")
    for apostrophe in "'’":
        text_ = text_.replace(apostrophe, "")
    words, name = _spoken(text_), without_brackets(text_)
    if words and not _spoken(name):  # "÷ (Deluxe)" is not "- (Deluxe)"
        return f"{name} {words}"
    return words or unicodedata.normalize("NFC", text.strip().casefold())


_CYRILLIC = re.compile("[\u0400-\u04ff]")
_PAIRS = """а a б b в v г h ґ h д d е e є ie ё io ж zh з z и i і i ї i й i к k л l м m н n о o п p р r
    с s т t у u ф f х h ц ts ч ch ш sh щ shch ы i э e ю iu я ia""".split()
_LATIN = dict(zip(_PAIRS[::2], _PAIRS[1::2])) | {"ь": "", "ъ": ""}


def same_alphabet(*texts: str) -> list[str]:
    """The keys of texts to compare. With Cyrillic among them, all are spelled in Latin letters,
    roughly: there are many ways to write Єлена (Yelena, Ielena) or Дахабраха."""
    keys = [match_key(text) for text in texts]
    if not _CYRILLIC.search(" ".join(keys)):
        return keys
    latin = ("".join(_LATIN.get(c, c) for c in key) for key in keys)
    return [re.sub("i+", "i", key.replace("y", "i").replace("kh", "h").replace("g", "h")) for key in latin]
