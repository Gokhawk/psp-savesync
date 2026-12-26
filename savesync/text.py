"""Display helpers for untrusted text."""

import textwrap
import unicodedata

APP_NAME = "PSP SaveSync"


def clean(text: str) -> str:
    """Make untrusted text safe to show: no control or bidi characters."""
    text = " ".join(text.split())
    return "".join(
        "?" if unicodedata.category(c).startswith("C") else c for c in text
    )


def search_key(text: str) -> str:
    """Compare without case and accents; dotted and dotless i are equal."""
    text = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(c for c in text if not unicodedata.combining(c))


def describe_save(save, width: int = 60, lines: int = 2) -> list[str]:
    """What the game wrote about a save, as at most lines + 1 short lines."""
    title = textwrap.shorten(clean(save.save_title), width, placeholder=" …")
    parts = [clean(line) for line in save.detail.splitlines()]
    detail = textwrap.wrap(
        " · ".join(p for p in parts if p), width, max_lines=lines, placeholder=" …"
    )
    return [line for line in (title, *detail) if line]
