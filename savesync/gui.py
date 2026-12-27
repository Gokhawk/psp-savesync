"""Tkinter window. All file work runs in a worker thread.

The window writes only after a confirmation, and only saves that are still
exactly as they were when the user saw them.
"""

import contextlib
import os
import queue
import struct
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

from .backup import Backup, backups_dir, default_backups_dir, list_backups, outdated
from .chooser import ChooserFailed, native_command
from .chooser import run as run_chooser
from .compare import NEEDS_USER, Action, Decision
from .fsops import WriteError
from .gui_text import Texts, detect_language
from .paths import PathError, check_distinct, resolve_savedata, suggest_pc, suggest_psp
from .process import ppsspp_running
from .scan import Save, SaveError, _open_regular, fold_name, scan_savedata
from .session import (
    Session,
    apply_all,
    backup_all,
    backup_candidates,
    backup_chosen,
    confirmed_work,
    delete_backups,
    inspect,
    move_backups_to,
    restore_backup,
    verify_all,
    writing,
)
from .settings import (
    LANGUAGES,
    load_choice,
    load_language,
    load_pc_path,
    save_choice,
    save_pc_path,
)
from .sync import Choice, default_choice, newest_date
from .text import APP_NAME, clean, describe_save, search_key

try:
    import tkinter as tk
    from tkinter import filedialog, ttk

    from . import dialogs, theme
    from .saves_view import MODES, ICON_SIZE, Row, SavesView, Side
except ImportError:
    tk = None

MAX_ICON_BYTES = 1024 * 1024
MAX_ICON_SIDE = 512
CARD_CHECK_SECONDS = 2
KEEP_CHOICES = (1, 2, 3, 5, 10, 20)
PAGES = ("saves", "backups", "settings")
SIDES = ("psp", "pc")
PENDING = {Action.PSP_TO_PC, Action.PC_TO_PSP}
EQUAL = {Action.NONE, Action.RECORD}
FILTERS: dict[str, Callable[[Decision], bool]] = {
    "all": lambda d: True,
    "todo": lambda d: d.action in PENDING,
    "ask": lambda d: d.action in NEEDS_USER,
    "same": lambda d: d.action in EQUAL,
}


def allowed_choices(d: Decision) -> list[Choice]:
    """What the user may pick for this save. Empty: nothing to pick."""
    if d.action is Action.CONFLICT:
        return [Choice.USE_PSP, Choice.USE_PC, Choice.SKIP]
    if d.action in (Action.DELETED_ON_PSP, Action.DELETED_ON_PC):
        keep = Choice.USE_PSP if d.psp else Choice.USE_PC
        return [keep, Choice.DELETE, Choice.SKIP]
    if d.action is Action.PSP_TO_PC:
        return [Choice.USE_PSP, Choice.SKIP]
    if d.action is Action.PC_TO_PSP:
        return [Choice.USE_PC, Choice.SKIP]
    return []


def is_ticked(choice: Choice | None) -> bool:
    return choice not in (None, Choice.SKIP)


def order(d: Decision) -> int:
    """Saves that need attention come first."""
    for n, group in enumerate((NEEDS_USER, PENDING, {Action.SKIP}, EQUAL)):
        if d.action in group:
            return n
    return 4


def short_path(path: str) -> str:
    """A path without its usual end, and with ~ for the home folder."""
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        path = "~" + path[len(home):]
    end = os.path.join(os.sep, "PSP", "SAVEDATA")
    return path[:-len(end)] if path.endswith(end) and len(path) > len(end) else path


def remember(key: str, value: str) -> None:
    # Not worth a message: only a preference is lost.
    with contextlib.suppress(OSError):
        save_choice(key, value)


def read_icon(save: Save | None) -> bytes | None:
    """Read ICON0.PNG if its size is sane. The file is untrusted."""
    if save is None:
        return None
    try:
        for name in os.listdir(save.path):
            if fold_name(name) == "ICON0.PNG":
                with _open_regular(save.path / name) as f:
                    data = f.read(MAX_ICON_BYTES + 1)
                break
        else:
            return None
    except (OSError, SaveError):
        return None
    if len(data) > MAX_ICON_BYTES or len(data) < 24:
        return None
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= MAX_ICON_SIDE and 0 < height <= MAX_ICON_SIDE):
        return None
    return data


