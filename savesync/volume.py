"""Identify the file system that holds the PSP's saves.

Without this, the history of one memory card could be applied to another card,
and an old save there would look like a new change.
"""

import os
import sys
from pathlib import Path

_BY_UUID = Path("/dev/disk/by-uuid")


def volume_id(path: Path) -> str | None:
    """Return a stable volume id such as "1234-ABCD", or None if unknown."""
    try:
        if sys.platform == "win32":
            return _windows_volume_id(path)
        return _linux_volume_id(path)
    except OSError:
        return None


def path_on_volume(path: Path) -> str:
    """The path below the mount point, equal wherever the card is mounted."""
    path = mount = path.resolve()
    while not os.path.ismount(mount):
        mount = mount.parent
    return path.relative_to(mount).as_posix()


def _linux_volume_id(path: Path) -> str | None:
    device = os.stat(path).st_dev
    for link in _BY_UUID.iterdir():
        try:
            if os.stat(link).st_rdev == device:
                return link.name.upper()
        except OSError:
            continue
    return None


def _windows_volume_id(path: Path) -> str | None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    mount = ctypes.create_unicode_buffer(1024)
    if not kernel32.GetVolumePathNameW(
        wintypes.LPCWSTR(str(path)), mount, wintypes.DWORD(len(mount))
    ):
        return None
    serial = wintypes.DWORD()
    if not kernel32.GetVolumeInformationW(
        mount, None, wintypes.DWORD(0), ctypes.byref(serial), None, None, None,
        wintypes.DWORD(0),
    ):
        return None
    return f"{serial.value >> 16:04X}-{serial.value & 0xFFFF:04X}"
