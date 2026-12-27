"""Colour themes and ttk styles of the window."""

import contextlib
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font, ttk

from . import shapes
from .shapes import mix

# "on" is the text on the accent colour.
THEMES = {
    "night": {
        "bg": "#12161f", "surface": "#1b2130", "raised": "#27304a", "hover": "#323d5c",
        "line": "#2c3650", "text": "#e8ecf5", "muted": "#98a5c0", "accent": "#2f6fe4",
        "on": "#ffffff", "green": "#66d492", "blue": "#7db4ff", "amber": "#ffc861",
        "red": "#ff8b8b",
    },
    "black": {
        "bg": "#000000", "surface": "#101215", "raised": "#1e2126", "hover": "#2b2f36",
        "line": "#25292f", "text": "#f2f4f5", "muted": "#9aa1a9", "accent": "#35d0a0",
        "on": "#00130c", "green": "#62dba4", "blue": "#79b8ff", "amber": "#ffcb57",
        "red": "#ff8a8a",
    },
    "light": {
        "bg": "#eef1f6", "surface": "#ffffff", "raised": "#e0e6f0", "hover": "#d0d9e8",
        "line": "#cfd7e4", "text": "#1a2131", "muted": "#525d74", "accent": "#2563eb",
        "on": "#ffffff", "green": "#126b35", "blue": "#1d4ed8", "amber": "#854a00",
        "red": "#b01f1f",
    },
    "purple": {
        "bg": "#160e2a", "surface": "#231741", "raised": "#35245e", "hover": "#463179",
        "line": "#3a2a63", "text": "#f1ecff", "muted": "#b3a5d6", "accent": "#7c4df0",
        "on": "#ffffff", "green": "#74dfa6", "blue": "#9cc0ff", "amber": "#ffcf70",
        "red": "#ff93a8",
    },
    "brown": {
        "bg": "#1b1613", "surface": "#28201b", "raised": "#3a2f27", "hover": "#4b3d32",
        "line": "#403329", "text": "#f5ece3", "muted": "#bba899", "accent": "#e59a4c",
        "on": "#1f140a", "green": "#9ed27a", "blue": "#93bfe6", "amber": "#f7cd62",
        "red": "#f59583",
    },
}
DEFAULT = "night"
TICK = 20  # side of a tick box at normal scaling

_colors = dict(THEMES[DEFAULT])


def color(name: str) -> str:
    """A colour of the theme in use."""
    return _colors[name]


def is_dark() -> bool:
    return sum(shapes.rgb(_colors["bg"])) < 3 * 128


