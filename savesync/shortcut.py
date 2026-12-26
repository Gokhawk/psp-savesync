"""Entry in the application menu of Linux desktops."""

import os
import sys
from pathlib import Path

from .text import APP_NAME

FILE_NAME = "io.github.gokhawk.savesync.desktop"


class ShortcutError(Exception):
    """The menu entry cannot be created here."""


def _path() -> Path:
    if not sys.platform.startswith("linux"):
        raise ShortcutError("menu entries are only supported on Linux")
    base = os.environ.get("XDG_DATA_HOME", "")
    root = Path(base) if os.path.isabs(base) else Path.home() / ".local" / "share"
    return root / "applications" / FILE_NAME


def _value(text: str) -> str:
    """Escape a string value of a desktop file."""
    if any(ord(c) < 32 for c in text):
        raise ShortcutError("the program path contains control characters")
    return text.replace("\\", "\\\\")


def _argument(text: str) -> str:
    """Quote one argument of Exec; the string escape comes on top of this."""
    for char in '\\"`$':
        text = text.replace(char, "\\" + char)
    return _value('"' + text.replace("%", "%%") + '"')


def desktop_entry() -> str:
    package = Path(__file__).resolve().parent
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "Comment=Sync saves between a PSP and PPSSPP",
        "Comment[tr]=PSP ile PPSSPP arasında kayıtları eşitle",
        f"Exec={_argument(sys.executable)} -m savesync gui",
        # Lets "-m savesync" find the package when it is not installed.
        f"Path={_value(str(package.parent))}",
        f"Icon={_value(str(package / 'icon.png'))}",
        "Categories=Utility;",
        "StartupWMClass=SaveSync",
        "",
    ])


def install() -> Path:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(desktop_entry(), encoding="utf-8")
    return path


def remove() -> Path:
    path = _path()
    path.unlink(missing_ok=True)
    return path
