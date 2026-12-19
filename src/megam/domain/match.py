"""Comparison keys for names. For matching only: never display or use as a file name."""

import unicodedata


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
    words = "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text_).split()
    return " ".join(words) or unicodedata.normalize("NFC", text.strip().casefold())
