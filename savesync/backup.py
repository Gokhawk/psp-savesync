"""Verified backups, kept on the PC.

Layout: <backup folder>/<id>/manifest.json and <id>/save/<files>.
The folder is <data dir>/backups unless the user chose another place.
A backup is built under a temporary name, so a listed one is always complete.
"""

import contextlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from .fsops import (
    WriteError,
    checkpoint,
    copy_folder,
    fsync_dir,
    remove_folder,
    retry,
    write_file_atomic,
)
from .scan import TEMP_PREFIX, SaveError, fold_name, hash_folder, is_portable_name
from .settings import load_backup_dir, save_backup_dir
from .state import data_dir

MANIFEST_VERSION = 1
# Created in a folder that the user chooses, so that nothing else is mixed with
# backups and a missing drive is noticed.
CHOSEN_NAME = "PSP-SaveSync-Backups"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_STAMP = re.compile(r"[0-9]{8}-[0-9]{6}\.[0-9]{6}")


@dataclass(frozen=True)
class Backup:
    id: str
    path: Path
    name: str
    side: str
    digest: str
    size: int
    title: str
    # UTC time when this content was last backed up; it may be reused.
    stamp: str = field(default="", compare=False)

    @property
    def folder(self) -> Path:
        return self.path / "save"


def default_backups_dir() -> Path:
    return data_dir() / "backups"


def backups_dir() -> Path:
    chosen = load_backup_dir()
    return Path(chosen) if chosen else default_backups_dir()


def _writable_dir() -> Path:
    """The backup folder. A chosen one is never created again: its drive may be
    unplugged, and backups must not silently go somewhere else."""
    root = backups_dir()
    if root == default_backups_dir():
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    elif not root.is_dir():
        raise WriteError(f"the backup folder cannot be found: {root}")
    return root


def choose_backups_dir(folder: Path | None) -> Path:
    """Use another place from now on (None: the usual one); return it.

    Existing backups stay where they are. The caller holds the lock.
    """
    if folder is None or folder == default_backups_dir():
        save_backup_dir("")
        return default_backups_dir()
    target = folder if folder.name == CHOSEN_NAME else folder / CHOSEN_NAME
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target, prefix=TEMP_PREFIX):
        pass  # fails here if the folder is read-only
    save_backup_dir(str(target))
    return target


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S.%f")


def _load(path: Path) -> Backup | None:
    try:
        data = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        backup = Backup(
            path.name, path, data["name"], data["side"], data["digest"],
            data["size"], data["title"], path.name[:15],
        )
        valid = (
            data["version"] == MANIFEST_VERSION
            and is_portable_name(backup.name)
            and backup.side in ("PSP", "PC")
            and _DIGEST.fullmatch(backup.digest)
            and isinstance(backup.size, int)
            and isinstance(backup.title, str)
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    if not valid:
        return None
    # Missing in backups made by the first versions.
    stamp = data.get("last_used")
    if isinstance(stamp, str) and _STAMP.fullmatch(stamp):
        return replace(backup, stamp=stamp)
    return backup


def list_backups() -> tuple[list[Backup], list[str]]:
    """Return (backups from oldest to newest, names of unusable entries)."""
    try:
        names = sorted(os.listdir(backups_dir()))
    except OSError:  # not created yet, or on a drive that is not there
        return [], []
    good, bad = [], []
    for name in names:
        if name.startswith(TEMP_PREFIX):
            continue
        backup = _load(backups_dir() / name)
        if backup:
            good.append(backup)
        else:
            bad.append(name)
    return sorted(good, key=lambda b: (b.stamp, b.id)), bad


def verify_backup(backup: Backup) -> None:
    try:
        ok = hash_folder(backup.folder)[0] == backup.digest
    except (OSError, SaveError):
        ok = False
    if not ok:
        raise WriteError(f"backup {backup.id} is damaged")


def outdated(backups: list[Backup], keep: int) -> list[Backup]:
    """Backups beyond the newest `keep` of each save. Expects oldest first."""
    if keep < 1:
        raise ValueError("at least one backup must be kept")
    seen: dict[str, int] = {}
    result = []
    for backup in reversed(backups):
        key = fold_name(backup.name)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > keep:
            result.append(backup)
    return result[::-1]


def delete_backup(backup: Backup) -> None:
    """The caller holds the lock. A half-deleted backup is never listed."""
    temp = backups_dir() / f"{TEMP_PREFIX}del-{backup.id}"
    retry(os.rename, backup.path, temp)
    checkpoint("backup hidden")
    remove_folder(temp)


def find_verified(name: str, digest: str) -> Backup | None:
    """Return an intact backup with exactly this content, if there is one."""
    for backup in reversed(list_backups()[0]):
        if fold_name(backup.name) == fold_name(name) and backup.digest == digest:
            try:
                verify_backup(backup)
            except WriteError:
                continue
            return backup
    return None


def clean_partial_backups() -> None:
    """Remove leftovers of interrupted backups. The caller holds the lock."""
    if backups_dir().is_dir():
        for name in os.listdir(backups_dir()):
            if name.startswith(TEMP_PREFIX):
                remove_folder(backups_dir() / name)


def _write_manifest(folder: Path, backup: Backup) -> None:
    manifest = {
        "version": MANIFEST_VERSION, "name": backup.name, "side": backup.side,
        "digest": backup.digest, "size": backup.size, "title": backup.title,
        "last_used": backup.stamp,
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=1)
    write_file_atomic(folder / "manifest.json", text.encode("utf-8", "replace"))


def create_backup(folder: Path, side: str, title: str = "") -> tuple[Backup, bool]:
    """Back up a folder; return (backup, created).

    Reuses an intact backup with the same content. PARAM.SFO is not required,
    so a damaged save can be kept too. The caller holds the lock.
    """
    digest, size = hash_folder(folder)
    existing = find_verified(folder.name, digest)
    if existing:
        # It counts as new again, or cleaning up could delete the latest state.
        existing = replace(existing, stamp=max(existing.stamp, _now()))
        # The backup itself is good, even if the disk is too full for this.
        with contextlib.suppress(OSError):
            _write_manifest(existing.path, existing)
        return existing, False

    root = _writable_dir()
    now = _now()
    stamp = f"{now[:15]}Z"
    base = f"{stamp}-{side}-{folder.name[:40].rstrip('. ')}"
    backup_id, n = base, 1
    while os.path.lexists(root / backup_id):
        n += 1
        backup_id = f"{base}-{n}"

    temp = root / f"{TEMP_PREFIX}{stamp}-{os.getpid()}"
    remove_folder(temp)
    os.mkdir(temp)
    copy_folder(folder, temp / "save", digest)
    backup = Backup(
        backup_id, root / backup_id, folder.name, side, digest, size, title, now
    )
    _write_manifest(temp, backup)
    checkpoint("backup staged")
    retry(os.rename, temp, root / backup_id)
    fsync_dir(root)
    return backup, True