def _fonts(root) -> None:
    base = font.nametofont("TkDefaultFont", root)
    size = abs(base.cget("size")) or 10
    unit = 1 if base.cget("size") > 0 else -1  # negative sizes are pixels
    family = base.cget("family")
    for name, factor, weight in (
        ("SaveSyncTitle", 1.7, "bold"), ("SaveSyncHeading", 1.15, "bold"),
        ("SaveSyncBold", 1.0, "bold"), ("SaveSyncSmall", 0.9, "normal"),
        ("SaveSyncSmallBold", 0.9, "bold"),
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


def tick_image(root, ticked: bool):
    """A tick box in the colours of the theme."""
    return tk.PhotoImage(master=root, data=tick_data(round(TICK * scale(root)), ticked))


def tick_data(size: int, ticked: bool) -> bytes:
    if ticked:
        return shapes.tick_box(size, color("accent"), color("accent"), color("on"))
    return shapes.tick_box(size, color("bg"), color("muted"))


def swatch(root, name: str):
    """A dot in the colours of a theme."""
    size, palette = round(16 * scale(root)), THEMES[name]
    data = shapes.box(size, size, size // 2, palette["accent"], palette["bg"], 3)
    return tk.PhotoImage(master=root, data=data)


def dot(root, name: str):
    size = round(10 * scale(root))
    data = shapes.box(size, size, size // 2, color(name))
    return tk.PhotoImage(master=root, data=data)


def decorate(window) -> None:
    """Icon and, on Windows, a title bar that suits the theme."""
    with contextlib.suppress(tk.TclError, OSError):
        data = (Path(__file__).parent / "icon.png").read_bytes()
        window.savesync_icon = tk.PhotoImage(master=window, data=data)
        window.iconphoto(True, window.savesync_icon)
    title_bar(window)


def title_bar(window) -> None:
    if sys.platform == "win32":
        from . import windows

        windows.dark_title_bar(window, is_dark())


def apply(root, name: str = DEFAULT) -> None:
    """Use a theme. Widgets that are not ttk must be built again."""
    _colors.update(THEMES[name])
    c = color
    _fonts(root)
    root.configure(background=c("bg"))
    # The drop-down list of a combobox is a plain Tk widget.
    for option, value in (
        ("background", c("raised")), ("foreground", c("text")),
        ("selectBackground", c("accent")), ("selectForeground", c("on")),
        ("borderWidth", 0),
    ):
        root.option_add(f"*TCombobox*Listbox.{option}", value)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        ".", background=c("bg"), foreground=c("text"), bordercolor=c("line"),
        lightcolor=c("bg"), darkcolor=c("bg"), troughcolor=c("bg"),
        fieldbackground=c("surface"), insertcolor=c("text"),
        selectbackground=c("accent"), selectforeground=c("on"), focuscolor=c("accent"),
    )
    style.configure("Muted.TLabel", foreground=c("muted"))
    style.configure("Title.TLabel", font="SaveSyncTitle")
    style.configure("Heading.TLabel", font="SaveSyncHeading")
    style.configure("Empty.TLabel", foreground=c("muted"), font="SaveSyncHeading")

    images = root.__dict__.setdefault("savesync_images", {})
    factor = scale(root)
    radius = round(9 * factor)

    def shape(fill: str, line: str | None = None, line_width: int = 1):
        size = 2 * radius + 6
        key = (fill, line, line_width)
        if key not in images:
            images[key] = tk.PhotoImage(
                master=root, data=shapes.box(size, size, radius, fill, line, line_width)
            )
        return images[key]

    def element(style_name: str, *pictures) -> str:
        """An element that stretches a picture but keeps its corners."""
        full = f"{name}.{style_name}.shape"
        if full not in style.element_names():
            style.element_create(
                full, "image", *pictures, border=radius + 1, padding=0, sticky="nswe"
            )
        return full

    def clickable(style_name: str, kind: str, normal: str, text: str, padding,
                  line: str | None = None, hover: str | None = None, **options) -> None:
        hover = hover or c("hover")
        focus = c("on") if normal == c("accent") else c("blue")
        pictures = [
            shape(normal, line),
            ("disabled", shape(c("bg"), c("line"))),
            ("selected", "focus", shape(c("accent"), c("on"), 2)),
            ("selected", shape(c("accent"))),
            ("active", shape(hover, line)),
            ("focus", shape(normal, focus, 2)),
        ]
        style.layout(style_name, [(element(style_name, *pictures), {
            "sticky": "nswe", "children": [(f"{kind}.padding", {
                "sticky": "nswe", "children": [(f"{kind}.label", {"sticky": "nswe"})],
            })],
        })])
        style.configure(style_name, foreground=text, padding=padding, **options)
        style.map(
            style_name, background=[],
            foreground=[("disabled", mix(c("muted"), c("bg"), 0.45)), ("selected", c("on"))],
        )

    accent_hover = mix(c("accent"), "#ffffff", 0.14)
    clickable("TButton", "Button", c("raised"), c("text"), (14, 7))
    clickable("Accent.TButton", "Button", c("accent"), c("on"), (20, 8),
              hover=accent_hover, font="SaveSyncBold")
    clickable("Big.TButton", "Button", c("raised"), c("text"), (30, 16),
              font="SaveSyncHeading", anchor="center")
    clickable("Device.TButton", "Button", c("surface"), c("text"), (14, 9),
              line=c("line"), hover=c("raised"), anchor="w")
    clickable("Chip.TRadiobutton", "Radiobutton", c("raised"), c("text"), (13, 5))

    # The page names: a line below the open one.
    height, thick = round(24 * factor), round(3 * factor)
    for line in ("accent", "muted", "bg"):
        key = ("underline", c(line))
        if key not in images:
            images[key] = tk.PhotoImage(
                master=root, data=shapes.underline(height, thick, c(line))
            )
    nav = f"{name}.nav.line"
    if nav not in style.element_names():
        style.element_create(
            nav, "image", images["underline", c("bg")],
            ("selected", images["underline", c("accent")]),
            ("focus", images["underline", c("muted")]),
            ("active", images["underline", c("muted")]),
            border=(0, 0, 0, thick), padding=0, sticky="nswe",
        )
    style.layout("Nav.TRadiobutton", [(nav, {"sticky": "nswe", "children": [
        ("Radiobutton.padding", {"sticky": "nswe", "children": [
            ("Radiobutton.label", {"sticky": "nswe"})]})]})])
    style.configure("Nav.TRadiobutton", foreground=c("muted"), padding=(2, 4, 2, 8),
                    font="SaveSyncHeading")
    style.map("Nav.TRadiobutton", background=[],
              foreground=[("selected", c("text")), ("active", c("text"))])

    field = element(
        "field", shape(c("raised")), ("focus", shape(c("raised"), c("accent"), 2)),
    )
    key = ("arrow", c("text"))
    if key not in images:
        images[key] = tk.PhotoImage(
            master=root, data=shapes.arrow(round(14 * factor), c("text"))
        )
    arrow = f"{name}.arrow"
    if arrow not in style.element_names():
        style.element_create(arrow, "image", images[key], padding=0, sticky="")
    style.layout("TEntry", [(field, {"sticky": "nswe", "children": [
        ("Entry.padding", {"sticky": "nswe", "children": [
            ("Entry.textarea", {"sticky": "nswe"})]})]})])
    style.layout("TCombobox", [(field, {"sticky": "nswe", "children": [
        (arrow, {"side": "right", "sticky": ""}),
        ("Combobox.padding", {"expand": "1", "sticky": "nswe", "children": [
            ("Combobox.textarea", {"sticky": "nswe"})]})]})])
    style.configure("TEntry", padding=(10, 7))
    style.configure("TCombobox", padding=(10, 7), foreground=c("text"))
    style.map("TCombobox", background=[], foreground=[("disabled", c("muted"))])
    style.map("TEntry", background=[("readonly", c("bg"))])
    for name_ in ("TEntry", "TCombobox"):
        # clam greys the selection of an unfocused field.
        style.map(name_, **{
            "selectbackground": [("readonly", c("raised")), ("!focus", c("raised"))],
            "selectforeground": [("readonly", c("text")), ("!focus", c("text"))],
        })

    line = font.nametofont("TkDefaultFont", root).metrics("linespace")
    select = mix(c("surface"), c("accent"), 0.32)
    style.configure("Treeview", background=c("surface"), fieldbackground=c("surface"),
                    foreground=c("text"), borderwidth=0, bordercolor=c("surface"),
                    lightcolor=c("surface"), darkcolor=c("surface"), indent=0,
                    rowheight=max(round(34 * factor), line + 14))
    style.map("Treeview", background=[("selected", select)],
              foreground=[("selected", c("text"))])
    style.configure("Treeview.Heading", background=c("surface"), foreground=c("muted"),
                    relief="flat", padding=(6, 8), bordercolor=c("surface"),
                    lightcolor=c("surface"), darkcolor=c("surface"))
    style.map("Treeview.Heading", background=[("active", c("surface"))])
    # No expander arrow: the list is flat.
    style.layout("Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
        ("Treeitem.image", {"side": "left", "sticky": ""}),
        ("Treeitem.text", {"side": "left", "sticky": ""}),
    ]})])
    style.configure("Treeview.Item", padding=(12, 0))

    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
        "sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    style.configure("Vertical.TScrollbar", background=c("raised"), troughcolor=c("bg"),
                    bordercolor=c("bg"), lightcolor=c("raised"), darkcolor=c("raised"),
                    gripcount=0, arrowsize=10)
    style.map("Vertical.TScrollbar",
              background=[("disabled", c("bg")), ("active", c("hover"))],
              lightcolor=[("disabled", c("bg"))], darkcolor=[("disabled", c("bg"))])
    style.configure("Horizontal.TProgressbar", background=c("accent"),
                    troughcolor=c("surface"), bordercolor=c("surface"),
                    lightcolor=c("accent"), darkcolor=c("accent"), thickness=6)
