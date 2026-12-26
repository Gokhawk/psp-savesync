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

from .backup import Backup, list_backups, outdated
from .chooser import ChooserFailed, native_command
from .chooser import run as run_chooser
from .compare import NEEDS_USER, Action, Decision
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
    restore_backup,
    verify_all,
    writing,
)
from .settings import (
    LANGUAGES,
    load_language,
    load_pc_path,
    save_language,
    save_pc_path,
)
from .sync import Choice, default_choice, newest_date
from .text import clean, describe_save, search_key

try:
    import tkinter as tk
    from tkinter import filedialog, ttk

    from . import dialogs, theme
except ImportError:
    tk = None

MAX_ICON_BYTES = 1024 * 1024
MAX_ICON_SIDE = 512
ICON_WIDTH = 72
CARD_CHECK_SECONDS = 2
PANEL_LINES = 4
KEEP_CHOICES = (1, 2, 3, 5, 10, 20)
HIDDEN = {Action.NONE, Action.RECORD, Action.IGNORE}
TAGS = {
    Action.PSP_TO_PC: "to_pc",
    Action.PC_TO_PSP: "to_psp",
    Action.SKIP: "skipped",
    **dict.fromkeys(NEEDS_USER, "ask"),
    **dict.fromkeys(HIDDEN, "dim"),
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


def remember_language(language: str) -> None:
    # Not worth a message: the question is simply asked again next time.
    with contextlib.suppress(OSError):
        save_language(language)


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
        self.ticks: dict[tuple, tk.PhotoImage] = {}
        self.pressed = ("", "")
        self.backups: dict[str, Backup] = {}
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.is_writing = False
        self.psp_path = tk.StringVar(root)
        self.pc_path = tk.StringVar(root)
        self.status = tk.StringVar(root)
        self.details = tk.StringVar(root)
        self.panels = {side: tk.StringVar(root) for side in ("psp", "pc")}
        self.search = tk.StringVar(root)
        self.search.trace_add("write", lambda *_: self._on_search())
        self.backup_summary = tk.StringVar(root)
        self.keep = tk.StringVar(root, value="5")
        self.damaged: set[str] = set()
        self.chooser: subprocess.Popen | None = None
        self.show_all = tk.BooleanVar(root, value=False)
        self.suggestions = [[str(p) for p in f()] for f in (suggest_psp, suggest_pc)]
        for var, found in zip((self.psp_path, self.pc_path), self.suggestions):
            if len(found) == 1:
                var.set(found[0])
        saved = load_pc_path()
        if saved and os.path.isdir(saved):
            self.pc_path.set(saved)
        self._build()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Without a console, an unexpected error would go unnoticed.
        root.report_callback_exception = lambda _type, error, _trace: self._show_error(error)
        self._timer = root.after(50, self._poll)
        self._closed = threading.Event()
        # Looking for cards can be slow on Windows, so it never blocks the window.
        threading.Thread(target=self._watch_cards, daemon=True).start()

    # Layout

    def _build(self) -> None:
        """Build everything in the current language."""
        t, root = self.t, self.root
        root.title("SaveSync")
        root.minsize(940, 640)
        self.body = body = ttk.Frame(root, padding=(18, 14, 18, 12))
        body.pack(fill="both", expand=True)

        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="SaveSync", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=t("subtitle"), style="Muted.TLabel").pack(
            side="left", padx=(12, 0), pady=(8, 0)
        )
        self.language_buttons = []
        for code, name in reversed(LANGUAGES.items()):
            on = code == self.language
            button = ttk.Button(
                header, text=name, command=lambda c=code: self.set_language(c),
                style="LanguageOn.TButton" if on else "Language.TButton",
            )
            button.pack(side="right", padx=(4, 0))
            self.language_buttons.append(button)

        paths = ttk.Frame(body, style="Card.TFrame", padding=14)
        paths.pack(fill="x", pady=(0, 12))
        paths.columnconfigure(1, weight=1)
        self.browse_buttons = []
        for row, (label, var, found) in enumerate(
            ((t("psp"), self.psp_path, self.suggestions[0]),
             (t("pc"), self.pc_path, self.suggestions[1]))
        ):
            ttk.Label(paths, text=label, style="Card.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 12)
            )
            box = ttk.Combobox(paths, textvariable=var, values=found)
            box.grid(row=row, column=1, sticky="ew", pady=3)
            if var is self.psp_path:
                self.psp_box = box
            button = ttk.Button(
                paths, text=t("browse"), command=lambda v=var: self._browse(v)
            )
            button.grid(row=row, column=2, padx=(8, 0), pady=3)
            self.browse_buttons.append(button)
        self.compare_button = ttk.Button(
            paths, text=t("compare"), command=self.compare, style="Accent.TButton"
        )
        self.compare_button.grid(
            row=0, column=3, rowspan=2, sticky="ns", padx=(8, 0), pady=3
        )

        # Packed before the tabs so that a small window never hides it.
        bottom = ttk.Frame(body)
        bottom.pack(side="bottom", fill="x", pady=(10, 0))
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=140)
        ttk.Label(bottom, textvariable=self.status, style="Muted.TLabel").pack(side="left")

        tabs = ttk.Notebook(body)
        tabs.pack(fill="both", expand=True)
        self.tabs = tabs
        self._build_saves(tabs)
        self._build_backups(tabs)
        self._fill()
        self._refresh_backups()
        self._show_counts()
        self._update_buttons()

    def set_language(self, language: str) -> None:
        """Rebuild the window. The comparison and the choices are kept."""
        if self.busy or language == self.language:
            return
        self.language, self.t = language, Texts(language)
        tab = self.tabs.index("current")
        self.body.destroy()
        self._build()
        self.tabs.select(tab)
        remember_language(language)

    def _tree(self, parent, style: str, columns: dict[str, tuple[str, int]], show: str):
        frame = ttk.Frame(parent, style="Card.TFrame")
        frame.pack(fill="both", expand=True)
        names = [c for c in columns if c != "#0"]
        tree = ttk.Treeview(
            frame, columns=names, show=show, style=style, selectmode="browse"
        )
        for name, (text, width) in columns.items():
            tree.heading(name, text=text, anchor="w")
            tree.column(name, width=width, minwidth=60, stretch=True)
        bar = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def _build_saves(self, tabs) -> None:
        t = self.t
        page = ttk.Frame(tabs, padding=12, style="Card.TFrame")
        tabs.add(page, text=t("tab_saves"))

        actions = ttk.Frame(page, style="Card.TFrame")
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Label(actions, text=t("for_undecided"), style="Card.TLabel").pack(side="left")
        self.all_buttons = []
        for text, choice in (("all_psp", Choice.USE_PSP), ("all_pc", Choice.USE_PC)):
            button = ttk.Button(
                actions, text=t(text), command=lambda c=choice: self.choose_all(c)
            )
            button.pack(side="left", padx=(8, 0))
            self.all_buttons.append(button)
        self.sync_button = ttk.Button(
            actions, text=t("sync"), command=self.sync, state="disabled",
            style="Accent.TButton",
        )
        self.sync_button.pack(side="right")
        self.backup_ticked_button = ttk.Button(
            actions, text=t("backup_ticked"), command=self.backup_ticked
        )
        self.backup_ticked_button.pack(side="right", padx=8)
        panels = ttk.Frame(page, style="Card.TFrame")
        panels.pack(side="bottom", fill="x", pady=(6, 0))
        for column, side in enumerate(("psp", "pc")):
            panels.columnconfigure(column, weight=1, uniform="side")
            box = ttk.Frame(panels, style="Panel.TFrame", padding=(12, 8))
            box.grid(row=0, column=column, sticky="nsew", padx=(0, 8) if column == 0 else 0)
            ttk.Label(box, text=t(side), style="PanelTitle.TLabel").pack(anchor="w")
            ttk.Label(box, textvariable=self.panels[side], style="Panel.TLabel").pack(anchor="w")
        ttk.Label(page, textvariable=self.details, style="CardMuted.TLabel").pack(
            side="bottom", fill="x", pady=(8, 0)
        )
        top = ttk.Frame(page, style="Card.TFrame")
        top.pack(fill="x", pady=(0, 6))
        ttk.Checkbutton(
            top, text=t("show_all"), variable=self.show_all, command=self._fill
        ).pack(side="left")
        self.untick_button = ttk.Button(
            top, text=t("untick_all"), command=self.untick_all
        )
        self.untick_button.pack(side="left", padx=(24, 0))
        self._search_box(top)
        self.tree = self._tree(
            page, "Saves.Treeview",
            {"#0": (t("game"), 320), "folder": (t("folder"), 140),
             "status": (t("status"), 270), "todo": (t("todo"), 210)},
            "tree headings",
        )
        self.tree.tag_configure("ask", background=theme.ASK_BG, foreground=theme.AMBER)
        self.tree.tag_configure("to_pc", foreground=theme.GREEN)
        self.tree.tag_configure("to_psp", foreground=theme.BLUE)
        self.tree.tag_configure("skipped", foreground=theme.RED)
        self.tree.tag_configure("dim", foreground=theme.MUTED)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-1>", self._on_press)
        self.tree.bind("<ButtonRelease-1>", self._on_release)
        self.tree.bind("<Motion>", self._on_motion)
        self.tree.bind("<space>", lambda _e: self._on_key(self.toggle))
        self.tree.bind("<Return>", lambda _e: self._on_key(self._open_menu))
        self.menu = tk.Menu(
            page, tearoff=False, background=theme.RAISED, foreground=theme.TEXT,
            activebackground=theme.ACCENT, activeforeground="#ffffff", borderwidth=1,
            activeborderwidth=4, relief="flat",
        )
        self.empty = ttk.Label(self.tree, style="Empty.TLabel", justify="center")

    def _search_box(self, parent) -> None:
        ttk.Entry(parent, textvariable=self.search, width=24).pack(side="right")
        ttk.Label(parent, text=self.t("search"), style="CardMuted.TLabel").pack(
            side="right", padx=(0, 8)
        )

    def _build_backups(self, tabs) -> None:
        t = self.t
        page = ttk.Frame(tabs, padding=12, style="Card.TFrame")
        tabs.add(page, text=t("tab_backups"))
        actions = ttk.Frame(page, style="Card.TFrame")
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
        self.backup_buttons = []
        for side in ("PSP", "PC"):
            button = ttk.Button(
                actions, text=t(f"backup_{side.lower()}"),
                command=lambda s=side: self.backup(s),
            )
            button.pack(side="left", padx=(0, 8))
            self.backup_buttons.append(button)

        top = ttk.Frame(page, style="Card.TFrame")
        top.pack(fill="x", pady=(0, 6))
        self._search_box(top)
        ttk.Label(top, textvariable=self.backup_summary, style="CardMuted.TLabel").pack(
            side="left"
        )
        tools = ttk.Frame(page, style="Card.TFrame")
        tools.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Label(tools, text=t("keep_before"), style="Card.TLabel").pack(side="left")
        ttk.Combobox(
            tools, textvariable=self.keep, values=KEEP_CHOICES, width=4, state="readonly"
        ).pack(side="left", padx=8)
        ttk.Label(tools, text=t("keep_after"), style="Card.TLabel").pack(side="left")
        for text, command in (("clean_up", self.clean_up), ("verify", self.verify)):
            button = ttk.Button(tools, text=t(text), command=command)
            button.pack(side="left" if text == "clean_up" else "right", padx=(12, 0))
            self.backup_buttons.append(button)
        self.backup_tree = self._tree(
            page, "Backups.Treeview",
            {"#0": ("", 44), "date": (t("date"), 150), "game": (t("game"), 310),
             "folder": (t("folder"), 160), "side": (t("side"), 70),
             "size": (t("size"), 80)},
            "tree headings",
        )
        self.backup_tree.configure(selectmode="extended")
        width = theme.tick_width(self.root) + 12
        self.backup_tree.column("#0", width=width, minwidth=width, stretch=False)
        self.backup_tree.tag_configure("damaged", foreground=theme.RED)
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

    def _browse(self, var: "tk.StringVar") -> None:
        if self.busy:
            return
        start = var.get().strip()

        def with_tk() -> None:
            path = filedialog.askdirectory(
                parent=self.root, mustexist=True, initialdir=start or None
            )
            if path:
                var.set(path)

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
                var.set(path)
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

    def _update_buttons(self) -> None:
        def state(enabled) -> str:
            return "normal" if enabled and not self.busy else "disabled"

        self.compare_button.configure(state=state(True))
        for button in (
            *self.language_buttons, *self.browse_buttons, *self.backup_buttons
        ):
            button.configure(state=state(True))
        ticked = sum(
            is_ticked(c) and c is not Choice.RECORD for c in self.choices.values()
        )
        self.sync_button.configure(
            state=state(any(map(is_ticked, self.choices.values()))),
            text=self.t("sync_n", n=ticked) if ticked else self.t("sync"),
        )
        undecided = any(
            self.shown[key].action in NEEDS_USER for key in self.tree.get_children()
        )
        for button in self.all_buttons:
            button.configure(state=state(undecided))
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
        self._on_select()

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
        self.marked = set()
        self.choices = {d.key: default_choice(d, None) for d in session.decisions}
        self.images, self.ticks = {}, {}
        for key, data in icons.items():
            if data:
                try:
                    image = tk.PhotoImage(master=self.root, data=data)
                    factor = -(-image.width() // ICON_WIDTH)
                    self.images[key] = image.subsample(max(1, factor))
                except tk.TclError:
                    continue  # a damaged picture is not worth a message
        self._fill()
        self._show_counts()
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

    def _status_text(self, d: Decision) -> str:
        text = self.t(d.action)
        if d.reason and d.action is not Action.RECORD:
            text += f" ({self.t.core(clean(d.reason))})"
        return text

    def _todo_text(self, key: str) -> str:
        d = self.shown[key]
        if not allowed_choices(d):
            if key in self.marked:
                return self.t("only_backup")
            same = d.action in (Action.NONE, Action.RECORD)
            return self.t("nothing_to_do") if same else ""
        choice = self.choices[key]
        return (self.t(choice) if choice else self.t("undecided")) + "  ▾"

    def _tick(self, ticked: bool | None, key: str | None = None, width: int = 0):
        """The picture at the start of a row. Kept, because Tk does not hold it."""
        icon = self.images.get(key)
        cached = (key if icon else None, ticked, width)
        if cached not in self.ticks:
            self.ticks[cached] = theme.tick_image(self.root, ticked, icon, width)
        return self.ticks[cached]

    def _save_tick(self, key: str):
        ticked = self._is_ticked(key) if self._can_tick(key) else None
        return self._tick(ticked, key, ICON_WIDTH)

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

    def _show_row(self, key: str) -> None:
        if self.tree.exists(key):
            self.tree.set(key, "todo", self._todo_text(key))
            self.tree.item(key, image=self._save_tick(key))

    def _on_search(self) -> None:
        self._fill()
        self._fill_backups()

    def _found(self, *texts: str) -> bool:
        wanted = search_key(self.search.get()).split()
        text = search_key(" ".join(texts))
        return all(word in text for word in wanted)

    def _matches(self, d: Decision) -> bool:
        return self._found(d.name, *(s.title for s in (d.psp, d.pc) if s))

    def _fill(self) -> None:
        self.tree.delete(*self.tree.get_children())
        # Saves that need a choice come first.
        ordered = sorted(
            self.shown.values(), key=lambda d: (d.action not in NEEDS_USER, d.key)
        )
        for d in ordered:
            if d.action in HIDDEN and not self.show_all.get():
                continue
            if not self._matches(d):
                continue
            save = d.pc or d.psp
            self.tree.insert(
                "", "end", iid=d.key, text="  " + clean((save and save.title) or d.name),
                values=(clean(d.name), self._status_text(d), self._todo_text(d.key)),
                tags=(TAGS[d.action],), image=self._save_tick(d.key),
            )
        if self.tree.get_children():
            self.empty.place_forget()
        else:
            searching = self.session and self.search.get().strip()
            self.empty.configure(text=self.t(
                "no_match" if searching else "all_synced" if self.session else "empty"
            ))
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
        self._update_buttons()

    def _on_select(self, _event=None) -> None:
        selected = self.tree.selection()
        # The column may be too narrow for the whole status.
        only = self.shown[selected[0]] if len(selected) == 1 else None
        some = any(map(allowed_choices, self.shown.values()))
        hint = self.t("hint" if some else "hint_none") if self.tree.get_children() else ""
        if only:
            text = f"{clean(only.name)}: {self._status_text(only)}"
            self.details.set(text if some else f"{text}. {hint}")
        else:
            self.details.set(hint)
        for side in self.panels:
            self.panels[side].set(self._panel_text(getattr(only, side)) if only else
                                  "\n" * (PANEL_LINES - 1))

    def _panel_text(self, save: Save | None) -> str:
        """Always PANEL_LINES lines, so that the list does not jump."""
        if save is None:
            lines = [self.t("absent")]
        else:
            lines = describe_save(save, width=48)
            lines.append(self.t(
                "clock", size=(save.size + 1023) // 1024, date=newest_date(save)
            ))
        return "\n".join(lines + [""] * (PANEL_LINES - len(lines)))

    def _part_at(self, event) -> tuple[str, str]:
        """The save under the pointer and what a click there does."""
        key = self.tree.identify_row(event.y)
        if (
            not key
            or self.tree.identify_region(event.x, event.y) not in ("tree", "cell")
        ):
            return "", ""
        column = self.tree.identify_column(event.x)
        if column == "#0":
            if event.x < theme.tick_width(self.root) + 6 and self._can_tick(key):
                return key, "tick"
        elif self.tree.column(column, "id") == "todo" and allowed_choices(self.shown[key]):
            return key, "menu"
        return "", ""

    def _on_press(self, event) -> None:
        self.pressed = self._part_at(event)

    def _on_release(self, event) -> None:
        # Both ends must match: a drag, such as resizing a column, is no click.
        part, self.pressed = self.pressed, ("", "")
        if not part[0] or part != self._part_at(event):
            return
        if part[1] == "tick":
            self.toggle(part[0])
        else:
            self._open_menu(part[0])

    def _on_motion(self, event) -> None:
        self.tree.configure(cursor="hand2" if self._part_at(event)[0] else "")

    def _on_key(self, act: Callable[[str], None]) -> str:
        for key in self.tree.selection():
            act(key)
        return "break"

    def toggle(self, key: str) -> None:
        """Tick or untick one save. Ticking a conflict asks which side to use."""
        d = self.shown[key]
        if self.busy or not self._can_tick(key):
            return
        if not allowed_choices(d):
            self.marked ^= {key}
            self._show_row(key)
            self._update_buttons()
        elif is_ticked(self.choices[key]):
            self.set_choice([key], None if d.action in NEEDS_USER else Choice.SKIP)
        elif d.action in NEEDS_USER:
            self._open_menu(key)
        else:
            self.set_choice([key], allowed_choices(d)[0])

    def _open_menu(self, key: str) -> None:
        options = allowed_choices(self.shown[key])
        if self.busy or not options:
            return
        self.menu.delete(0, "end")
        for choice in options:
            self.menu.add_command(
                label=self.t(choice), command=lambda c=choice: self.set_choice([key], c)
            )
        self.tree.see(key)
        x, y, _width, height = self.tree.bbox(key, "todo") or (0, 0, 0, 0)
        try:
            self.menu.tk_popup(
                self.tree.winfo_rootx() + x, self.tree.winfo_rooty() + y + height
            )
        finally:
            self.menu.grab_release()

    def choose_all(self, choice: Choice) -> None:
        """Settle every listed save that needs a choice. Never deletes."""
        self.set_choice(
            [k for k in self.tree.get_children() if self.shown[k].action in NEEDS_USER],
            choice,
        )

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
                self._show_row(key)
        self._update_buttons()

    # Sync

    def _summary(self, chosen: Mapping[str, Choice]) -> str:
        t = self.t
        lines = []
        for choice, key in (
            (Choice.USE_PSP, "confirm_to_pc"), (Choice.USE_PC, "confirm_to_psp")
        ):
            count = sum(c is choice for c in chosen.values())
            if count:
                lines.append(t(key, n=count))
        deleted = [clean(self.shown[k].name) for k, c in chosen.items() if c is Choice.DELETE]
        if deleted:
            lines.append(t("confirm_delete", names=", ".join(deleted)))
        hidden = sum(not self._matches(self.shown[k]) for k in chosen)
        if hidden:
            lines.append(t("confirm_hidden", n=hidden))
        undecided = sum(c is None for c in self.choices.values())
        if undecided:
            lines.append(t("confirm_left", n=undecided))
        return "\n".join([*lines, "", t("confirm_note")])

    def sync(self) -> None:
        if self.busy or self.session is None:
            return
        chosen = {
            key: c for key, c in self.choices.items() if c not in (None, Choice.SKIP)
        }
        visible = {k: c for k, c in chosen.items() if c is not Choice.RECORD}
        if not chosen:
            self._tell(dialogs.showinfo, "SaveSync", self.t("nothing"))
            return
        # Recording equal saves only updates the history on the PC.
        if visible and not self._confirm(
            self.t("confirm_title"), self._summary(visible), self.t("do_sync")
        ):
            return
        if visible and not self._ppsspp_closed():
            return
        psp, pc, shown = self.session.psp_root, self.session.pc_root, dict(self.shown)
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
            self._tell(dialogs.showinfo, "SaveSync", text)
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
            s = b.id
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
            self._tell(dialogs.showinfo, "SaveSync", text)

    def delete_selected(self) -> None:
        self._delete([self.backups[key] for key in self.backup_tree.selection()])

    def clean_up(self) -> None:
        old = outdated(list(self.backups.values()), int(self.keep.get()))
        if old:
            self._delete(old)
        else:
            self._tell(dialogs.showinfo, "SaveSync", self.t("nothing_old"))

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
            self._tell(dialogs.showinfo, "SaveSync", text)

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
        self._tell(dialogs.showinfo, "SaveSync", text)


def ask_language(root: "tk.Tk", chosen: Callable[[str], None]) -> "ttk.Frame":
    """First page: both languages, so that nobody has to read the wrong one."""
    page = ttk.Frame(root)
    page.pack(fill="both", expand=True)
    box = ttk.Frame(page)
    box.place(relx=0.5, rely=0.45, anchor="center")
    ttk.Label(box, text="SaveSync", style="Title.TLabel").pack(pady=(0, 6))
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
    theme.apply(root)
    theme.decorate(root)
    root.title("SaveSync")

    def open_app(language: str) -> None:
        opened(App(root, language))

    def chosen(language: str) -> None:
        remember_language(language)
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
