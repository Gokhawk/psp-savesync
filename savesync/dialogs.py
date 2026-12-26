"""Modal message windows in the style of the main window."""

import tkinter as tk
from tkinter import ttk

from . import theme

_MAX_LINES = 14


def _show(parent, title: str, text: str, color: str, ok: str, cancel: str | None) -> bool:
    window = tk.Toplevel(parent, background=theme.SURFACE)
    window.withdraw()
    window.title(title)
    window.transient(parent)
    window.resizable(False, False)
    result = False

    def close(value: bool) -> None:
        nonlocal result
        result = value
        window.destroy()

    tk.Frame(window, background=color, height=4).pack(fill="x")
    body = ttk.Frame(window, style="Card.TFrame", padding=(24, 18, 24, 20))
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=title, style="Heading.TLabel").pack(anchor="w", pady=(0, 10))

    buttons = ttk.Frame(body, style="Card.TFrame")
    buttons.pack(side="bottom", fill="x", pady=(18, 0))
    accept = ttk.Button(buttons, text=ok, style="Accent.TButton", command=lambda: close(True))
    accept.pack(side="right")
    if cancel:
        ttk.Button(buttons, text=cancel, command=lambda: close(False)).pack(
            side="right", padx=(0, 8)
        )

    if text.count("\n") < _MAX_LINES:
        ttk.Label(body, text=text, style="Card.TLabel", wraplength=round(480 * theme.scale(parent)), justify="left").pack(
            anchor="w"
        )
    else:
        area = tk.Text(
            body, width=70, height=_MAX_LINES, wrap="word", background=theme.BG,
            foreground=theme.TEXT, font="TkDefaultFont", relief="flat",
            highlightthickness=0, padx=10, pady=8,
        )
        bar = ttk.Scrollbar(body, command=area.yview)
        area.configure(yscrollcommand=bar.set)
        area.insert("1.0", text)
        area.configure(state="disabled")
        bar.pack(side="right", fill="y")
        area.pack(side="left", fill="both", expand=True)

    window.bind("<Escape>", lambda _e: close(False))
    window.bind("<Return>", lambda _e: window.focus_get().invoke()
                if isinstance(window.focus_get(), ttk.Button) else None)
    window.protocol("WM_DELETE_WINDOW", lambda: close(False))
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    theme.dark_title_bar(window)
    window.deiconify()
    window.wait_visibility()
    window.grab_set()
    accept.focus_set()
    parent.wait_window(window)
    return result


def showinfo(title: str, text: str, parent, ok: str) -> None:
    _show(parent, title, text, theme.GREEN, ok, None)


def showwarning(title: str, text: str, parent, ok: str) -> None:
    _show(parent, title, text, theme.AMBER, ok, None)


def showerror(title: str, text: str, parent, ok: str) -> None:
    _show(parent, title, text, theme.RED, ok, None)


def askokcancel(title: str, text: str, parent, ok: str, cancel: str) -> bool:
    return _show(parent, title, text, theme.ACCENT, ok, cancel)
