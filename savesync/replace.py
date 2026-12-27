"""Replace one save folder so that an interruption never loses it.

FAT cannot swap folders atomically. Order of steps:
  1. back up the current save on the PC     4. rename current -> temporary "old"
  2. write a journal on the PC              5. rename "new" -> final name
  3. copy to a temporary "new" and verify   6. delete "old", then the journal
Deleting a save works the same way without the "new" copy.
recover() finishes or undoes an interrupted run using the journal.
"""

import json
import os
import re
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path

from .backup import Backup, backups_dir, create_backup, list_backups, verify_backup
from .fsops import (
    WriteError,
    check_space,
    checkpoint,
    copy_folder,
    fsync_dir,
    remove_folder,
    retry,
    space_needed,
    write_file_atomic,
)
from .scan import (
    TEMP_PREFIX,
    SaveError,
    fold_name,
    hash_folder,
    is_portable_name,
    read_save,
)
from .state import data_dir
from .volume import path_on_volume, volume_id

_TOKEN = re.compile(r"[0-9a-f]{16}")
_UNCHECKED = "unchecked"


@dataclass(frozen=True)
class Journal:
    token: str
    target: str
    name: str
    digest: str | None  # content being written, None for a deletion
    backup_id: str | None  # backup of the replaced save, None if there was none

    @property
    def path(self) -> Path:
        return _journal_dir() / f"{self.token}.json"

    @property
    def new(self) -> str:
        return f"{TEMP_PREFIX}new-{self.token}"

    @property
    def old(self) -> str:
        return f"{TEMP_PREFIX}old-{self.token}"


def _journal_dir() -> Path:
    return data_dir() / "journal"


def target_id(root: Path) -> str:
    """Identify root even if the card is mounted elsewhere next time."""
    root = root.resolve()
    volume = volume_id(root)
    if volume is None:
        return f"path:{root}"
    return f"volume:{volume}:{path_on_volume(root)}"


def _load_journals() -> list[Journal]:
    directory = _journal_dir()
    if not directory.is_dir():
        return []
    journals = []
    for path in sorted(directory.glob("*.json")):
        try:
            journal = Journal(**json.loads(path.read_text(encoding="utf-8")))
            valid = (
                _TOKEN.fullmatch(journal.token)
                and path.stem == journal.token
                and is_portable_name(journal.name)
            )
        except (OSError, ValueError, TypeError):
            valid = False
        if not valid:
            raise WriteError(f"damaged journal file: {path}")
        journals.append(journal)
    return journals


def backups_in_use() -> set[str]:
    """Backups that recover() may still need, for any card or folder."""
    return {j.backup_id for j in _load_journals() if j.backup_id}


def any_pending() -> bool:
    """Whether a replacement was interrupted on any card or folder."""
    return bool(_load_journals())


def pending(root: Path) -> list[Journal]:
    """Interrupted replacements in this SAVEDATA directory."""
    journals = _load_journals()
    if not journals:
        return []
    target = target_id(root)
    return [j for j in journals if j.target == target]


def find_folder(root: Path, name: str) -> Path | None:
    """Find a save by name, ignoring case as FAT does."""
    matches = [n for n in os.listdir(root) if fold_name(n) == fold_name(name)]
    if len(matches) > 1:
        raise WriteError(f"folder names differ only by case: {name}")
    return root / matches[0] if matches else None


def _require_backup(backup_id: str | None) -> None:
    for backup in list_backups()[0]:
        if backup.id == backup_id:
            verify_backup(backup)
            return
    raise WriteError(f"backup {backup_id} is missing")


