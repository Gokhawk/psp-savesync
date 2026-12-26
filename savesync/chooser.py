"""Folder selection with the desktop's own window on Linux."""

import os
import shutil
import subprocess
import sys


class ChooserFailed(Exception):
    """No native window could be shown; use the one of Tk."""


def native_command(title: str, start: str) -> list[str] | None:
    if not sys.platform.startswith("linux"):
        return None  # Tk already uses the system window on Windows
    start = start if os.path.isdir(start) else os.path.expanduser("~")
    kdialog = ["kdialog", "--title", title, "--getexistingdirectory", start]
    zenity = ["zenity", "--file-selection", "--directory", f"--title={title}",
              f"--filename={start}/"]
    commands = [kdialog, zenity]
    if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        commands.reverse()
    return next((c for c in commands if shutil.which(c[0])), None)


def run(process: subprocess.Popen) -> str | None:
    """Wait for the window; return the folder, or None if it was cancelled."""
    output, _ = process.communicate()
    if process.returncode == 1:
        return None
    path = os.fsdecode(output).removesuffix("\n")
    if process.returncode != 0 or not os.path.isabs(path):
        raise ChooserFailed
    return path
