"""Colours and ttk styles of the window."""

import contextlib
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font, ttk

BG = "#12161f"
SURFACE = "#1b2130"
RAISED = "#27304a"
HOVER = "#323d5c"
BORDER = "#36415e"
TEXT = "#e8ecf5"
MUTED = "#98a5c0"
FAINT = "#5f6b85"
ACCENT = "#2f6fe4"
ACCENT_HOVER = "#4280ec"
SELECT = "#2a4478"
BLUE = "#7db4ff"
GREEN = "#66d492"
AMBER = "#ffc861"
RED = "#ff8b8b"
ASK_BG = "#352d1a"


def _fonts(root) -> None:
    base = font.nametofont("TkDefaultFont", root)
    size = abs(base.cget("size")) or 10
    unit = 1 if base.cget("size") > 0 else -1  # negative sizes are pixels
    family = base.cget("family")
    for name, factor, weight in (
        ("SaveSyncTitle", 1.7, "bold"), ("SaveSyncHeading", 1.15, "bold"),
        ("SaveSyncBold", 1.0, "bold"),
    ):
        values = {"family": family, "size": unit * round(size * factor), "weight": weight}
        if name in font.names(root):
            font.nametofont(name, root).configure(**values)
        else:
            # Kept on the root: Tk deletes a named font with its Python object.
            fonts = root.__dict__.setdefault("savesync_fonts", [])
            fonts.append(font.Font(root, name=name, **values))


def scale(root) -> float:
    """Screen scaling. Only Windows reports it reliably to Tk."""
    return max(1.0, root.winfo_fpixels("1i") / 96) if sys.platform == "win32" else 1.0


def tick_width(root) -> int:
    """Width of the clickable tick box, with the space around it."""
    return round(34 * scale(root))


