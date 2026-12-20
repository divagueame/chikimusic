"""The window's words in other languages. The English text is the key."""

import json
import locale
import sys
from pathlib import Path

LANGUAGES = {"en": "English", "es": "Español", "de": "Deutsch", "fr": "Français", "it": "Italiano", "uk": "Українська"}
TEXTS = Path(__file__).parent / "texts"


def system_language() -> str:
    """The computer's language if we speak it, else English."""
    try:
        if sys.platform == "darwin":
            from Foundation import NSLocale

            name = str(NSLocale.preferredLanguages()[0])
        elif sys.platform == "win32":
            import ctypes

            name = locale.windows_locale[ctypes.windll.kernel32.GetUserDefaultUILanguage()]
        else:
            name = locale.getlocale()[0] or "en"
    except (ImportError, IndexError, KeyError, ValueError, OSError):
        return "en"
    code = name[:2].lower()
    return code if code in LANGUAGES else "en"


def words(language: str) -> dict[str, str]:
    path = TEXTS / f"{language}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


class Translator:
    """`t("Missing: {names}", names=...)`; what has no translation stays in English."""

    def __init__(self, choice: str = ""):
        self.language = choice if choice in LANGUAGES else system_language()
        self.words = words(self.language)

    def __call__(self, text: str, **values) -> str:
        return self.words.get(text, text).format(**values)
