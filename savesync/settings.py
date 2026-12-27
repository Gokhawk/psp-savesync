"""Preferences. Losing them is harmless.

The backup folder also applies to the command line. Without the setting, backups
in a chosen folder are not listed any more, but they are still there.
"""

import json
import os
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


def load_backup_dir() -> str | None:
    """The backup folder that the user chose, or None for the usual one."""
    path = _load().get("backup_dir")
    return path if isinstance(path, str) and os.path.isabs(path) else None


def save_backup_dir(path: str) -> None:
    """An empty path stands for the usual folder."""
    _save("backup_dir", path)


def save_pc_path(path: str) -> None:
    _save("pc_path", path)
