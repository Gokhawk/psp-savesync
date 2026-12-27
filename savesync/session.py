"""Steps shared by the command line and the window."""

import contextlib
import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .backup import (
    Backup,
    backups_dir,
    choose_backups_dir,
    clean_partial_backups,
    create_backup,
    delete_backup,
    verify_backup,
)
from .compare import Decision, compare
from .fsops import WriteError, check_space, exclusive_lock, space_needed
from .replace import any_pending, backups_in_use, pending, recover, replace_save
from .scan import Problem, Save, SaveError, ScanResult, scan_savedata
from .state import StateError, data_dir, load_history, set_aside, state_path
from .sync import Choice, Result, apply_decision
from .volume import volume_id

Notify = Callable[[str], None]


@dataclass
class Session:
    psp_root: Path
    pc_root: Path
    decisions: list[Decision]
    history: dict[str, str] = field(default_factory=dict)
    history_path: Path | None = None


def pending_warnings(root: Path) -> list[str]:
    return [
        f"{journal.name}: a write was interrupted; the next sync or restore "
        "with --apply on this folder repairs it"
        for journal in pending(root)
    ]


def _open(psp_root: Path, pc_root: Path, warn: Notify, repair: bool) -> Session:
    history: dict[str, str] = {}
    path = None
    volume = volume_id(psp_root)
    if volume is None:
        warn("the card cannot be identified, sync history is not used")
    else:
        path = state_path(volume, psp_root, pc_root)
        try:
            history = load_history(path)
        except StateError as e:
            warn(f"{e}; continuing without it")
            if repair:
                warn(f"the old history file is kept as {set_aside(path)}")
    decisions = compare(scan_savedata(psp_root), scan_savedata(pc_root), history)
    return Session(psp_root, pc_root, decisions, history, path)


def inspect(psp_root: Path, pc_root: Path, warn: Notify) -> Session:
    """Compare both sides without writing anything."""
    for root in (psp_root, pc_root):
        for message in pending_warnings(root):
            warn(message)
    return _open(psp_root, pc_root, warn, repair=False)


@contextlib.contextmanager
def writing(
    psp_root: Path, pc_root: Path, warn: Notify, recovered: Notify
) -> Iterator[Session]:
    """Lock, repair interrupted writes, then compare both sides."""
    with exclusive_lock(data_dir()):
        clean_partial_backups()
        for root in (psp_root, pc_root):
            for message in recover(root):
                recovered(message)
        yield _open(psp_root, pc_root, warn, repair=True)


def apply_all(
    session: Session, work: Iterable[tuple[Decision, Choice]]
) -> Iterator[tuple[Decision, Result | Exception]]:
    """Apply decisions one by one. A failed save does not stop the others."""
    for decision, choice in work:
        try:
            yield decision, apply_decision(
                decision, choice, session.psp_root, session.pc_root,
                session.history, session.history_path,
            )
        except (OSError, SaveError, WriteError) as e:
            yield decision, e
            if not (session.psp_root.is_dir() and session.pc_root.is_dir()):
                raise WriteError("a SAVEDATA folder disappeared, stopping") from e


def confirmed_work(
    session: Session, shown: Mapping[str, Decision], choices: Mapping[str, Choice]
) -> tuple[list[tuple[Decision, Choice]], list[Decision]]:
    """Match choices made on an earlier comparison with the current one.

    Returns (work, decisions that are no longer what the user saw).
    """
    current = {d.key: d for d in session.decisions}
    work, stale = [], []
    for key, choice in choices.items():
        if current.get(key) == shown[key]:
            work.append((shown[key], choice))
        else:
            stale.append(shown[key])
    return work, stale


def backup_candidates(result: ScanResult) -> list[Save]:
    """Everything that can be copied whole, even without a good PARAM.SFO."""
    damaged = [p.folder for p in result.problems.values() if p.folder]
    return sorted([*result.saves.values(), *damaged], key=lambda s: s.name)


def backup_chosen(
    keys: Iterable[str], psp: ScanResult, pc: ScanResult
) -> tuple[list[tuple[str, Save]], list[Problem]]:
    """Both sides of the given saves, but only one copy if they are equal.

    Returns ((side, save) pairs, folders that cannot be copied whole).
    """
    items, failures = [], []
    for key in keys:
        seen: set[str] = set()
        found = False
        for side, scan in (("PSP", psp), ("PC", pc)):
            problem = scan.problems.get(key)
            save = problem.folder if problem else scan.saves.get(key)
            found |= bool(problem or save)
            if problem and save is None:
                failures.append(problem)
            if save and save.digest not in seen:
                items.append((side, save))
                if save.digest:
                    seen.add(save.digest)
        if not found:
            failures.append(Problem(key, "the save is gone"))
    return items, failures


def backup_all(
    items: Iterable[tuple[str, Save]],
) -> Iterator[tuple[str, Save, tuple[Backup, bool] | Exception]]:
    """Back up (side, save) pairs; yield (side, save, (backup, created) or error)."""
    with exclusive_lock(data_dir()):
        clean_partial_backups()
        for side, save in items:
            try:
                check_space(backups_dir(), space_needed(save.path))
                yield side, save, create_backup(save.path, side, save.title)
            except (OSError, SaveError, WriteError) as e:
                yield side, save, e


def move_backups_to(folder: Path | None, cards: Iterable[Path]) -> Path:
    """Choose where new backups go (None: the usual folder); return the place.

    cards are SAVEDATA folders. Backups must not end up on a card or in one.
    """
    if folder is not None:
        folder = folder.expanduser().resolve()
        for savedata in cards:
            root = savedata.resolve()
            if os.path.ismount(root.parent.parent):
                root = root.parent.parent
            if folder == root or root in folder.parents:
                raise WriteError("backups cannot be kept on the card or among the saves")
    with exclusive_lock(data_dir()):
        if any_pending():
            # Its backup is looked up in the current folder.
            raise WriteError("an interrupted write must be repaired by a sync first")
        return choose_backups_dir(folder)


def verify_all(backups: Iterable[Backup]) -> Iterator[tuple[Backup, bool]]:
    """Read every backup again; yield (backup, intact)."""
    for backup in backups:
        try:
            verify_backup(backup)
        except WriteError:
            yield backup, False
        else:
            yield backup, True


def delete_backups(
    backups: Iterable[Backup],
) -> Iterator[tuple[Backup, Exception | None]]:
    with exclusive_lock(data_dir()):
        clean_partial_backups()
        in_use = backups_in_use()
        for backup in backups:
            try:
                if backup.id in in_use:
                    raise WriteError("needed to repair an interrupted write")
                delete_backup(backup)
            except (OSError, WriteError) as e:
                yield backup, e
            else:
                yield backup, None


def restore_backup(
    backup: Backup, root: Path, side: str, recovered: Notify
) -> tuple[Backup | None, bool]:
    """Put a backup back; return (backup of the replaced save, finished)."""
    verify_backup(backup)
    with exclusive_lock(data_dir()):
        clean_partial_backups()
        for message in recover(root):
            recovered(message)
        return replace_save(backup.folder, backup.digest, root, backup.name, side)
