"""Carry out one decision and record it in the history."""

from datetime import datetime
from enum import Enum, auto
from pathlib import Path
from typing import NamedTuple

from .backup import Backup
from .compare import Action, Decision
from .replace import delete_save, replace_save
from .scan import Save
from .state import save_history


class Choice(Enum):
    USE_PSP = auto()
    USE_PC = auto()
    DELETE = auto()
    RECORD = auto()
    SKIP = auto()


class Result(NamedTuple):
    message: str = ""
    backup: Backup | None = None
    finished: bool = True


def default_choice(d: Decision, prefer: str | None) -> Choice | None:
    """What to do without asking. None means that the user must decide.

    A preference settles conflicts only; it never confirms a deletion.
    """
    if d.action is Action.CONFLICT and prefer:
        return Choice.USE_PSP if prefer == "PSP" else Choice.USE_PC
    return {
        Action.PSP_TO_PC: Choice.USE_PSP,
        Action.PC_TO_PSP: Choice.USE_PC,
        Action.RECORD: Choice.RECORD,
        Action.NONE: Choice.SKIP,
        Action.SKIP: Choice.SKIP,
        Action.IGNORE: Choice.SKIP,
    }.get(d.action)


def newest_date(save: Save) -> str:
    try:
        newest = max(p.stat().st_mtime for p in save.path.iterdir())
        return datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "unknown"


def apply_decision(
    d: Decision,
    choice: Choice,
    psp_root: Path,
    pc_root: Path,
    history: dict[str, str],
    history_path: Path | None,
) -> Result:
    """Write one save, then update history in memory and on disk.

    A crash before the history is written is harmless: both sides are equal
    then, and the next run only records it.
    """
    result = Result()
    if choice in (Choice.USE_PSP, Choice.USE_PC):
        if choice is Choice.USE_PSP:
            source, target, root, side = d.psp, d.pc, pc_root, "PC"
            message = "copied PSP -> PC"
        else:
            source, target, root, side = d.pc, d.psp, psp_root, "PSP"
            message = "copied PC -> PSP"
        backup, finished = replace_save(
            source.path, source.digest, root, source.name, side,
            expected=target and target.digest,
        )
        history[d.key] = source.digest
        result = Result(message, backup, finished)
    elif choice is Choice.DELETE:
        save, root, side = (d.psp, psp_root, "PSP") if d.psp else (d.pc, pc_root, "PC")
        backup, finished = delete_save(root, save.name, side, save.digest)
        history.pop(d.key, None)
        result = Result(f"deleted from {side}", backup, finished)
    elif choice is Choice.RECORD:
        if d.psp:
            history[d.key] = d.psp.digest
        else:
            history.pop(d.key, None)
    if history_path is not None:
        save_history(history_path, history)
    return result
