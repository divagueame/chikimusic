import re

from megam.gui import i18n
from megam.gui.app import page


def test_every_language_has_the_same_texts_with_the_same_gaps():
    tables = {lang: i18n.words(lang) for lang in i18n.LANGUAGES if lang != "en"}
    keys = set(tables["es"])
    gaps = lambda text: sorted(re.findall(r"\{(\w+)\}", text))
    for lang, table in tables.items():
        assert set(table) == keys, lang
        assert all(gaps(k) == gaps(v) and v for k, v in table.items()), lang


def test_the_texts_of_the_page_are_all_translated():
    html = page().split("<script>")[0].split("</style>")[1]
    marked = [
        " ".join(inner.split())
        for _, inner in re.findall(r"<(\w+)\b[^>]*\bdata-t\b[^>]*>(.*?)</\1>", html, re.S)
    ]
    plain = re.findall(r'\bt\("([^"\\]+)"', page().split("<script>")[1])
    assert marked and plain and not (set(marked) | set(plain)) - set(i18n.words("es"))


def test_the_chosen_language_wins_over_the_computers(monkeypatch):
    monkeypatch.setattr(i18n, "system_language", lambda: "de")
    assert i18n.Translator("es")("{n} songs", n=2) == "2 canciones"
    assert i18n.Translator("")("Library") == "Bibliothek"
    assert i18n.Translator("en")("Missing: {names}", names="x") == "Missing: x"
