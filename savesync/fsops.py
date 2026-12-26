"""Low-level writes: verified copies, durable files, free space, locking."""

import contextlib
import os
import shutil
import stat
import sys
import time
from pathlib import Path

from .scan import _CHUNK, _is_link, _open_regular, hash_folder

# FAT allocates whole clusters; assume large ones so the estimate is safe.
_CLUSTER = 128 * 1024
_MARGIN = 1024 * 1024


class WriteError(Exception):
    """A write was refused or could not be verified."""


def checkpoint(label: str) -> None:
    """Called between steps so that tests can simulate a crash there."""


def retry(function, *args) -> None:
    """Windows: virus scanners and indexers open new files for a moment."""
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8) if os.name == "nt" else ():
        try:
            return function(*args)
        except PermissionError:
            time.sleep(delay)
    return function(*args)


def fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    # Some file systems do not support this; the data itself is synced already.
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_file_atomic(path: Path, data: bytes) -> None:
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    retry(os.replace, temp, path)
    fsync_dir(path.parent)


def _copy_file(source: Path, target: Path) -> None:
    with _open_regular(source) as src, open(target, "xb") as dst:
        while chunk := src.read(_CHUNK):
            dst.write(chunk)
        dst.flush()
        os.fsync(dst.fileno())
        if hasattr(os, "posix_fadvise"):
            # Drop cached pages so that verification reads the real medium.
            with contextlib.suppress(OSError):
                os.posix_fadvise(dst.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        times = os.fstat(src.fileno())
    # The date is only shown to the user, so failing to keep it is harmless.
    with contextlib.suppress(OSError):
        os.utime(target, ns=(times.st_mtime_ns, times.st_mtime_ns))


def copy_folder(source: Path, target: Path, digest: str) -> None:
    """Copy to a new folder, read it back and check it against digest."""

    def walk(src: Path, dst: Path) -> None:
        os.mkdir(dst)
        for name in sorted(os.listdir(src)):
            st = os.lstat(src / name)
            if _is_link(st):
                raise WriteError(f"contains a link: {name}")
            if stat.S_ISDIR(st.st_mode):
                walk(src / name, dst / name)
            else:
                _copy_file(src / name, dst / name)
            checkpoint("copied entry")
        fsync_dir(dst)

    walk(source, target)
    if hash_folder(target)[0] != digest:
        raise WriteError("the copy does not match the original")
    fsync_dir(target.parent)


def remove_folder(path: Path) -> None:
    """Delete a folder of ours. A missing folder is fine; a link is refused."""
    if not os.path.lexists(path):
        return
    if _is_link(os.lstat(path)):
        raise WriteError(f"refusing to delete a link: {path.name}")
    if os.name == "nt":
        for base, _, files in os.walk(path):
            for name in files:
                os.chmod(os.path.join(base, name), stat.S_IWRITE)
    retry(shutil.rmtree, path)
    fsync_dir(path.parent)


def space_needed(folder: Path) -> int:
    """Upper estimate of the space a copy of folder takes."""
    total = _CLUSTER
    for base, dirs, files in os.walk(folder):
        total += _CLUSTER * len(dirs)
        for name in files:
            size = os.lstat(os.path.join(base, name)).st_size
            total += -(-size // _CLUSTER) * _CLUSTER
    return total


def check_space(target: Path, needed: int) -> None:
    """Raise WriteError if target's file system lacks space for needed bytes."""
    while not target.exists():
        target = target.parent
    free = shutil.disk_usage(target).free
    if free < needed + _MARGIN:
        raise WriteError(
            f"not enough free space: need {(needed + _MARGIN) // 1024} KiB, "
            f"have {free // 1024} KiB"
        )


@contextlib.contextmanager
def exclusive_lock(directory: Path):
    """Allow one writing savesync at a time. The OS drops the lock on a crash."""
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(directory / "lock", "a+b") as f:
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise WriteError("another savesync is running") from None
        yield
