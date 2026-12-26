"""Preferences of the window. Losing them is harmless."""

import json

from .fsops import write_file_atomic
from .state import data_dir

LANGUAGES = {"tr": "Türkçe", "en": "English"}


def load_language() -> str | None:
    try:
        data = json.loads((data_dir() / "gui.json").read_text(encoding="utf-8"))
        language = data["language"]
        return language if language in LANGUAGES else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def save_language(language: str) -> None:
    data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    write_file_atomic(data_dir() / "gui.json", json.dumps({"language": language}).encode())
