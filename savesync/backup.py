"""Verified backups, kept on the PC.

Layout: <data dir>/backups/<id>/manifest.json and <id>/save/<files>.
A backup is built under a temporary name, so a listed one is always complete.
"""

import json
import os
import re
from dataclasses import dataclass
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
from .state import data_dir

MANIFEST_VERSION = 1
_DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Backup:
    id: str
    path: Path
    name: str
    side: str
    digest: str
    size: int
    title: str

    @property
    def folder(self) -> Path:
        return self.path / "save"


def backups_dir() -> Path:
    return data_dir() / "backups"


def _load(path: Path) -> Backup | None:
    try:
        data = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        backup = Backup(
            path.name, path, data["name"], data["side"], data["digest"],
            data["size"], data["title"],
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
    return backup if valid else None


def list_backups() -> tuple[list[Backup], list[str]]:
    """Return (backups from oldest to newest, names of unusable entries)."""
    try:
        names = sorted(os.listdir(backups_dir()))
    except FileNotFoundError:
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
    return good, bad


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


def create_backup(folder: Path, side: str, title: str = "") -> tuple[Backup, bool]:
    """Back up a folder; return (backup, created).

    Reuses an intact backup with the same content. PARAM.SFO is not required,
    so a damaged save can be kept too. The caller holds the lock.
    """
    digest, size = hash_folder(folder)
    existing = find_verified(folder.name, digest)
    if existing:
        return existing, False

    root = backups_dir()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    base = f"{stamp}-{side}-{folder.name[:40].rstrip('. ')}"
    backup_id, n = base, 1
    while os.path.lexists(root / backup_id):
        n += 1
        backup_id = f"{base}-{n}"

    temp = root / f"{TEMP_PREFIX}{stamp}-{os.getpid()}"
    remove_folder(temp)
    os.mkdir(temp)
    copy_folder(folder, temp / "save", digest)
    manifest = {
        "version": MANIFEST_VERSION, "name": folder.name, "side": side,
        "digest": digest, "size": size, "title": title,
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=1)
    write_file_atomic(temp / "manifest.json", text.encode("utf-8", "replace"))
    checkpoint("backup staged")
    retry(os.rename, temp, root / backup_id)
    fsync_dir(root)
    return Backup(backup_id, root / backup_id, folder.name, side, digest, size, title), True
