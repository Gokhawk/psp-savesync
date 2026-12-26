"""PARAM.SFO parser. The input is untrusted: every offset is bounds-checked."""

import struct

MAX_SFO_SIZE = 1024 * 1024
MAX_ENTRIES = 256

_HEADER = struct.Struct("<4sIIII")
_ENTRY = struct.Struct("<HHIII")

FMT_BINARY = 0x0004
FMT_TEXT = 0x0204
FMT_INT = 0x0404


class SfoError(ValueError):
    """The data is not a well-formed PARAM.SFO."""


def parse_sfo(data: bytes) -> dict[str, str | int | bytes]:
    if len(data) > MAX_SFO_SIZE:
        raise SfoError("file is too large")
    if len(data) < _HEADER.size:
        raise SfoError("file is too short")
    magic, _version, key_table, data_table, count = _HEADER.unpack_from(data)
    if magic != b"\0PSF":
        raise SfoError("bad magic")
    if count > MAX_ENTRIES:
        raise SfoError("too many entries")
    index_end = _HEADER.size + count * _ENTRY.size
    if not index_end <= key_table <= data_table <= len(data):
        raise SfoError("bad table offsets")

    result: dict[str, str | int | bytes] = {}
    for i in range(count):
        key_off, fmt, length, max_length, data_off = _ENTRY.unpack_from(
            data, _HEADER.size + i * _ENTRY.size
        )
        key_start = key_table + key_off
        key_end = data.find(b"\0", key_start, data_table)
        if key_end < 0:
            raise SfoError("bad key offset")
        try:
            key = data[key_start:key_end].decode("ascii")
        except UnicodeDecodeError:
            raise SfoError("key is not ASCII") from None
        start = data_table + data_off
        if length > max_length or start + length > len(data):
            raise SfoError("value is out of bounds")
        if key in result:
            raise SfoError("duplicate key")
        raw = data[start : start + length]
        if fmt == FMT_INT:
            if length != 4:
                raise SfoError("bad integer length")
            result[key] = int.from_bytes(raw, "little")
        elif fmt == FMT_TEXT:
            result[key] = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
        elif fmt == FMT_BINARY:
            result[key] = raw
        else:
            raise SfoError("unknown value format")
    return result