def recover(root: Path) -> list[str]:
    """Repair interrupted replacements; return messages. Caller holds the lock."""
    messages = []
    for j in pending(root):
        new, old = root / j.new, root / j.old
        current = find_folder(root, j.name)
        if j.digest is None and current is None:
            # "old" may already be half deleted, so go forward, not back.
            messages.append(f"{j.name}: finished the interrupted deletion")
        elif current is None and old.is_dir():
            retry(os.rename, old, root / j.name)
            fsync_dir(root)
            messages.append(f"{j.name}: put the previous save back")
        elif current is None and j.backup_id is not None:
            # The previous save vanished, for example through card damage.
            # The new copy may be the only one left on this side.
            try:
                intact = new.is_dir() and hash_folder(new)[0] == j.digest
            except (OSError, SaveError):
                intact = False
            if intact:
                retry(os.rename, new, root / j.name)
                fsync_dir(root)
                messages.append(f"{j.name}: finished the interrupted write")
            else:
                messages.append(f"{j.name}: is missing, restore backup {j.backup_id}")
        else:
            # Whatever has the final name stays: it may have been played since.
            messages.append(f"{j.name}: cleaned up an interrupted write")
        checkpoint("recover renamed")
        if old.is_dir():
            _require_backup(j.backup_id)
            remove_folder(old)
        checkpoint("recover removed old")
        remove_folder(new)
        checkpoint("recover removed new")
        j.path.unlink()
        fsync_dir(j.path.parent)
    return messages


def _title(folder: Path) -> str:
    try:
        return read_save(folder).title
    except SaveError:
        return ""


def _backup_current(current: Path, side: str, expected: str | None) -> Backup:
    if current.is_symlink() or not current.is_dir():
        raise WriteError(f"not a real folder: {current.name}")
    check_space(backups_dir(), space_needed(current))
    backup, _ = create_backup(current, side, _title(current))
    if expected not in (_UNCHECKED, backup.digest):
        raise WriteError(f"{current.name} changed since it was scanned")
    return backup


def _write_journal(journal: Journal) -> None:
    _journal_dir().mkdir(parents=True, exist_ok=True)
    write_file_atomic(journal.path, json.dumps(asdict(journal)).encode())
    checkpoint("journal written")


def _clean_up(journal: Journal, old: Path) -> bool:
    """Final step. On failure the journal stays and recover() retries."""
    try:
        remove_folder(old)
        checkpoint("old removed")
        journal.path.unlink()
    except OSError:
        return False
    return True


def delete_save(root: Path, name: str, side: str, expected: str) -> tuple[Backup, bool]:
    """Delete root/name after backing it up. The caller holds the lock."""
    if pending(root):
        raise WriteError("an interrupted write must be recovered first")
    current = find_folder(root, name)
    if current is None:
        raise WriteError(f"{name} changed since it was scanned")
    backup = _backup_current(current, side, expected)
    journal = Journal(
        secrets.token_hex(8), target_id(root), current.name, None, backup.id
    )
    _write_journal(journal)
    old = root / journal.old
    try:
        retry(os.rename, current, old)
        fsync_dir(root)
    except OSError:
        recover(root)
        raise
    checkpoint("old moved")
    return backup, _clean_up(journal, old)


def replace_save(
    source: Path,
    digest: str,
    root: Path,
    name: str,
    side: str,
    expected: str | None = _UNCHECKED,
) -> tuple[Backup | None, bool]:
    """Put a copy of source at root/name. The caller holds the lock.

    expected is the digest that root/name must still have (None: absent).
    Returns (backup of the replaced save, whether cleanup finished).
    """
    if not is_portable_name(name) or name.startswith(TEMP_PREFIX):
        raise WriteError(f"invalid save name: {name}")
    if pending(root):
        raise WriteError("an interrupted write must be recovered first")
    check_space(root, space_needed(source))

    current = find_folder(root, name)
    backup = None
    if current is not None:
        backup = _backup_current(current, side, expected)
    elif expected not in (None, _UNCHECKED):
        raise WriteError(f"{name} changed since it was scanned")

    final = current or root / name
    journal = Journal(
        secrets.token_hex(8), target_id(root), final.name, digest, backup and backup.id
    )
    new, old = root / journal.new, root / journal.old
    _write_journal(journal)

    try:
        copy_folder(source, new, digest)
        checkpoint("new staged")
        if current is not None:
            if hash_folder(current)[0] != backup.digest:
                raise WriteError(f"{name} changed during the operation")
            retry(os.rename, current, old)
            checkpoint("old moved")
        retry(os.rename, new, final)
        fsync_dir(root)
    except (OSError, SaveError, WriteError):
        # If this fails too (card removed), the journal stays for the next run.
        recover(root)
        raise
    checkpoint("new in place")
    return backup, _clean_up(journal, old)
