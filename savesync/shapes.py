"""Smooth shapes as PNG data. Tk itself draws neither round corners nor soft edges."""

import struct
import zlib


def rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def mix(first: str, second: str, share: float) -> str:
    """The first colour with a share (0 to 1) of the second one."""
    return "#" + "".join(
        f"{round(a * (1 - share) + b * share):02x}"
        for a, b in zip(rgb(first), rgb(second))
    )


def _png(rows: list[bytes], width: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, len(rows), 8, 6, 0, 0, 0)
    data = zlib.compress(b"".join(b"\0" + row for row in rows), 1)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data)
        + chunk(b"IEND", b"")
    )


def _blend(a, b, share: float) -> tuple[int, ...]:
    return tuple(round(x * (1 - share) + y * share) for x, y in zip(a, b))


def box(
    width: int, height: int, radius: int, fill: str,
    line: str | None = None, line_width: int = 1,
) -> bytes:
    """A box with round corners and an optional outline."""
    radius = max(1, min(radius, width // 2, height // 2))
    inside, edge = rgb(fill), rgb(line or fill)

    def pixel(x: int, y: int) -> bytes:
        # Distance to the edge; only the corners are round.
        if x < radius and y < radius:
            depth = radius - ((radius - x - 0.5) ** 2 + (radius - y - 0.5) ** 2) ** 0.5
        else:
            depth = min(x, y) + 0.5
        alpha = max(0.0, min(1.0, depth + 0.5))
        inner = max(0.0, min(1.0, depth - line_width + 0.5)) if line else 1.0
        return bytes((*_blend(edge, inside, inner), round(255 * alpha)))

    rows, known = [], {}
    side = min(max(radius, line_width) + 1, width // 2)
    for y in range(height):
        y = min(y, height - 1 - y, side)  # all rows between the corners are equal
        if y not in known:
            left = [pixel(x, y) for x in range(side)]
            middle = pixel(side, y) * (width - 2 * side)
            known[y] = b"".join(left) + middle + b"".join(reversed(left))
        rows.append(known[y])
    return _png(rows, width)


_TICK = ((0.24, 0.52), (0.43, 0.70), (0.77, 0.32))
_ARROW = ((0.22, 0.38), (0.50, 0.66), (0.78, 0.38))


def _stroke(points, x: float, y: float, size: int) -> float:
    """How much of a pixel a pen line through the points covers."""
    best = float(size)
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        ax, ay, bx, by = (v * size for v in (ax, ay, bx, by))
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, ((x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2) ** 0.5)
    return max(0.0, min(1.0, size * 0.06 + 0.5 - best))


def arrow(size: int, color: str) -> bytes:
    """An arrow that points down, with free space on its right side."""
    space = size // 2
    return _png([b"".join(
        bytes((*rgb(color), round(255 * _stroke(_ARROW, x + 0.5, y + 0.5, size))))
        for x in range(size)
    ) + bytes(4 * space) for y in range(size)], size + space)


def tick_box(size: int, fill: str, line: str, mark: str | None = None) -> bytes:
    """A round-cornered tick box, ticked if a mark colour is given."""
    radius, inside, edge = size * 0.27, rgb(fill), rgb(line)
    rows = []
    for j in range(size):
        row = b""
        for i in range(size):
            x, y = i + 0.5, j + 0.5
            cx, cy = min(x, size - x), min(y, size - y)
            if cx < radius and cy < radius:
                depth = radius - ((radius - cx) ** 2 + (radius - cy) ** 2) ** 0.5
            else:
                depth = min(cx, cy)
            color = _blend(edge, inside, max(0.0, min(1.0, depth - size / 14 + 0.5)))
            if mark:
                color = _blend(color, rgb(mark), _stroke(_TICK, x, y, size))
            row += bytes((*color, round(255 * max(0.0, min(1.0, depth + 0.5)))))
        rows.append(row)
    return _png(rows, size)


def underline(height: int, thickness: int, color: str) -> bytes:
    """Transparent, with a line at the bottom."""
    line = bytes((*rgb(color), 255)) * 4
    return _png([bytes(16)] * (height - thickness) + [line] * thickness, 4)
