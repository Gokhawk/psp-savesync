"""The saves, drawn on a canvas either as a list or as picture cards.

The view knows nothing about syncing: it shows rows and reports clicks.
"""

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import font, ttk

from . import shapes, theme
from .shapes import mix

MODES = ("list", "cards")
ICON_SIZE = (144, 80)  # of ICON0.PNG
SMALL_ICON = (72, 40)


@dataclass(frozen=True)
class Row:
    key: str
    title: str
    subtitle: str
    status: str
    color: str
    ticked: bool | None  # None: no tick box


@dataclass(frozen=True)
class Side:
    title: str
    lines: list[str]
    action: str = ""  # what a click does; empty: nothing
    chosen: bool = False


@dataclass
class Spot:
    """A place that can be clicked."""

    area: tuple[float, float, float, float]
    act: Callable[[], None] | None
    kind: str
    key: str
    item: int | None = None
    normal: object = None
    hover: object = None

    def contains(self, x: float, y: float) -> bool:
        left, top, right, bottom = self.area
        return left <= x < right and top <= y < bottom


class SavesView(ttk.Frame):
    def __init__(
        self, parent, mode: str, icons: Callable[[str], "tk.PhotoImage | None"],
        details: Callable[[str], tuple[str, list[Side]]],
        toggle: Callable[[str], None], pick: Callable[[str, int], None],
    ):
        super().__init__(parent)
        self.mode, self.icons, self.details = mode, icons, details
        self.toggle, self.pick = toggle, pick
        self.rows: list[Row] = []
        self.current: str | None = None
        self.opened = False
        self.spots: list[Spot] = []
        self.places: dict[str, tuple[float, float]] = {}
        self.columns = 1
        self._images: dict[tuple, tk.PhotoImage] = {}
        self._under: Spot | None = None
        self._pressed: Spot | None = None
        self._pending: str | None = None
        self._see_current = False
        self._size = (0, 0)
        self.factor = theme.scale(self)
        self.fonts = {
            name: font.nametofont(full, self) for name, full in (
                ("normal", "TkDefaultFont"), ("bold", "SaveSyncBold"),
                ("small", "SaveSyncSmall"), ("small bold", "SaveSyncSmallBold"),
            )
        }
        self.lines = {name: f.metrics("linespace") for name, f in self.fonts.items()}

        canvas = self.canvas = tk.Canvas(
            self, background=theme.color("bg"), highlightthickness=0, takefocus=True,
            width=100, height=100, yscrollincrement=1,
        )
        bar = ttk.Scrollbar(self, command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y", padx=(8, 0))
        canvas.pack(side="left", fill="both", expand=True)
        canvas.bind("<Configure>", self._on_resize)
        canvas.bind("<Motion>", self._on_motion)
        canvas.bind("<Leave>", lambda _e: self._point_at(None))
        canvas.bind("<Button-1>", self._on_press)
        canvas.bind("<ButtonRelease-1>", self._on_release)
        canvas.bind("<MouseWheel>", lambda e: self._wheel(-1 if e.delta > 0 else 1))
        canvas.bind("<Button-4>", lambda _e: self._wheel(-1))
        canvas.bind("<Button-5>", lambda _e: self._wheel(1))
        for event in ("<FocusIn>", "<FocusOut>"):
            canvas.bind(event, lambda _e: self.redraw())
        for event, step in (
            ("<Up>", lambda: -self.columns), ("<Down>", lambda: self.columns),
            ("<Left>", lambda: -1), ("<Right>", lambda: 1),
            ("<Prior>", lambda: -5 * self.columns), ("<Next>", lambda: 5 * self.columns),
            ("<Home>", lambda: -len(self.rows)), ("<End>", lambda: len(self.rows)),
        ):
            canvas.bind(event, lambda _e, s=step: self._move(s()))
        canvas.bind("<space>", lambda _e: self._on_current(self.toggle))
        canvas.bind("<Return>", lambda _e: self._on_current(self.open_or_close))
        for number in (1, 2):
            canvas.bind(f"<Key-{number}>", lambda _e, n=number: self._on_current(
                lambda key: self.pick(key, n - 1)
            ))
        self.bind("<Destroy>", self._on_destroy)

    # Content

    def show(self, rows: list[Row]) -> None:
        if [r.key for r in rows] != [r.key for r in self.rows]:
            self.canvas.yview_moveto(0)
        self.rows = rows
        if self.current not in {r.key for r in rows}:
            self.current, self.opened = None, False
        self.redraw()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._see_current = True
        self.redraw()

    def open(self, key: str) -> None:
        self.current, self.opened, self._see_current = key, True, True
        self.redraw()

    def open_or_close(self, key: str) -> None:
        if self.opened and self.current == key:
            self.opened = False
            self.redraw()
        else:
            self.open(key)

    def redraw(self) -> None:
        """Draw once, after all changes of the current event."""
        if self._pending is None:
            self._pending = self.after_idle(self._draw)

    # Input

    def _on_destroy(self, event) -> None:
        if event.widget is self and self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None

    def _on_resize(self, event) -> None:
        if (event.width, event.height) != self._size:
            self._size = (event.width, event.height)
            self.redraw()

    def _wheel(self, direction: int) -> None:
        self.canvas.yview_scroll(round(direction * 70 * self.factor), "units")

    def _spot(self, event) -> Spot | None:
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        return next((s for s in reversed(self.spots) if s.contains(x, y)), None)

    def _point_at(self, spot: Spot | None) -> None:
        if spot is self._under:
            return
        for old, picture in ((self._under, "normal"), (spot, "hover")):
            if old and old.item:
                self.canvas.itemconfigure(old.item, image=getattr(old, picture))
        self._under = spot
        self.canvas.configure(cursor="hand2" if spot and spot.act else "")

    def _on_motion(self, event) -> None:
        self._point_at(self._spot(event))

    def _on_press(self, event) -> None:
        self.canvas.focus_set()
        self._pressed = self._spot(event)

    def _on_release(self, event) -> None:
        # Compared by meaning: gaining the focus may have drawn everything again.
        before, self._pressed, now = self._pressed, None, self._spot(event)
        same = before and now and (before.kind, before.key) == (now.kind, now.key)
        if same and now.act:
            now.act()

    def _on_current(self, act: Callable[[str], None]) -> str:
        if self.current is not None:
            act(self.current)
        return "break"

    def _move(self, step: int) -> str:
        keys = [r.key for r in self.rows]
        if keys:
            if self.current in keys:
                goal = keys.index(self.current) + step
                if 0 <= goal < len(keys) or abs(step) > self.columns or abs(step) == 1:
                    self.current = keys[max(0, min(len(keys) - 1, goal))]
            else:
                self.current = keys[0]
            self._see_current = True
            self.redraw()
        return "break"

    # Drawing

    def _px(self, value: float) -> int:
        return round(value * self.factor)

    def _image(self, key: tuple, make: Callable[[], bytes]) -> "tk.PhotoImage":
        if key not in self._images:
            self._images[key] = tk.PhotoImage(master=self, data=make())
        return self._images[key]

    def _box_image(self, width, height, radius, fill, line=None, line_width=1):
        key = (int(width), int(height), radius, fill, line, line_width)
        return self._image(key, lambda: shapes.box(*key))

    def _put(self, x, y, image) -> int:
        return self.canvas.create_image(int(x), int(y), anchor="nw", image=image)

    def _text(self, x, y, text, color, kind="normal", anchor="nw", width=None) -> int:
        used = self.fonts[kind]
        size = used.measure(text)
        if width is not None and size > width:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                if used.measure(text[:middle].rstrip() + "…") <= width:
                    low = middle
                else:
                    high = middle - 1
            text = text[:low].rstrip() + "…"
            size = used.measure(text)
        self.canvas.create_text(
            int(x), int(y), text=text, fill=color, font=used, anchor=anchor
        )
        return size

    def _row_box(self, row: Row, x, y, width, height) -> None:
        """The background of a save. A click opens or closes it."""
        c = theme.color
        current = row.key == self.current
        marked = current and (self.opened or self.canvas.focus_get() is self.canvas)
        line = c("accent") if marked else c("line")
        normal, hover = (
            self._box_image(width, height, self._px(12), fill, line, self._px(2) if marked else 1)
            for fill in (c("surface"), mix(c("surface"), c("raised"), 0.55))
        )
        self.spots.append(Spot(
            (x, y, x + width, y + height), lambda: self.open_or_close(row.key),
            "row", row.key, self._put(x, y, normal), normal, hover,
        ))
        self.places[row.key] = (y, y + height)

    def _tick(self, row: Row, x, y) -> None:
        if row.ticked is None:
            return
        size = self._px(theme.TICK)
        image = self._image(
            ("tick", row.ticked, size), lambda: theme.tick_data(size, row.ticked)
        )
        self._put(x, y, image)
        spare = self._px(8)  # easier to hit than its picture
        self.spots.append(Spot(
            (x - spare, y - spare, x + size + spare, y + size + spare),
            lambda: self.toggle(row.key), "tick", row.key,
        ))

    def _icon(self, row: Row, x, y, size: tuple[int, int]) -> None:
        """The icon of the save, centred, or the first letter of its title."""
        width, height = (self._px(v) for v in size)
        icon = self.icons(row.key)
        if icon is None:
            fill = theme.color("raised")
            self._put(x, y, self._box_image(width, height, self._px(6), fill))
            self._text(x + width // 2, y + height // 2, row.title[:1].upper(),
                       theme.color("muted"), "bold", "center")
            return
        key = ("icon", row.key, size)
        if key not in self._images:
            shrink = max(1, -(-icon.width() // width), -(-icon.height() // height))
            grow = max(1, min(width // icon.width(), height // icon.height()))
            self._images[key] = icon.subsample(shrink) if shrink > 1 else icon.zoom(grow)
        image = self._images[key]
        self._put(x + (width - image.width()) // 2, y + (height - image.height()) // 2, image)

    def forget_icons(self) -> None:
        self._images = {k: v for k, v in self._images.items() if k[0] != "icon"}

    def _pill(self, row: Row, x, y, right: bool = False, width: int | None = None) -> int:
        """What will happen to the save. Returns the width."""
        height = self.lines["small bold"] + self._px(8)
        pad, color = self._px(10), theme.color(row.color)
        size = self.fonts["small bold"].measure(row.status) + 2 * pad
        size = min(size, width) if width else size
        x -= size if right else 0
        fill = mix(theme.color("surface"), color, 0.16)
        self._put(x, y, self._box_image(size, height, height // 2, fill))
        self._text(x + pad, y + height // 2, row.status, color, "small bold", "w",
                   size - 2 * pad + 1)
        return size

    def _draw(self) -> None:
        self._pending = None
        canvas = self.canvas
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 200:
            return  # not on the screen yet
        if len(self._images) > 2000:
            self._images.clear()
        canvas.delete("all")
        self._under = None
        self.spots, self.places = [], {}
        end = (self._draw_cards if self.mode == "cards" else self._draw_list)(width)
        canvas.configure(scrollregion=(0, 0, width, max(end, height)))
        if self._see_current and self.current in self.places:
            self._scroll_to(*self.places[self.current], height)
        self._see_current = False
        self._point_at(None)
        canvas.configure(cursor="")

    def _scroll_to(self, top: float, bottom: float, height: int) -> None:
        now = self.canvas.canvasy(0)
        if top < now or bottom - top > height:
            step = top - now
        elif bottom > now + height:
            step = bottom - now - height
        else:
            return
        self.canvas.yview_scroll(round(step), "units")

    def _draw_list(self, width: int) -> int:
        c, px = theme.color, self._px
        self.columns = 1
        text_height = self.lines["bold"] + self.lines["small"] + px(3)
        closed = max(px(SMALL_ICON[1]), text_height) + px(18)
        y = 0
        for row in self.rows:
            opened = self.opened and row.key == self.current
            details = self._measure(row.key) if opened else None
            height = closed + (details[0] + px(14) if details else 0)
            self._row_box(row, 0, y, width, height)
            self._tick(row, px(16), y + (closed - px(theme.TICK)) // 2)
            x = px(52)
            self._icon(row, x, y + (closed - px(SMALL_ICON[1])) // 2, SMALL_ICON)
            x += px(SMALL_ICON[0] + 14)
            self._text(width - px(20), y + closed // 2, "▴" if opened else "▾",
                       c("muted"), "small", "center")
            pill = self._pill(
                row, width - px(38), y + (closed - self.lines["small bold"] - px(8)) // 2, True
            )
            room = width - px(38) - pill - px(14) - x
            top = y + (closed - text_height) // 2
            self._text(x, top, row.title, c("text"), "bold", width=room)
            self._text(x, top + self.lines["bold"] + px(3), row.subtitle, c("muted"),
                       "small", width=room)
            if details:
                self._draw_details(row.key, details, px(16), y + closed, width - px(32))
            y += height + px(8)
        return y

    def _draw_cards(self, width: int) -> int:
        c, px = theme.color, self._px
        gap, pad = px(12), px(10)
        least = px(ICON_SIZE[0]) + 2 * pad
        self.columns = columns = max(1, (width + gap) // (least + gap))
        card = (width - gap * (columns - 1)) // columns
        pill = self.lines["small bold"] + px(8)
        height = pad + px(ICON_SIZE[1]) + px(8) + self.lines["bold"] + px(6) + pill + pad
        y = 0
        for start in range(0, len(self.rows), columns):
            opened = None
            for n, row in enumerate(self.rows[start:start + columns]):
                x = n * (card + gap)
                self._row_box(row, x, y, card, height)
                self._icon(row, x + (card - px(ICON_SIZE[0])) // 2, y + pad, ICON_SIZE)
                self._tick(row, x + px(8), y + px(8))
                top = y + pad + px(ICON_SIZE[1]) + px(8)
                self._text(x + pad, top, row.title, c("text"), "bold", width=card - 2 * pad)
                self._pill(row, x + pad, top + self.lines["bold"] + px(6),
                           width=card - 2 * pad)
                if self.opened and row.key == self.current:
                    opened = row
            y += height + gap
            if opened:  # across the whole width, below its line of cards
                details = self._measure(opened.key)
                title = self.lines["bold"] + px(8)
                size = details[0] + title + px(28)
                self._put(0, y, self._box_image(
                    width, size, px(12), c("surface"), c("accent"), px(2)
                ))
                self._text(px(16), y + px(14), f"{opened.title}  ·  {opened.subtitle}",
                           c("text"), "bold", width=width - px(32))
                self._draw_details(
                    opened.key, details, px(16), y + px(14) + title, width - px(32)
                )
                self.places[opened.key] = (self.places[opened.key][0], y + size)
                y += size + gap
        return y

    def _measure(self, key: str) -> tuple[int, int, str, list[Side]]:
        """Height of the details, height of a side, and their texts."""
        note, sides = self.details(key)
        lines = max(len(side.lines) for side in sides)
        side_height = (
            self._px(22) + self.lines["small bold"] + self._px(4)
            + self.lines["normal"] * lines + self._px(8) + self.lines["small bold"]
        )
        return self.lines["small"] + self._px(8) + side_height, side_height, note, sides

    def _draw_details(self, key: str, details, x: int, y: int, width: int) -> None:
        c, px = theme.color, self._px
        _total, height, note, sides = details
        self._text(x, y, note, c("muted"), "small", width=width)
        y += self.lines["small"] + px(8)
        gap = px(12)
        size = (width - gap) // 2
        for n, side in enumerate(sides):
            left = x + n * (size + gap)
            fill = mix(c("surface"), c("accent"), 0.2) if side.chosen else c("bg")
            line = c("accent") if side.chosen else c("line")
            normal, hover = (
                self._box_image(size, height, px(10), f, line, px(2) if side.chosen else 1)
                for f in (fill, mix(fill, c("accent"), 0.12))
            )
            item = self._put(left, y, normal)
            # Without an action, a click must not reach the row below and close it.
            self.spots.append(Spot(
                (left, y, left + size, y + height),
                (lambda n=n: self.pick(key, n)) if side.action else None,
                f"side {n}", key, item, normal, hover if side.action else normal,
            ))
            inner, top = size - px(28), y + px(11)
            self._text(left + px(14), top, side.title, c("muted"), "small bold", width=inner)
            top += self.lines["small bold"] + px(4)
            for text in side.lines:
                self._text(left + px(14), top, text, c("text"), width=inner)
                top += self.lines["normal"]
            if side.action:
                mark = "✓  " if side.chosen else "○  "
                self._text(
                    left + px(14), y + height - px(11), mark + side.action,
                    c("text") if side.chosen else c("blue"), "small bold", "sw", inner,
                )
