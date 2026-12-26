"""Preferences of the window. Losing them is harmless."""

import json
from collections.abc import Iterable

from .fsops import write_file_atomic
from .state import data_dir

LANGUAGES = {"tr": "Türkçe", "en": "English"}


def _load() -> dict:
    try:
        data = json.loads((data_dir() / "gui.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(key: str, value: str) -> None:
    data = _load()
    data[key] = value
    data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    write_file_atomic(data_dir() / "gui.json", json.dumps(data).encode())


def load_choice(key: str, allowed: Iterable[str]) -> str | None:
    """A saved choice such as the language, if it is still a valid one."""
    value = _load().get(key)
    return value if isinstance(value, str) and value in allowed else None


def save_choice(key: str, value: str) -> None:
    _save(key, value)


def load_language() -> str | None:
    return load_choice("language", LANGUAGES)


def save_language(language: str) -> None:
    _save("language", language)


def load_pc_path() -> str | None:
    path = _load().get("pc_path")
    return path if isinstance(path, str) and path else None


def save_pc_path(path: str) -> None:
    _save("pc_path", path)