class App:
    def __init__(self, root: "tk.Tk", language: str):
        self.root = root
        self.language = language
        self.t = Texts(language)
        self.session: Session | None = None
        self.shown: dict[str, Decision] = {}
        self.choices: dict[str, Choice | None] = {}
        self.marked: set[str] = set()  # ticked, but only to be backed up
        self.images: dict[str, tk.PhotoImage] = {}
        self.backups: dict[str, Backup] = {}
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.is_writing = False
        self.psp_path = tk.StringVar(root)
        self.pc_path = tk.StringVar(root)
        self.status = tk.StringVar(root)
        self.page = tk.StringVar(root, value=PAGES[0])
        self.filter = tk.StringVar(root, value="all")
        self.view_mode = tk.StringVar(root, value=load_choice("view", MODES) or MODES[0])
        self.theme = tk.StringVar(root, value=saved_theme())
        self.language_choice = tk.StringVar(root, value=language)
        self.search = tk.StringVar(root)
        self.search.trace_add("write", lambda *_: self._on_search())
        self.backup_summary = tk.StringVar(root)
        self.backup_path = tk.StringVar(root, value=str(backups_dir()))
        self.keep = tk.StringVar(root, value="5")
        self.damaged: set[str] = set()
        self.chooser: subprocess.Popen | None = None
        self.suggestions = [[str(p) for p in f()] for f in (suggest_psp, suggest_pc)]
        for var, found in zip((self.psp_path, self.pc_path), self.suggestions):
            if len(found) == 1:
                var.set(found[0])
        saved = load_pc_path()
        if saved and os.path.isdir(saved):
            self.pc_path.set(saved)
        self._build()
        for var in (self.psp_path, self.pc_path):
            var.trace_add("write", lambda *_: self._show_devices())
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Without a console, an unexpected error would go unnoticed.
        root.report_callback_exception = lambda _type, error, _trace: self._show_error(error)
        self._timer = root.after(50, self._poll)
        self._closed = threading.Event()
        # Looking for cards can be slow on Windows, so it never blocks the window.
        threading.Thread(target=self._watch_cards, daemon=True).start()

    # Layout

    def _build(self) -> None:
        """Build everything in the current language and theme."""
        t, root = self.t, self.root
        root.title(APP_NAME)
        root.minsize(940, 640)
        self.body = body = ttk.Frame(root, padding=(22, 14, 22, 12))
        body.pack(fill="both", expand=True)
        self.ticks: dict[bool, tk.PhotoImage] = {}
        self.busy_buttons: list[ttk.Widget] = []  # disabled only while working

        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text=APP_NAME, style="Title.TLabel").pack(
            side="left", padx=(0, 26)
        )
        for name in PAGES:
            ttk.Radiobutton(
                header, text=t(f"page_{name}"), value=name, variable=self.page,
                command=self.show_page, style="Nav.TRadiobutton",
            ).pack(side="left", padx=(0, 22), pady=(4, 0))
        self._build_devices(body)

        # Packed before the pages so that a small window never hides it.
        bottom = ttk.Frame(body)
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=140)
        ttk.Label(bottom, textvariable=self.status, style="Muted.TLabel").pack(side="left")

        self.pages = {name: ttk.Frame(body) for name in PAGES}
        self._build_saves(self.pages["saves"])
        self._build_backups(self.pages["backups"])
        self._build_settings(self.pages["settings"])
        self.show_page()
        self._fill()
        self._refresh_backups()
        self._show_counts()
        self._show_devices()
        self._update_buttons()

    def _build_devices(self, body) -> None:
        """Both folders and the button that compares them."""
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(0, 12))
        self.dots = {name: theme.dot(self.root, name) for name in ("green", "muted")}
        self.devices = {}
        for column, side in ((0, "psp"), (2, "pc")):
            row.columnconfigure(column, weight=1, uniform="side")
            button = ttk.Button(
                row, style="Device.TButton", compound="left", width=1,
                command=lambda: self.show_page("settings"),
            )
            button.grid(row=0, column=column, sticky="nsew")
            self.devices[side] = button
        ttk.Label(row, text="⇄", style="Heading.TLabel").grid(row=0, column=1, padx=12)
        self.compare_button = ttk.Button(
            row, text=self.t("compare"), command=self.compare, style="Accent.TButton"
        )
        self.compare_button.grid(row=0, column=3, sticky="ns", padx=(16, 0))
        self.busy_buttons.append(self.compare_button)

    def _show_devices(self) -> None:
        """Show where the saves are and, after comparing, how many there are."""
        for side, var in (("psp", self.psp_path), ("pc", self.pc_path)):
            path = var.get().strip()
            there = bool(path) and os.path.isdir(path)
            if self.session:
                state = self.t("saves_n", n=sum(
                    getattr(d, side) is not None for d in self.session.decisions
                ))
            else:
                state = self.t("connected" if there else "not_found" if path else "no_folder")
            if path:
                state += f"  ·  {clean(short_path(path))}"
            self.devices[side].configure(
                text=f"  {self.t(side)}\n  {state}", image=self.dots["green" if there else "muted"]
            )

    def show_page(self, name: str | None = None) -> None:
        if name:
            self.page.set(name)
        for frame in self.pages.values():
            frame.pack_forget()
        self.pages[self.page.get()].pack(fill="both", expand=True)

    def _rebuild(self) -> None:
        """Build the window again. The comparison and the choices are kept."""
        current, opened = self.view.current, self.view.opened
        self.body.destroy()
        self._build()
        if current is not None and current in {r.key for r in self.view.rows}:
            self.view.current, self.view.opened = current, opened

    def set_language(self, language: str) -> None:
        self.language_choice.set(language)
        if language == self.language:
            return
        self.language, self.t = language, Texts(language)
        self._rebuild()
        remember("language", language)

    def set_theme(self, name: str) -> None:
        self.theme.set(name)
        theme.apply(self.root, name)
        theme.title_bar(self.root)
        self._rebuild()
        remember("theme", name)

    def set_view(self, mode: str) -> None:
        """Show the saves as a list or as cards."""
        self.view_mode.set(mode)
        self.view.set_mode(mode)
        remember("view", mode)

    def _tree(self, parent, columns: dict[str, tuple[str, int]]) -> "ttk.Treeview":
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        names = [c for c in columns if c != "#0"]
        tree = ttk.Treeview(frame, columns=names, show="tree headings", selectmode="extended")
        for name, (text, width) in columns.items():
            tree.heading(name, text=text, anchor="w")
            tree.column(name, width=width, minwidth=60, stretch=True)
        bar = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y", padx=(8, 0))
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def _build_saves(self, page) -> None:
        t = self.t
        actions = ttk.Frame(page)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.sync_button = ttk.Button(
            actions, text=t("sync"), command=self.sync, style="Accent.TButton"
        )
        self.sync_button.pack(side="right")
        self.backup_ticked_button = ttk.Button(
            actions, text=t("backup_ticked"), command=self.backup_ticked
        )
        self.backup_ticked_button.pack(side="right", padx=8, fill="y")
        self.untick_button = ttk.Button(
            actions, text=t("untick_all"), command=self.untick_all
        )
        self.untick_button.pack(side="right", fill="y")
        # Shown only while a listed save needs a choice.
        self.undecided_row = ttk.Frame(actions)
        ttk.Label(self.undecided_row, text=t("for_undecided"), style="Muted.TLabel").pack(
            side="left"
        )
        self.all_buttons = []
        for text, choice in (("all_psp", Choice.USE_PSP), ("all_pc", Choice.USE_PC)):
            button = ttk.Button(
                self.undecided_row, text=t(text), command=lambda c=choice: self.choose_all(c)
            )
            button.pack(side="left", padx=(8, 0))
            self.all_buttons.append(button)
        self.busy_buttons += self.all_buttons

        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, 10))
        self.filter_buttons = {}
        for name in FILTERS:
            chip = ttk.Radiobutton(
                top, value=name, variable=self.filter, command=self._fill,
                style="Chip.TRadiobutton",
            )
            chip.pack(side="left", padx=(0, 8))
            self.filter_buttons[name] = chip
        self._search_box(top)
        self.view = SavesView(
            page, self.view_mode.get(), lambda key: self.images.get(key),
            self._details, self.toggle, self.pick,
        )
        self.view.pack(fill="both", expand=True)
        self.empty = ttk.Label(self.view, style="Empty.TLabel", justify="center")

    def _build_settings(self, page) -> None:
        t = self.t

        def section(title: str) -> "ttk.Frame":
            ttk.Label(page, text=t(title), style="Heading.TLabel").pack(
                anchor="w", pady=(10, 6)
            )
            frame = ttk.Frame(page)
            frame.pack(fill="x")
            return frame

        def chips(title: str, var, options: dict[str, str], act, images=None) -> None:
            frame = section(title)
            for value, text in options.items():
                chip = ttk.Radiobutton(
                    frame, text=text, value=value, variable=var, style="Chip.TRadiobutton",
                    command=lambda v=value: act(v),
                )
                if images:
                    chip.configure(text=f" {text}", image=images[value], compound="left")
                chip.pack(side="left", padx=(0, 8))
                self.busy_buttons.append(chip)

        chips("view", self.view_mode, {m: t(f"view_{m}") for m in MODES}, self.set_view)
        self.swatches = {name: theme.swatch(self.root, name) for name in theme.THEMES}
        chips("theme", self.theme, {n: t(f"theme_{n}") for n in theme.THEMES},
              self.set_theme, self.swatches)
        chips("language", self.language_choice, LANGUAGES, self.set_language)

        paths = section("folders")
        paths.columnconfigure(1, weight=1)
        for row, (side, var, found) in enumerate(
            (("psp", self.psp_path, self.suggestions[0]),
             ("pc", self.pc_path, self.suggestions[1]))
        ):
            ttk.Label(paths, text=t(side)).grid(row=row, column=0, sticky="w", padx=(0, 12))
            box = ttk.Combobox(paths, textvariable=var, values=found)
            box.grid(row=row, column=1, sticky="ew", pady=3)
            if side == "psp":
                self.psp_box = box
            button = ttk.Button(paths, text=t("browse"), command=lambda v=var: self._browse(v))
            button.grid(row=row, column=2, padx=(8, 0), pady=3)
            self.busy_buttons.append(button)
        ttk.Label(paths, text=t("page_backups")).grid(
            row=2, column=0, sticky="w", padx=(0, 12)
        )
        ttk.Entry(paths, textvariable=self.backup_path, state="readonly").grid(
            row=2, column=1, sticky="ew", pady=3
        )
        for column, text, command in (
            (2, "browse", lambda: self._browse(self.backup_path, self.set_backup_folder)),
            (3, "usual_folder", lambda: self.set_backup_folder(None)),
        ):
            button = ttk.Button(paths, text=t(text), command=command)
            button.grid(row=2, column=column, padx=(8, 0), pady=3)
            self.busy_buttons.append(button)
        ttk.Label(page, text=t("folders_note"), style="Muted.TLabel").pack(
            anchor="w", pady=(4, 0)
        )
        ttk.Label(section("keys"), text=t("keys_note"), style="Muted.TLabel").pack(anchor="w")

    def _search_box(self, parent) -> None:
        ttk.Entry(parent, textvariable=self.search, width=24).pack(side="right")
        ttk.Label(parent, text=self.t("search"), style="Muted.TLabel").pack(
            side="right", padx=(0, 8)
        )

    def _build_backups(self, page) -> None:
        t = self.t
        actions = ttk.Frame(page)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.restore_buttons = []
        for side in ("PC", "PSP"):
            button = ttk.Button(
                actions, text=t(f"restore_{side.lower()}"), state="disabled",
                command=lambda s=side: self.restore(s),
            )
            button.pack(side="right", padx=(8, 0))
            self.restore_buttons.append(button)
        self.delete_button = ttk.Button(
            actions, text=t("delete"), command=self.delete_selected, state="disabled"
        )
        self.delete_button.pack(side="right", padx=(8, 0))
        for side in ("PSP", "PC"):
            button = ttk.Button(
                actions, text=t(f"backup_{side.lower()}"),
                command=lambda s=side: self.backup(s),
            )
            button.pack(side="left", padx=(0, 8))
            self.busy_buttons.append(button)

        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, 6))
        self._search_box(top)
        ttk.Label(top, textvariable=self.backup_summary, style="Muted.TLabel").pack(
            side="left"
        )
        tools = ttk.Frame(page)
        tools.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Label(tools, text=t("keep_before")).pack(side="left")
        ttk.Combobox(
            tools, textvariable=self.keep, values=KEEP_CHOICES, width=4, state="readonly"
        ).pack(side="left", padx=8)
        ttk.Label(tools, text=t("keep_after")).pack(side="left")
        for text, command in (("clean_up", self.clean_up), ("verify", self.verify)):
            button = ttk.Button(tools, text=t(text), command=command)
            button.pack(side="left" if text == "clean_up" else "right", padx=(12, 0))
            self.busy_buttons.append(button)
        self.backup_tree = self._tree(
            page,
            {"#0": ("", 44), "date": (t("date"), 150), "game": (t("game"), 310),
             "folder": (t("folder"), 160), "side": (t("side"), 70),
             "size": (t("size"), 80)},
        )
        width = round(44 * theme.scale(self.root))
        self.backup_tree.column("#0", width=width, minwidth=width, stretch=False)
        self.backup_tree.tag_configure("damaged", foreground=theme.color("red"))
        self.backup_tree.bind("<<TreeviewSelect>>", self._on_backup_select)
        self.backup_tree.bind("<Button-1>", self._on_backup_press)

    # Worker thread

    def _run(self, work: Callable[[], object], done: Callable, writes: bool) -> None:
        """Run work in a thread, then call done(result) in the window's thread."""
        self.busy, self.is_writing = True, writes
        self._update_buttons()
        self.progress.pack(side="right")
        self.progress.start(12)

        def target() -> None:
            try:
                result = work()
            except Exception as e:  # shown to the user, never swallowed
                self.events.put(("failed", e))
            else:
                self.events.put(("done", (done, result)))

        # Not a daemon: Python must not exit in the middle of a write.
        threading.Thread(target=target, daemon=False).start()

    def _poll(self) -> None:
        self._timer = self.root.after(50, self._poll)
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "status":
                self._set_status(value)
                continue
            if kind == "cards":
                self._update_cards(value)
                continue
            was_writing = self.is_writing
            self.busy = self.is_writing = False
            self.progress.stop()
            self.progress.pack_forget()
            if kind == "done":
                done, result = value
                done(result)
            else:
                self._set_status("")
                if was_writing:
                    # Some saves may have been written: the list is out of date.
                    self._forget()
                    self._refresh_backups()
                self._show_error(value)
            self._update_buttons()

    # Cards

    def _watch_cards(self) -> None:
        while not self._closed.wait(CARD_CHECK_SECONDS):
            with contextlib.suppress(OSError):
                self.events.put(("cards", [str(p) for p in suggest_psp()]))

    def _update_cards(self, found: list[str]) -> None:
        """Follow cards being plugged in and removed. Never compares by itself."""
        before = self.suggestions[0]
        if self.busy or found == before:
            return  # while busy, the next check reports the change again
        self.suggestions[0] = found
        self.psp_box.configure(values=found)
        current = self.psp_path.get().strip()
        if current in before and current not in found:
            self.psp_path.set("")
            self._forget()
            self._update_buttons()
            self._set_status(self.t("card_removed"))
            current = ""
        new = [path for path in found if path not in before]
        if not current and len(new) == 1:
            self.psp_path.set(new[0])
            self._set_status(self.t("card_found"))

    # Helpers

    def _tell(self, show: Callable, title: str, text: str) -> None:
        show(title, text, parent=self.root, ok=self.t("ok"))

    def _confirm(self, title: str, text: str, ok: str) -> bool:
        return dialogs.askokcancel(
            title, text, parent=self.root, ok=ok, cancel=self.t("cancel")
        )

    def _set_status(self, text: str) -> None:
        self.status.set(clean(text))

    def _show_error(self, error: Exception) -> None:
        text = str(error)
        if isinstance(error, OSError) and error.strerror:
            text = error.strerror
        text = self.t.core(clean(text or type(error).__name__))
        self._tell(dialogs.showerror, self.t("error"), text)

    def _ppsspp_closed(self) -> bool:
        """True if PPSSPP is closed or the user wants to continue anyway."""
        return not ppsspp_running() or self._confirm(
            self.t("running_title"), self.t("running"), self.t("continue")
        )

    def _root_of(self, side: str) -> Path:
        value = (self.psp_path if side == "PSP" else self.pc_path).get().strip()
        if not value:
            raise PathError(self.t("need_path", side=self.t(side.lower())))
        return resolve_savedata(Path(value))

    def set_backup_folder(self, folder: str | None) -> None:
        """Keep new backups in another folder. None: the usual one."""
        if self.busy:
            return
        before = backups_dir()
        if folder is None and before == default_backups_dir():
            return
        psp, pc = self.psp_path.get().strip(), self.pc_path.get().strip()
        cards = [Path(p) for p in (*self.suggestions[0], psp, pc) if p]
        cards = [p for p in cards if p.name.upper() == "SAVEDATA"]
        try:
            place = move_backups_to(Path(folder) if folder else None, cards)
        except (OSError, WriteError) as e:
            self._show_error(e)
            return
        self.backup_path.set(str(place))
        self._refresh_backups()
        if place != before:
            self._tell(dialogs.showinfo, APP_NAME, self.t(
                "backup_folder_set", new=clean(str(place)), old=clean(str(before))
            ))

    def _browse(
        self, var: "tk.StringVar", picked: Callable[[str], None] | None = None
    ) -> None:
        """Let the user choose a folder, by default for var."""
        if self.busy:
            return
        picked = picked or var.set
        start = var.get().strip()

        def with_tk() -> None:
            path = filedialog.askdirectory(
                parent=self.root, mustexist=True, initialdir=start or None
            )
            if path:
                picked(path)

        command = native_command(self.t("choose_folder"), start)
        if command:
            with contextlib.suppress(OSError):
                self.chooser = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
        if self.chooser is None:
            with_tk()
            return
        process = self.chooser

        def work() -> tuple[bool, str | None]:
            try:
                return True, run_chooser(process)
            except ChooserFailed:
                return False, None

        def chosen(result) -> None:
            shown, path = result
            self.chooser = None
            if path:
                picked(path)
            elif not shown:
                with_tk()

        self._run(work, chosen, writes=False)

    def _roots(self) -> tuple[Path, Path]:
        values = [self.psp_path.get().strip(), self.pc_path.get().strip()]
        if not all(values):
            raise PathError(self.t("need_paths"))
        psp, pc = (resolve_savedata(Path(v)) for v in values)
        check_distinct(psp, pc)
        return psp, pc

    def _forget(self) -> None:
        self.session = None
        self.shown, self.choices, self.marked = {}, {}, set()
        self._fill()
        self._show_devices()

    def _update_buttons(self) -> None:
        def state(enabled) -> str:
            return "normal" if enabled and not self.busy else "disabled"

        for button in self.busy_buttons:
            button.configure(state=state(True))
        ticked = sum(
            is_ticked(c) and c is not Choice.RECORD for c in self.choices.values()
        )
        self.sync_button.configure(
            state=state(any(map(is_ticked, self.choices.values()))),
            text=self.t("sync_n", n=ticked) if ticked else self.t("sync"),
        )
        if any(self.shown[row.key].action in NEEDS_USER for row in self.view.rows):
            self.undecided_row.pack(side="left")
        else:
            self.undecided_row.pack_forget()
        marked = len(self._ticked_keys())
        self.untick_button.configure(state=state(marked))
        self.backup_ticked_button.configure(
            state=state(marked),
            text=self.t("backup_ticked_n", n=marked) if marked else self.t("backup_ticked"),
        )
        selected = self.backup_tree.selection()
        for button in self.restore_buttons:
            button.configure(state=state(len(selected) == 1))
        self.delete_button.configure(state=state(selected))

    def _on_close(self) -> None:
        if self.is_writing:
            self._tell(dialogs.showwarning, self.t("busy_title"), self.t("busy"))
            return
        if self.root.grab_current() is not None:
            return  # a message is open and must be answered first
        self.close()

    def close(self) -> None:
        self._closed.set()
        if self.chooser is not None:
            self.chooser.terminate()
        self.root.after_cancel(self._timer)
        self.root.destroy()

    # Compare

    def compare(self) -> None:
        if self.busy:
            return
        try:
            psp, pc = self._roots()
        except (PathError, OSError) as e:
            self._show_error(e)
            return
        self._forget()
        self._set_status(self.t("comparing"))

        def work():
            warnings: list[str] = []
            session = inspect(psp, pc, warnings.append)
            icons = {d.key: read_icon(d.pc) or read_icon(d.psp) for d in session.decisions}
            return session, icons, warnings

        self._run(work, self._compared, writes=False)

    def _compared(self, result) -> None:
        session, icons, warnings = result
        self.session = session
        self._remember_pc(str(session.pc_root))
        self.shown = {d.key: d for d in session.decisions}
        self.page.set("saves")
        self.show_page()
        self.marked = set()
        self.choices = {d.key: default_choice(d, None) for d in session.decisions}
        self.images = {}
        self.view.forget_icons()
        for key, data in icons.items():
            if data:
                try:
                    image = tk.PhotoImage(master=self.root, data=data)
                    width, height = ICON_SIZE
                    factor = max(-(-image.width() // width), -(-image.height() // height))
                    self.images[key] = image.subsample(factor) if factor > 1 else image
                except tk.TclError:
                    continue  # a damaged picture is not worth a message
        self._fill()
        self._show_counts()
        self._show_devices()
        if warnings:
            text = "\n".join(self.t.core(clean(w)) for w in warnings)
            self._tell(dialogs.showwarning, self.t("warning"), text)

    def _remember_pc(self, path: str) -> None:
        saved = load_pc_path()
        found_anyway = saved is None and self.suggestions[1] == [path]
        if path != saved and not found_anyway:
            with contextlib.suppress(OSError):
                save_pc_path(path)

    def _show_counts(self) -> None:
        if self.session is None:
            self._set_status(self.t("ready"))
            return
        actions = [d.action for d in self.session.decisions]
        self._set_status(self.t(
            "compared",
            synced=sum(a in (Action.NONE, Action.RECORD) for a in actions),
            todo=sum(a in (Action.PSP_TO_PC, Action.PC_TO_PSP) for a in actions),
            ask=sum(a in NEEDS_USER for a in actions),
            skipped=actions.count(Action.SKIP),
        ))

    def _outcome(self, key: str) -> tuple[str, str]:
        """What will happen to a save, and the colour that shows it."""
        d, choice = self.shown[key], self.choices[key]
        if not allowed_choices(d):
            if key in self.marked:
                return self.t("only_backup"), "text"
            return self.t(d.action), "red" if d.action is Action.SKIP else "muted"
        if choice is Choice.USE_PSP:
            return self.t(Action.PSP_TO_PC), "green"
        if choice is Choice.USE_PC:
            return self.t(Action.PC_TO_PSP), "blue"
        if choice is Choice.DELETE:
            return self.t("will_delete"), "red"
        if d.action in NEEDS_USER and choice is None:
            return self.t(d.action), "amber"
        return self.t("left_alone"), "muted"

    def _row(self, d: Decision) -> Row:
        save = d.pc or d.psp
        name = clean(d.name)
        reason = "" if d.action in EQUAL else self.t.core(clean(d.reason))
        status, color = self._outcome(d.key)
        return Row(
            d.key, clean((save and save.title) or name),
            f"{name}  ·  {reason}" if reason else name, status, color,
            self._is_ticked(d.key) if self._can_tick(d.key) else None,
        )

    def _side_choice(self, d: Decision, side: str) -> Choice | None:
        """What using this side means. Using an absent side deletes the other copy."""
        if getattr(d, side) is None:
            choice = Choice.DELETE
        else:
            choice = Choice.USE_PSP if side == "psp" else Choice.USE_PC
        return choice if choice in allowed_choices(d) else None

    def _details(self, key: str) -> tuple[str, list[Side]]:
        d = self.shown[key]
        note = self.t("click_side" if allowed_choices(d) else "backup_hint")
        sides = []
        for side in SIDES:
            choice = self._side_choice(d, side)
            sides.append(Side(
                self.t(side), self._describe(getattr(d, side)),
                self.t(choice) if choice else "",
                choice is not None and self.choices[key] is choice,
            ))
        return note, sides

    def _describe(self, save: Save | None) -> list[str]:
        if save is None:
            return [self.t("absent")]
        size = (save.size + 1023) // 1024
        return [*describe_save(save, width=56),
                self.t("clock", size=size, date=newest_date(save))]

    def _tick(self, ticked: bool) -> "tk.PhotoImage":
        if ticked not in self.ticks:  # kept, because Tk does not hold it
            self.ticks[ticked] = theme.tick_image(self.root, ticked)
        return self.ticks[ticked]

    def _can_tick(self, key: str) -> bool:
        """Every row but the leftovers of a save that is gone from both sides."""
        d = self.shown[key]
        return bool(d.psp or d.pc or d.action is Action.SKIP)

    def _is_ticked(self, key: str) -> bool:
        if allowed_choices(self.shown[key]):
            return is_ticked(self.choices[key])
        return key in self.marked

    def _ticked_keys(self) -> list[str]:
        return [key for key in self.shown if self._is_ticked(key)]

    def _on_search(self) -> None:
        self._fill()
        self._fill_backups()

    def _found(self, *texts: str) -> bool:
        wanted = search_key(self.search.get()).split()
        text = search_key(" ".join(texts))
        return all(word in text for word in wanted)

    def _matches(self, d: Decision) -> bool:
        """Whether the list shows this save now."""
        return FILTERS[self.filter.get()](d) and self._found(
            d.name, *(s.title for s in (d.psp, d.pc) if s)
        )

    def _fill(self) -> None:
        """Show the saves that match the filter, those that need a choice first."""
        decisions = [
            d for d in self.shown.values()
            if d.psp or d.pc or d.action is Action.SKIP  # else gone from both sides
        ]
        for name, chip in self.filter_buttons.items():
            chip.configure(text=self.t(f"show_{name}", n=sum(map(FILTERS[name], decisions))))
        decisions = sorted(filter(self._matches, decisions), key=lambda d: (order(d), d.key))
        self.view.show([self._row(d) for d in decisions])
        if decisions:
            self.empty.place_forget()
        else:
            self.empty.configure(text=self.t("no_match" if self.session else "empty"))
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        self._update_buttons()

    def toggle(self, key: str) -> None:
        """Tick or untick one save. Ticking a conflict asks which side to use."""
        d = self.shown[key]
        if self.busy or not self._can_tick(key):
            return
        if not allowed_choices(d):
            self.marked ^= {key}
            self._fill()
        elif is_ticked(self.choices[key]):
            self.set_choice([key], None if d.action in NEEDS_USER else Choice.SKIP)
        elif d.action in NEEDS_USER:
            self.view.open(key)
            self._set_status(self.t("pick_side", name=self._row(d).title))
        else:
            self.set_choice([key], allowed_choices(d)[0])

    def pick(self, key: str, side: int) -> None:
        """Use the left (0) or right (1) side; a second time takes it back."""
        choice = self._side_choice(self.shown[key], SIDES[side])
        if choice is None:
            return
        if self.choices[key] is choice:
            self.toggle(key)
        else:
            self.set_choice([key], choice)

    def choose_all(self, choice: Choice) -> None:
        """Settle every listed save that needs a choice. Never deletes."""
        keys = [row.key for row in self.view.rows]
        self.set_choice([k for k in keys if self.shown[k].action in NEEDS_USER], choice)

    def untick_all(self) -> None:
        """Also unticks what the search hides, so that nothing stays unnoticed."""
        for key in self._ticked_keys():
            self.toggle(key)

    def set_choice(self, keys, choice: Choice | None) -> None:
        if self.busy:
            return
        for key in keys:
            if choice is None or choice in allowed_choices(self.shown[key]):
                self.choices[key] = choice
        self._fill()
        self._show_counts()

    # Sync

    def _summary(self, chosen: Mapping[str, Choice]) -> str:
        t = self.t
        lines = []
        for choice, text in (
            (Choice.USE_PSP, "confirm_to_pc"), (Choice.USE_PC, "confirm_to_psp"),
            (Choice.DELETE, "confirm_delete"),
        ):
            names = [self._full_name(k) for k, c in chosen.items() if c is choice]
            if names:
                lines += [t(text, n=len(names)), *(f"   •  {n}" for n in names), ""]
        hidden = sum(not self._matches(self.shown[k]) for k in chosen)
        if hidden:
            lines.append(t("confirm_hidden", n=hidden))
        undecided = sum(c is None for c in self.choices.values())
        if undecided:
            lines.append(t("confirm_left", n=undecided))
        return "\n".join([*lines, t("confirm_note")])

    def _full_name(self, key: str) -> str:
        """Title and folder: a game may have several saves with one title."""
        row = self._row(self.shown[key])
        name = clean(self.shown[key].name)
        return name if row.title == name else f"{row.title} ({name})"

    def sync(self) -> None:
        if self.busy or self.session is None:
            return
        chosen = {
            key: c for key, c in self.choices.items() if c not in (None, Choice.SKIP)
        }
        visible = {k: c for k, c in chosen.items() if c is not Choice.RECORD}
        if not chosen:
            self._tell(dialogs.showinfo, APP_NAME, self.t("nothing"))
            return
        session, shown = self.session, dict(self.shown)
        # Recording equal saves only updates the history on the PC.
        if visible and not self._confirm(
            self.t("confirm_title"), self._summary(visible), self.t("do_sync")
        ):
            return
        if visible and not self._ppsspp_closed():
            return
        if self.session is not session:
            # The card was removed while a question was open.
            self._show_error(PathError(self.t("card_removed")))
            return
        psp, pc = session.psp_root, session.pc_root
        self._set_status(self.t("writing"))

        def work():
            messages: list[str] = []
            failures: list[str] = []
            written = 0
            with writing(psp, pc, messages.append, messages.append) as session:
                todo, stale = confirmed_work(session, shown, chosen)
                for d in stale:
                    failures.append(f"{clean(d.name)}: {self.t('stale')}")

                def announced():
                    for n, item in enumerate(todo, 1):
                        self.events.put(("status", self.t(
                            "writing_item", n=n, total=len(todo), name=item[0].name
                        )))
                        yield item

                leftover = False
                for d, result in apply_all(session, announced()):
                    if isinstance(result, Exception):
                        failures.append(f"{clean(d.name)}: {self.t.core(clean(str(result)))}")
                    else:
                        written += bool(result.message)
                        leftover |= not result.finished
            if leftover:
                messages.append(self.t("leftover"))
            return written, failures, messages

        self._run(work, self._synced, writes=True)

    def _synced(self, result) -> None:
        written, failures, messages = result
        self._refresh_backups()
        text = self.t("done", ok=written, failed=len(failures))
        extra = [self.t.core(clean(m)) for m in messages]
        if failures:
            text = "\n".join([text, "", *failures, *extra])
            self._tell(dialogs.showwarning, self.t("problems"), text)
        else:
            text = "\n".join([text, self.t("eject"), *extra])
            self._tell(dialogs.showinfo, APP_NAME, text)
        self.compare()

    # Backups

    def _refresh_backups(self) -> None:
        good, bad = list_backups()
        self.backups = {b.id: b for b in good}
        self.damaged &= self.backups.keys()
        size = sum(b.size for b in good) / 1024 / 1024
        text = self.t("backup_total", n=len(good), size=f"{size:.1f}")
        if bad:
            text += " " + self.t("backup_unusable", n=len(bad))
        self.backup_summary.set(text)
        self._fill_backups()

    def _fill_backups(self) -> None:
        self.backup_tree.delete(*self.backup_tree.get_children())
        for b in reversed(self.backups.values()):
            if not self._found(b.name, b.title):
                continue
            s = b.stamp
            date = f"{s[:4]}-{s[4:6]}-{s[6:8]} {s[9:11]}:{s[11:13]}"
            title = clean(b.title or b.name)
            if b.id in self.damaged:
                title = f"{self.t('damaged')}: {title}"
            self.backup_tree.insert("", "end", iid=b.id, values=(
                clean(date), title, clean(b.name), b.side,
                f"{(b.size + 1023) // 1024} KiB",
            ), tags=("damaged",) if b.id in self.damaged else (), image=self._tick(False))
        self._update_buttons()

    def _on_backup_press(self, event) -> str | None:
        """A plain click ticks or unticks a row and keeps the other ticks."""
        tree = self.backup_tree
        row = tree.identify_row(event.y)
        if not row or tree.identify_region(event.x, event.y) not in ("tree", "cell"):
            return None
        tree.focus_set()
        tree.focus(row)
        tree.selection_toggle(row)
        return "break"

    def _on_backup_select(self, _event=None) -> None:
        selected = set(self.backup_tree.selection())
        for row in self.backup_tree.get_children():
            self.backup_tree.item(row, image=self._tick(row in selected))
        self._update_buttons()

    def verify(self) -> None:
        if self.busy:
            return
        backups = list(self.backups.values())

        def work():
            damaged = set()
            for n, (backup, intact) in enumerate(verify_all(backups), 1):
                if not intact:
                    damaged.add(backup.id)
                self.events.put(("status", self.t("verifying", n=n, total=len(backups))))
            return len(backups), damaged

        self._run(work, self._verified, writes=False)

    def _verified(self, result) -> None:
        total, self.damaged = result
        self._refresh_backups()
        text = self.t("verified", n=total, damaged=len(self.damaged))
        self._set_status(text)
        if self.damaged:
            names = [clean(name) for name in sorted(self.damaged)]
            self._tell(dialogs.showwarning, self.t("warning"), "\n".join([text, "", *names]))
        else:
            self._tell(dialogs.showinfo, APP_NAME, text)

    def delete_selected(self) -> None:
        self._delete([self.backups[key] for key in self.backup_tree.selection()])

    def clean_up(self) -> None:
        old = outdated(list(self.backups.values()), int(self.keep.get()))
        if old:
            self._delete(old)
        else:
            self._tell(dialogs.showinfo, APP_NAME, self.t("nothing_old"))

    def _delete(self, backups: list[Backup]) -> None:
        if self.busy or not backups:
            return
        size = sum(b.size for b in backups) / 1024 / 1024
        lines = [self.t("delete_text", n=len(backups), size=f"{size:.1f}"), ""]
        lines += [f"{clean(b.title or b.name)}  ({clean(b.id)})" for b in backups]
        if not self._confirm(
            self.t("delete_title"), "\n".join(lines), self.t("do_delete")
        ):
            return

        def work():
            failures, deleted = [], 0
            for backup, error in delete_backups(backups):
                if error:
                    failures.append(f"{clean(backup.id)}: {self.t.core(clean(str(error)))}")
                else:
                    deleted += 1
            return deleted, failures

        self._run(work, self._deleted, writes=True)

    def _deleted(self, result) -> None:
        deleted, failures = result
        self._refresh_backups()
        text = self.t("deleted", n=deleted)
        self._set_status(text)
        if failures:
            self._tell(
                dialogs.showwarning, self.t("warning"), "\n".join([text, "", *failures])
            )

    def backup(self, side: str) -> None:
        if self.busy:
            return
        try:
            root = self._root_of(side)
        except (PathError, OSError) as e:
            self._show_error(e)
            return

        def find():
            result = scan_savedata(root)
            bad = [p for p in result.problems.values() if p.folder is None]
            return [(side, save) for save in backup_candidates(result)], bad

        text = self.t("backup_text", source=clean(str(root)))
        self._start_backup(self.t("backup_title"), text, find)

    def backup_ticked(self) -> None:
        keys = self._ticked_keys()
        if self.busy or self.session is None or not keys:
            return
        psp, pc = self.session.psp_root, self.session.pc_root
        text = self.t("backup_ticked_text", n=len(keys))
        hidden = sum(not self._matches(self.shown[key]) for key in keys)
        if hidden:
            text += "\n\n" + self.t("confirm_hidden", n=hidden)
        self._start_backup(
            self.t("backup_ticked_title"), text,
            lambda: backup_chosen(keys, scan_savedata(psp), scan_savedata(pc)),
        )

    def _start_backup(self, title: str, text: str, find: Callable) -> None:
        """Ask, then back up what find() returns: (side, save) pairs and problems."""
        if not self._confirm(title, text, self.t("do_backup")):
            return
        self._set_status(self.t("backing_up"))

        def work():
            todo, problems = find()
            failures = [
                f"{clean(p.name)}: {self.t.core(clean(p.reason))}" for p in problems
            ]
            new = old = 0
            for n, (_, save, outcome) in enumerate(backup_all(todo), 1):
                if isinstance(outcome, Exception):
                    failures.append(f"{clean(save.name)}: {self.t.core(clean(str(outcome)))}")
                else:
                    new += outcome[1]
                    old += not outcome[1]
                self.events.put(("status", self.t(
                    "backing_up_item", n=n, total=len(todo), name=save.name
                )))
            return new, old, failures

        self._run(work, self._backed_up, writes=True)

    def _backed_up(self, result) -> None:
        new, old, failures = result
        self._refresh_backups()
        text = self.t("backed_up", new=new, old=old, failed=len(failures))
        self._set_status(text)
        if failures:
            text = "\n".join([text, "", *failures])
            self._tell(dialogs.showwarning, self.t("backup_problems"), text)
        else:
            self._tell(dialogs.showinfo, APP_NAME, text)

    def restore(self, side: str) -> None:
        selected = self.backup_tree.selection()
        if self.busy or len(selected) != 1:
            return
        backup = self.backups[selected[0]]
        try:
            root = self._root_of(side)
        except (PathError, OSError) as e:
            self._show_error(e)
            return
        text = self.t(
            "restore_text", name=clean(backup.title or backup.name),
            id=clean(backup.id), target=clean(str(root)),
        )
        if not self._confirm(self.t("restore_title"), text, self.t("do_restore")):
            return
        if side == "PC" and not self._ppsspp_closed():
            return
        self._forget()
        self._set_status(self.t("writing"))

        def work():
            messages: list[str] = []
            _, finished = restore_backup(backup, root, side, messages.append)
            if not finished:
                messages.append(self.t("leftover"))
            return backup, messages

        self._run(work, self._restored, writes=True)

    def _restored(self, result) -> None:
        backup, messages = result
        self._refresh_backups()
        text = self.t("restored", name=clean(backup.title or backup.name))
        self._set_status(text)
        extra = [self.t.core(clean(m)) for m in messages]
        text = "\n".join([text, self.t("eject"), *extra])
        self._tell(dialogs.showinfo, APP_NAME, text)


def saved_theme() -> str:
    return load_choice("theme", theme.THEMES) or theme.DEFAULT


def ask_language(root: "tk.Tk", chosen: Callable[[str], None]) -> "ttk.Frame":
    """First page: both languages, so that nobody has to read the wrong one."""
    page = ttk.Frame(root)
    page.pack(fill="both", expand=True)
    box = ttk.Frame(page)
    box.place(relx=0.5, rely=0.45, anchor="center")
    ttk.Label(box, text=APP_NAME, style="Title.TLabel").pack(pady=(0, 6))
    ttk.Label(box, text="PSP ↔ PPSSPP", style="Muted.TLabel").pack(pady=(0, 28))
    ttk.Label(box, text="Dilini seç  ·  Choose your language").pack(pady=(0, 16))
    row = ttk.Frame(box)
    row.pack()

    def pick(language: str) -> None:
        page.destroy()
        chosen(language)

    page.buttons = {}
    for code, name in LANGUAGES.items():
        button = ttk.Button(row, text=name, style="Big.TButton", width=10,
                            command=lambda c=code: pick(c))
        button.pack(side="left", padx=8)
        button.bind("<Return>", lambda _e, b=button: b.invoke())
        page.buttons[code] = button
    page.buttons[detect_language()].focus_set()
    return page


def start(root: "tk.Tk", opened: Callable[[App], None] = lambda app: None) -> None:
    """Open the window, asking for the language the first time."""
    theme.apply(root, saved_theme())
    theme.decorate(root)
    root.title(APP_NAME)

    def open_app(language: str) -> None:
        opened(App(root, language))

    def chosen(language: str) -> None:
        remember("language", language)
        open_app(language)

    language = load_language()
    if language:
        open_app(language)
    else:
        ask_language(root, chosen)


def main() -> int:
    texts = Texts(load_language() or detect_language())
    if tk is None:
        print(f"error: {texts('no_tk')}", file=sys.stderr)
        return 2
    if sys.platform == "win32":
        from . import windows

        windows.prepare_process()
    try:
        root = tk.Tk(className="SaveSync")
    except tk.TclError as e:
        print(f"error: {texts('no_display', error=e)}", file=sys.stderr)
        return 2
    factor = theme.scale(root)
    width = min(round(1060 * factor), root.winfo_screenwidth() - 40)
    height = min(round(860 * factor), root.winfo_screenheight() - 120)
    root.geometry(f"{width}x{height}")
    start(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
