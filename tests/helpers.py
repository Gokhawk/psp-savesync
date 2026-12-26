"""Fake SAVEDATA trees. Tests must never touch real saves."""

import os
import struct
import tempfile
from pathlib import Path

# Set SAVESYNC_TEST_DIR to run the tests on another file system, such as FAT32.
TEST_DIR = os.environ.get("SAVESYNC_TEST_DIR") or None


def temp_dir(test) -> Path:
    tmp = tempfile.TemporaryDirectory(dir=TEST_DIR)
    test.addCleanup(tmp.cleanup)
    return Path(tmp.name).resolve()


def require_case_sensitive(test, directory: Path) -> None:
    probe = directory / "probe"
    probe.mkdir()
    same = (directory / "PROBE").exists()
    probe.rmdir()
    if same:
        test.skipTest("needs a case-sensitive file system")


def build_sfo(values: dict[str, str | int | bytes]) -> bytes:
    keys = data = index = b""
    for key, value in sorted(values.items()):
        if isinstance(value, int):
            fmt, raw = 0x0404, struct.pack("<I", value)
        elif isinstance(value, str):
            fmt, raw = 0x0204, value.encode() + b"\0"
        else:
            fmt, raw = 0x0004, value
        padded = raw + b"\0" * (-len(raw) % 4)
        index += struct.pack("<HHIII", len(keys), fmt, len(raw), len(padded), len(data))
        keys += key.encode() + b"\0"
        data += padded
    keys += b"\0" * (-len(keys) % 4)
    key_table = 20 + len(index)
    header = struct.pack(
        "<4sIIII", b"\0PSF", 0x101, key_table, key_table + len(keys), len(values)
    )
    return header + index + keys + data


def make_save(root: Path, name: str, content: bytes = b"data", title: str = "Game", **sfo_values) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    sfo = {"TITLE": title, "SAVEDATA_DIRECTORY": name, "PARENTAL_LEVEL": 1, **sfo_values}
    (folder / "PARAM.SFO").write_bytes(build_sfo(sfo))
    (folder / "DATA.BIN").write_bytes(content)
    return folder
