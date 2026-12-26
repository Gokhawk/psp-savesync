"""Windows API calls. Import only on Windows; every function may be called safely."""

import ctypes
import string
import uuid
from ctypes import wintypes
from pathlib import Path

_DRIVE_REMOVABLE = 2
_DRIVE_FIXED = 3
_SEM_FAILCRITICALERRORS = 1
_DOCUMENTS = uuid.UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")
_DARK_TITLE_BAR = 20


def drives() -> list[Path]:
    """Local drives from D: on. Network drives could block for a long time."""
    kernel32 = ctypes.windll.kernel32
    # An empty card reader must not open a "no disk" message.
    kernel32.SetThreadErrorMode(_SEM_FAILCRITICALERRORS, None)
    present = kernel32.GetLogicalDrives()
    found = []
    for i, letter in enumerate(string.ascii_uppercase):
        root = f"{letter}:\\"
        if i >= 3 and present >> i & 1 and kernel32.GetDriveTypeW(
            wintypes.LPCWSTR(root)
        ) in (_DRIVE_REMOVABLE, _DRIVE_FIXED):
            found.append(Path(root))
    return found


def documents() -> Path | None:
    """The real Documents folder, which OneDrive or the user may have moved."""
    result = ctypes.c_wchar_p()
    folder = (ctypes.c_byte * 16).from_buffer_copy(_DOCUMENTS.bytes_le)
    try:
        status = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folder), wintypes.DWORD(0), None, ctypes.byref(result)
        )
        return Path(result.value) if status == 0 and result.value else None
    finally:
        ctypes.windll.ole32.CoTaskMemFree(result)


def prepare_process() -> None:
    """Sharp text on scaled screens, and our own taskbar button."""
    for library, function, argument in (
        ("shcore", "SetProcessDpiAwareness", 1),
        ("shell32", "SetCurrentProcessExplicitAppUserModelID",
         ctypes.c_wchar_p("Gokhawk.SaveSync")),
    ):
        try:
            getattr(ctypes.WinDLL(library), function)(argument)
        except (OSError, AttributeError):
            continue  # cosmetic, and missing on old versions


def dark_title_bar(window, dark: bool = True) -> None:
    try:
        window.update_idletasks()
        handle = wintypes.HWND(ctypes.windll.user32.GetParent(
            wintypes.HWND(window.winfo_id())))
        value = ctypes.c_int(dark)
        ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(
            handle, _DARK_TITLE_BAR, ctypes.byref(value), ctypes.sizeof(value)
        )
    except (OSError, AttributeError):
        pass  # cosmetic, and missing on old versions
