"""Sync history, kept on the PC and tied to one card and one PC folder."""

import hashlib
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from .volume import path_on_volume

STATE_VERSION = 1
_DIGEST = re.compile(r"[0-9a-f]{64}")


class StateError(Exception):
    """The history file exists but cannot be trusted."""


def data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base or Path.home() / "AppData" / "Local") / "savesync"
    base = os.environ.get("XDG_DATA_HOME", "")
    # The XDG specification says relative paths must be ignored.
    root = Path(base) if os.path.isabs(base) else Path.home() / ".local" / "share"
    return root / "savesync"


def state_path(volume_id: str, psp_root: Path, pc_root: Path) -> Path:
    pair = f"{volume_id}\0{os.path.normcase(pc_root.resolve())}"
    place = path_on_volume(psp_root)
    if place.upper() != "PSP/SAVEDATA":
        # Copies of several cards on one disk must not share a history.
        pair += f"\0{os.path.normcase(place)}"
    name = hashlib.sha256(pair.encode("utf-8", "surrogateescape")).hexdigest()[:32]
    return data_dir() / "state" / f"{name}.json"


def load_history(path: Path) -> dict[str, str]:
    """Return {folded save name: digest}. A missing file is an empty history."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        raise StateError(f"cannot read sync history: {type(e).__name__}") from e
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        raise StateError("sync history has an unknown format")
    saves = data.get("saves")
    if not isinstance(saves, dict) or not all(
        isinstance(v, str) and _DIGEST.fullmatch(v) for v in saves.values()
    ):
        raise StateError("sync history is damaged")
    return saves


def save_history(path: Path, saves: Mapping[str, str]) -> None:
    from .fsops import write_file_atomic

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = {"version": STATE_VERSION, "saves": dict(sorted(saves.items()))}
    write_file_atomic(path, json.dumps(data, indent=1).encode("utf-8"))


def set_aside(path: Path) -> Path:
    """Rename an unusable history file so that a new one can be started."""
    target = path.with_suffix(".bad")
    os.replace(path, target)
    return target
