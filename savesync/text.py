"""Display helpers for untrusted text."""

import textwrap
import unicodedata


def clean(text: str) -> str:
    """Make untrusted text safe to show: no control or bidi characters."""
    text = " ".join(text.split())
    return "".join(
        "?" if unicodedata.category(c).startswith("C") else c for c in text
    )


def describe_save(save, width: int = 60, lines: int = 2) -> list[str]:
    """What the game wrote about a save, as at most lines + 1 short lines."""
    title = textwrap.shorten(clean(save.save_title), width, placeholder=" …")
    parts = [clean(line) for line in save.detail.splitlines()]
    detail = textwrap.wrap(
        " · ".join(p for p in parts if p), width, max_lines=lines, placeholder=" …"
    )
    return [line for line in (title, *detail) if line]
