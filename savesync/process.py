"""Find out whether PPSSPP is running. A failed check counts as "no"."""

import csv
import subprocess
import sys
from pathlib import Path


def _is_ppsspp(name: str) -> bool:
    name = name.lower()
    # The headless build runs tests and does not keep a game open.
    return name.startswith("ppsspp") and "headless" not in name


def _linux_names() -> list[str]:
    names = []
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            names.append(path.read_text(errors="replace").strip())
        except OSError:
            continue  # the process has just ended
    return names


def _windows_names() -> list[str]:
    result = subprocess.run(
        ["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
        errors="replace", timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return [row[0] for row in csv.reader(result.stdout.splitlines()) if row]


def ppsspp_running() -> bool:
    try:
        names = _windows_names() if sys.platform == "win32" else _linux_names()
    except (OSError, ValueError, subprocess.SubprocessError, csv.Error):
        return False
    return any(map(_is_ppsspp, names))