def tick_image(root, ticked: bool | None, icon=None, icon_width: int = 0):
    """A tick box, with the save's icon next to it. None draws no box."""
    space, side = tick_width(root), round(18 * scale(root))
    height = max(side, icon.height() if icon else 0)
    image = tk.PhotoImage(master=root, width=space + icon_width, height=height)
    if ticked is not None:
        x, y = (space - side) // 2, (height - side) // 2
        image.put(ACCENT_HOVER if ticked else MUTED, to=(x, y, x + side, y + side))
        if ticked:
            pen = max(2, side // 8)
            start, corner, end = side // 5, side * 2 // 5, side * 4 // 5
            for i in range(start, end + 1):
                down = side * 3 // 4 - pen + 1 - abs(i - corner)
                image.put("#ffffff", to=(x + i, y + down - 1, x + i + pen, y + down + pen - 1))
        else:
            edge = max(2, side // 9)
            image.put(RAISED, to=(x + edge, y + edge, x + side - edge, y + side - edge))
    if icon:
        image.tk.call(image, "copy", icon, "-to", space, (height - icon.height()) // 2)
    return image


def decorate(window) -> None:
    """Icon and, on Windows, a dark title bar."""
    with contextlib.suppress(tk.TclError, OSError):
        data = (Path(__file__).parent / "icon.png").read_bytes()
        window.savesync_icon = tk.PhotoImage(master=window, data=data)
        window.iconphoto(True, window.savesync_icon)
    dark_title_bar(window)


def dark_title_bar(window) -> None:
    if sys.platform == "win32":
        from . import windows

        windows.dark_title_bar(window)


def apply(root) -> None:
    _fonts(root)
    root.configure(background=BG)
    # The drop-down list of a combobox is a plain Tk widget.
    for option, value in (
        ("background", RAISED), ("foreground", TEXT),
        ("selectBackground", ACCENT), ("selectForeground", "#ffffff"),
        ("borderWidth", 0),
    ):
        root.option_add(f"*TCombobox*Listbox.{option}", value)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        ".", background=BG, foreground=TEXT, bordercolor=BORDER, lightcolor=BG,
        darkcolor=BG, troughcolor=SURFACE, fieldbackground=SURFACE, insertcolor=TEXT,
        selectbackground=ACCENT, selectforeground="#ffffff", focuscolor=ACCENT,
    )
    style.configure("Card.TFrame", background=SURFACE)
    style.configure("Card.TLabel", background=SURFACE)
    style.configure("CardMuted.TLabel", background=SURFACE, foreground=MUTED)
    style.configure("Panel.TFrame", background=BG)
    style.configure("Panel.TLabel", background=BG)
    style.configure("PanelTitle.TLabel", background=BG, foreground=MUTED, font="SaveSyncBold")
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Title.TLabel", font="SaveSyncTitle")
    style.configure("Heading.TLabel", background=SURFACE, font="SaveSyncHeading")
    style.configure("Empty.TLabel", background=SURFACE, foreground=MUTED,
                    font="SaveSyncHeading")

    def button(name: str, normal: str, hover: str, text: str, padding) -> None:
        style.configure(
            name, background=normal, foreground=text, bordercolor=normal,
            lightcolor=normal, darkcolor=normal, relief="flat", padding=padding,
        )
        style.map(
            name,
            background=[("disabled", SURFACE), ("active", hover)],
            foreground=[("disabled", FAINT)],
            bordercolor=[("disabled", BORDER), ("focus", BLUE), ("active", hover)],
            lightcolor=[("disabled", SURFACE), ("active", hover)],
            darkcolor=[("disabled", SURFACE), ("active", hover)],
        )

    button("TButton", RAISED, HOVER, TEXT, (14, 7))
    button("Accent.TButton", ACCENT, ACCENT_HOVER, "#ffffff", (20, 8))
    button("Language.TButton", BG, RAISED, MUTED, (10, 4))
    button("LanguageOn.TButton", RAISED, HOVER, TEXT, (10, 4))
    button("Big.TButton", RAISED, ACCENT, TEXT, (30, 16))
    style.configure("Accent.TButton", font="SaveSyncBold")
    style.configure("Big.TButton", font="SaveSyncHeading")

    style.configure("TCombobox", background=RAISED, arrowcolor=TEXT, foreground=TEXT,
                    fieldbackground=RAISED, lightcolor=RAISED, darkcolor=RAISED, padding=6)
    style.map(
        "TCombobox",
        fieldbackground=[("disabled", SURFACE), ("readonly", RAISED)],
        background=[("disabled", SURFACE), ("active", HOVER)],
        foreground=[("disabled", FAINT)], arrowcolor=[("disabled", FAINT)],
        bordercolor=[("focus", ACCENT)],
        lightcolor=[("disabled", SURFACE)], darkcolor=[("disabled", SURFACE)],
        selectbackground=[("readonly", RAISED)], selectforeground=[("readonly", TEXT)],
    )
    style.configure("TEntry", fieldbackground=RAISED, padding=6)
    for name in ("TEntry", "TCombobox"):
        # clam greys the selection of an unfocused field.
        style.map(name, **{
            "selectbackground": [("readonly", RAISED), ("!focus", ACCENT)],
            "selectforeground": [("readonly", TEXT), ("!focus", "#ffffff")],
        })
    style.configure("TCheckbutton", background=SURFACE, foreground=MUTED,
                    indicatorbackground=RAISED, indicatorforeground="#ffffff",
                    upperbordercolor=BORDER, lowerbordercolor=BORDER, indicatormargin=4)
    style.map("TCheckbutton", background=[("active", SURFACE)],
              foreground=[("active", TEXT)],
              indicatorbackground=[("selected", ACCENT), ("active", HOVER)])

    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=0,
                    bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE)
    style.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(18, 8),
                    bordercolor=BG, lightcolor=BG, font="SaveSyncBold")
    style.map(
        "TNotebook.Tab", background=[("selected", SURFACE), ("active", RAISED)],
        foreground=[("selected", TEXT), ("active", TEXT)], expand=[("selected", (0, 0, 0, 0))],
        padding=[("selected", (18, 8))], lightcolor=[("selected", SURFACE)],
        bordercolor=[("selected", SURFACE)],
    )

    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE,
                    foreground=TEXT, borderwidth=0, bordercolor=SURFACE,
                    lightcolor=SURFACE, darkcolor=SURFACE, rowheight=round(32 * scale(root)))
    style.configure("Saves.Treeview", rowheight=round(50 * scale(root)), indent=0)
    style.map("Treeview", background=[("selected", SELECT)],
              foreground=[("selected", "#ffffff")])
    style.configure("Treeview.Heading", background=SURFACE, foreground=MUTED,
                    relief="flat", padding=(6, 8), bordercolor=SURFACE,
                    lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("Treeview.Heading", background=[("active", SURFACE)])
    style.configure("Backups.Treeview", indent=0)
    # No expander arrow: the lists are flat.
    for name in ("Saves.Treeview.Item", "Backups.Treeview.Item"):
        style.layout(name, [("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.image", {"side": "left", "sticky": ""}),
            ("Treeitem.text", {"side": "left", "sticky": ""}),
        ]})])
        style.configure(name, padding=(6, 0))

    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
        "sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    style.configure("Vertical.TScrollbar", background=RAISED, troughcolor=SURFACE,
                    bordercolor=SURFACE, lightcolor=RAISED, darkcolor=RAISED,
                    gripcount=0, arrowsize=10)
    style.map("Vertical.TScrollbar", background=[("disabled", SURFACE), ("active", HOVER)],
              lightcolor=[("disabled", SURFACE)], darkcolor=[("disabled", SURFACE)])
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=SURFACE,
                    bordercolor=SURFACE, lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
