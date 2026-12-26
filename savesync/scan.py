"""Read-only scan of a SAVEDATA directory.

A save folder is one unit. Anything that cannot be read completely and copied
safely to FAT is reported as a Problem, never silently dropped.
"""

import hashlib
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from .sfo import MAX_SFO_SIZE, SfoError, parse_sfo

# Reserved for our own temporary folders inside SAVEDATA.
TEMP_PREFIX = ".savesync-"

MAX_DEPTH = 8
_CHUNK = 1024 * 1024

_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f"*/:<>?\\|\ud800-\udfff]')
_WINDOWS_RESERVED = re.compile(
    r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?", re.IGNORECASE
)
# Windows reparse tags that redirect to another path.
_LINK_TAGS = {0xA000000C, 0xA0000003}


class ScanError(Exception):
    """The whole SAVEDATA directory cannot be used."""


class SaveError(Exception):
    """One save folder cannot be used."""

    folder: "Save | None" = None  # see Problem.folder


@dataclass(frozen=True)
class Save:
    name: str
    path: Path
    digest: str
    size: int
    title: str = ""
    warnings: tuple[str, ...] = ()
    # Written by the game, often a chapter, level or play time.
    save_title: str = ""
    detail: str = ""


@dataclass(frozen=True)
class Problem:
    name: str
    reason: str
    # Set if only PARAM.SFO is bad: such a folder can be backed up, not synced.
    folder: Save | None = None


@dataclass
class ScanResult:
    """Saves and problems, both keyed by fold_name()."""

    root: Path
    saves: dict[str, Save] = field(default_factory=dict)
    problems: dict[str, Problem] = field(default_factory=dict)


def fold_name(name: str) -> str:
    """Comparison key for names: FAT and exFAT ignore case."""
    return name.upper()


def is_portable_name(name: str) -> bool:
    """True if the name is a single path component valid on FAT and Windows."""
    return (
        0 < len(name) <= 255
        and not _BAD_CHARS.search(name)
        and name[-1] not in ". "
        and not _WINDOWS_RESERVED.fullmatch(name)
    )


def _is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


def _open_regular(path: Path):
    """Open a file for reading without following a final symbolic link."""
    flags = os.O_RDONLY
    for name in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    fd = os.open(path, flags)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SaveError(f"not a regular file: {path.name}")
    return os.fdopen(fd, "rb")


def _hash_file(path: Path) -> tuple[int, bytes]:
    sha = hashlib.sha256()
    size = 0
    with _open_regular(path) as f:
        while chunk := f.read(_CHUNK):
            sha.update(chunk)
            size += len(chunk)
    return size, sha.digest()


def hash_folder(folder: Path) -> tuple[str, int]:
    """Return (digest, total size) for a save folder.

    The digest covers relative names (case-folded), sizes and contents.
    Timestamps are deliberately ignored.
    """
    entries: dict[str, tuple[bytes, int, bytes]] = {}

    def walk(directory: Path, prefix: str, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise SaveError("folders are nested too deeply")
        for name in os.listdir(directory):
            if not is_portable_name(name):
                raise SaveError(f"file name is not valid on the card: {name}")
            path = directory / name
            st = os.lstat(path)
            key = prefix + fold_name(name)
            if key in entries:
                raise SaveError(f"names differ only by case: {name}")
            if _is_link(st):
                raise SaveError(f"contains a link: {name}")
            if stat.S_ISDIR(st.st_mode):
                entries[key] = (b"D", 0, b"")
                walk(path, key + "/", depth + 1)
            elif stat.S_ISREG(st.st_mode):
                entries[key] = (b"F", *_hash_file(path))
            else:
                raise SaveError(f"not a regular file: {name}")

    walk(folder, "", 1)
    sha = hashlib.sha256(b"savesync-folder-v1\0")
    total = 0
    for key in sorted(entries):
        kind, size, digest = entries[key]
        encoded = key.encode("utf-8")
        sha.update(kind + len(encoded).to_bytes(4, "big") + encoded)
        sha.update(size.to_bytes(8, "big") + digest)
        total += size
    return sha.hexdigest(), total


def _read_param_sfo(folder: Path) -> dict[str, str | int | bytes]:
    # Look the name up in the listing: Linux file systems are case-sensitive.
    names = [n for n in os.listdir(folder) if fold_name(n) == "PARAM.SFO"]
    if not names:
        raise SaveError("PARAM.SFO is missing")
    with _open_regular(folder / names[0]) as f:
        data = f.read(MAX_SFO_SIZE + 1)
    try:
        return parse_sfo(data)
    except SfoError as e:
        raise SaveError(f"PARAM.SFO is damaged: {e}") from None


def read_save(folder: Path) -> Save:
    """Read one save folder. Raises SaveError if it cannot be used."""
    name = folder.name
    if not is_portable_name(name):
        raise SaveError("folder name is not valid on the card")
    try:
        st = os.lstat(folder)
        if _is_link(st) or not stat.S_ISDIR(st.st_mode):
            raise SaveError("not a real folder")
        # Hash first: it rejects links before anything else is opened.
        digest, size = hash_folder(folder)
        try:
            sfo = _read_param_sfo(folder)
        except SaveError as e:
            e.folder = Save(name, folder, digest, size)
            raise
    except OSError as e:
        raise SaveError(f"cannot be read: {e.strerror or type(e).__name__}") from e

    def text(key: str) -> str:
        value = sfo.get(key)
        return value if isinstance(value, str) else ""

    warnings = []
    directory = text("SAVEDATA_DIRECTORY")
    if fold_name(directory) != fold_name(name):
        warnings.append("PARAM.SFO names a different folder")
    return Save(
        name, folder, digest, size, text("TITLE"), tuple(warnings),
        text("SAVEDATA_TITLE"), text("SAVEDATA_DETAIL"),
    )


def scan_savedata(root: Path) -> ScanResult:
    """Scan every save folder below root. Plain files in root are ignored."""
    result = ScanResult(root)
    try:
        names = sorted(os.listdir(root))
    except OSError as e:
        raise ScanError(f"cannot read {root}: {e.strerror}") from e

    seen: set[str] = set()
    for name in names:
        if name.startswith(TEMP_PREFIX):
            continue
        path = root / name
        key = fold_name(name)
        try:
            st = os.lstat(path)
            if not (_is_link(st) or stat.S_ISDIR(st.st_mode)):
                continue
        except OSError as e:
            result.problems[key] = Problem(name, f"cannot be read: {e.strerror}")
            continue
        if key in seen:
            result.saves.pop(key, None)
            result.problems[key] = Problem(name, "folder names differ only by case")
            continue
        seen.add(key)
        try:
            result.saves[key] = read_save(path)
        except SaveError as e:
            result.problems[key] = Problem(name, str(e), e.folder)
    return result
