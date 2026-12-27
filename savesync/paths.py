"""Locate SAVEDATA directories. Found paths are only ever suggested."""

import getpass
import os
import sys
from pathlib import Path


class PathError(Exception):
    """A path given by the user cannot be used."""


def resolve_savedata(path: Path) -> Path:
    """Accept a card root, a PSP folder or SAVEDATA itself; return SAVEDATA."""
    try:
        path = path.expanduser()
    except RuntimeError:  # "~name" of an unknown user
        raise PathError(f"no SAVEDATA folder found at {path}") from None
    if path.name.upper() == "SAVEDATA":
        candidates = [path]
    else:
        candidates = [
            path / "PSP" / "SAVEDATA",
            path / "SAVEDATA",
            # The program folder of a portable PPSSPP on Windows.
            path / "memstick" / "PSP" / "SAVEDATA",
        ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    raise PathError(f"no SAVEDATA folder found at {path}")


def check_distinct(psp: Path, pc: Path) -> None:
    if psp == pc or psp in pc.parents or pc in psp.parents or psp.samefile(pc):
        raise PathError("the PSP and PC folders must be separate")


def _existing(roots: list[Path]) -> list[Path]:
    found = []
    for root in roots:
        path = root / "PSP" / "SAVEDATA"
        if os.path.isdir(path):
            found.append(path)
    return found


def suggest_psp() -> list[Path]:
    if sys.platform == "win32":
        from . import windows

        return _existing(windows.drives())
    roots: list[Path] = []
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        return []
    for base in (Path("/run/media") / user, Path("/media") / user):
        try:
            roots += sorted(base.iterdir())
        except OSError:
            continue
    return _existing(roots)


def suggest_pc() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        from . import windows

        folders = [windows.documents(), home / "Documents"]
        return _existing(list(dict.fromkeys(f / "PPSSPP" for f in folders if f)))
    return _existing(
        [
            home / ".config" / "ppsspp",
            home / ".var" / "app" / "org.ppsspp.PPSSPP" / "config" / "ppsspp",
        ]
    )
