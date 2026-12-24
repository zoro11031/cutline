"""Embroidery files (PES, DST, EXP, JEF and XXX) as cut paths.

Each file is a list of needle moves in 0.1 mm steps. A line runs through every
run of stitches and ends where the needle travels without stitching: at a jump,
a trim, or a thread change. Each thread change starts a new layer.

The record layouts and thread palettes follow pystitch 1.0.1 (MIT License,
https://github.com/inkstitch/pystitch); docs/file-formats.md has the details.
pystitch reads as much of a damaged file as it can. This reader refuses one,
because a design that stops halfway would be cut that way.
"""

from __future__ import annotations

from pathlib import Path

from .importer import Imported, ImportError_, _PointBudget
from .template import CutPath

MAX_BYTES = 20 * 1024 * 1024
MAX_THREADS = 1_000
MAX_PATHS = 100_000
UNIT_MM = 0.1

# For files that name no thread colors, so each thread can still be told apart.
_PLAIN_COLORS = ("#d62728", "#1f77b4", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf")

# Brother's 64 threads (index 1 first) and Janome's 78, as hex colors.
_PEC_THREADS = tuple((
    "0e1f7c 0a55a3 008777 4b6baf ed171f d15c00 913697 e49acb 915fac 9ed67d e8a900 feba35 ffff00 70bc1f "
    "ba9800 a8a8a8 7d6f00 ffffb3 4f5556 000000 0b3d91 770176 293133 2a1301 f64a8a b27624 fcbbc5 fe370f "
    "f0f0f0 6a1c8a a8ddc4 2584bb feb343 fff36b d0a660 d15400 66ba49 134a46 878787 d8ccc6 435607 fdd9de "
    "f993bc 003822 b2afd4 686ab0 efe3b9 f73866 b54b64 132b1a c70156 fe9e32 a8deeb 00673e 4e2990 2f7e20 "
    "ffcccc ffd911 095ba6 f0f970 e3f35b ff9900 fff08d ffc8c8 "
).split())
_JEF_THREADS = tuple((
    "000000 ffffff ffff17 ff6600 2f5933 237336 65c2c8 ab5a96 f669a0 ff0000 b1704e 0b2f84 e4c35d 481a05 "
    "ac9cc7 fcf294 f999b7 fab381 c9a480 970533 a0b8cc 7fc21c e5e5e5 889b9b 98d6bd b2e1e3 368ba0 4f83ab "
    "386a91 071650 f999a2 f9676b e3311f e2a188 b59474 e4cf99 ffcb00 e1add4 c3007e 80004b 540571 b10525 "
    "cae0c0 899856 5c941a 003114 5dae94 4cbf8f 007772 595b61 fffff2 b15818 cb8a07 986c80 98692d 4d3419 "
    "4c330b 33200a 523a97 0d217e 1e77ac b2dd53 f33689 de649e 984161 4c5612 4c881f e4de79 cb8a1a cba21c "
    "ff9805 fcb257 ffe505 f0331f 1a842d 386cae e3c4b4 e3ac81 "
).split())

# Bytes to skip in a PES header, by version: before the hoop name (None where there is none), before the
# image name, and before the counts that lead to the thread list.
_PES_HEADERS = {b"0050": (None, 24, 24), b"0055": (None, 24, 24), b"0056": (None, 24, 24),
                b"0060": (None, 36, 24), b"0070": (None, 36, 24), b"0080": (None, 38, 26),
                b"0090": (14, 30, 34), b"0100": (14, 38, 34)}


class _Reader:
    """The file's bytes. Reading past the end is a refusal."""

    def __init__(self, data: bytes, kind: str):
        self.data, self.kind, self.at = data, kind, 0

    def seek(self, position: int) -> None:
        if not 0 <= position <= len(self.data):
            raise ImportError_(f"The {self.kind} file points to stitches outside the file.")
        self.at = position

    def take(self, count: int) -> bytes:
        found = self.data[self.at:self.at + count]
        if len(found) != count:
            raise ImportError_(f"The {self.kind} file ends before its stitches do. Copy or export it again.")
        self.at += count
        return found

    def uint(self, count: int) -> int:
        return int.from_bytes(self.take(count), "little")

    def refuse(self, code: int):
        raise ImportError_(f"The {self.kind} file has an unknown stitch command (0x{code:02X}) "
                           f"at byte {self.at:,}.")


class _Stitches:
    """Turns needle moves into runs of stitches, one list of runs per thread. y points down."""

    def __init__(self, kind: str):
        self.kind = kind
        self.x = self.y = 0
        self.run: list[tuple[int, int]] = []
        self.threads: list[list[list[tuple[int, int]]]] = [[]]
        self.single = 0     # needle points with a jump on both sides
        self.runs = 0
        self.budget = _PointBudget(f"{kind} file")

    def stitch(self, dx: int, dy: int) -> None:
        self.x += dx
        self.y += dy
        self.budget.spend(1)
        if not self.run or self.run[-1] != (self.x, self.y):
            self.run.append((self.x, self.y))

    def jump(self, dx: int = 0, dy: int = 0) -> None:
        self.end_run()
        self.budget.spend(1)
        self.x += dx
        self.y += dy

    def change(self) -> None:
        self.end_run()
        self.threads.append([])
        if len(self.threads) > MAX_THREADS:
            raise ImportError_(f"The {self.kind} file has more than {MAX_THREADS:,} thread changes.")

    def end_run(self) -> None:
        if len(self.run) > 1:
            self.threads[-1].append(self.run)
            self.runs += 1
            if self.runs > MAX_PATHS:
                raise ImportError_(f"The {self.kind} file has more than {MAX_PATHS:,} separate lines.")
        elif self.run:
            self.single += 1
        self.run = []


def _signed(value: int, bits: int = 8) -> int:
    return value - (1 << bits) if value >> (bits - 1) else value


# --------------------------------------------------------------------------
# One reader per format. Each fills `out` and returns the thread colors in
# order, "" for a thread whose color is unknown.
# --------------------------------------------------------------------------

def _read_dst(source: _Reader, out: _Stitches) -> list[str]:
    def axis(plus_minus):
        return sum(weight * ((record >> plus & 1) - (record >> minus & 1))
                   for weight, plus, minus in plus_minus)

    source.take(512)
    while True:
        record = int.from_bytes(source.take(3), "big")
        command = record & 0xFF
        if command & 0x03 != 0x03:      # set in every record
            raise ImportError_(f"The DST file has a damaged stitch at byte {source.at - 3:,}.")
        if command & 0xF3 == 0xF3:
            return []
        dx = axis(((81, 2, 3), (27, 10, 11), (9, 18, 19), (3, 8, 9), (1, 16, 17)))
        dy = -axis(((81, 5, 4), (27, 13, 12), (9, 21, 20), (3, 15, 14), (1, 23, 22)))
        if command & 0xC3 == 0xC3:
            out.change()
            out.jump(dx, dy)
        elif command & 0xC0:            # a jump, or a sequin
            out.jump(dx, dy)
        else:
            out.stitch(dx, dy)


def _read_exp(source: _Reader, out: _Stitches) -> list[str]:
    # EXP has no end mark: the stitches run to the end of the file.
    while source.at < len(source.data):
        first, second = source.take(2)
        if first != 0x80:
            out.stitch(_signed(first), -_signed(second))
            continue
        x, y = source.take(2)
        dx, dy = _signed(x), -_signed(y)
        if second == 0x80:              # trim; its two bytes are not a move
            out.jump()
        elif second == 0x04:
            out.jump(dx, dy)
        elif second == 0x02:
            out.stitch(dx, dy)
        elif second == 0x01:
            out.change()
            out.jump(dx, dy)
        else:
            source.refuse(second)
    return []


def _read_jef(source: _Reader, out: _Stitches) -> list[str]:
    start = source.uint(4)
    source.seek(24)
    count = source.uint(4)
    source.seek(116)
    if count > MAX_THREADS:
        raise ImportError_(f"The JEF file has more than {MAX_THREADS:,} thread changes.")
    colors = []
    for _ in range(count):
        index = abs(_signed(source.uint(4), 32))
        if index == 0:                  # a stop: the same thread goes on
            colors.append(colors[-1] if colors else "")
        else:
            colors.append("#" + _JEF_THREADS[index - 1] if index <= len(_JEF_THREADS) else "")
    if start < source.at:
        raise ImportError_("The JEF file is damaged: its stitches overlap its header.")
    source.seek(start)
    while True:
        first, second = source.take(2)
        if first != 0x80:
            out.stitch(_signed(first), -_signed(second))
            continue
        if second == 0x10:
            return colors
        x, y = source.take(2)
        if second == 0x02:
            out.jump(_signed(x), -_signed(y))
        elif second == 0x01:
            out.change()
        else:
            source.refuse(second)


def _read_xxx(source: _Reader, out: _Stitches) -> list[str]:
    source.seek(0x27)
    count = source.uint(2)
    source.take(0x100 - source.at)
    while True:
        first = source.uint(1)
        if first in (0x7D, 0x7E):       # a long move
            dx, dy = source.uint(2), source.uint(2)
            out.jump(_signed(dx, 16), -_signed(dy, 16))
            continue
        second = source.uint(1)
        if first != 0x7F:
            out.stitch(_signed(first), -_signed(second))
            continue
        x, y = source.take(2)
        if second in (0x01, 0x03):      # a jump, or a trim
            out.jump(_signed(x), -_signed(y))
        elif second == 0x08 or 0x0A <= second <= 0x17:
            out.change()
        elif second in (0x7F, 0x18):
            break
        else:
            source.refuse(second)
    # The colors follow two unused bytes: 0, red, green, blue.
    table = source.data[source.at + 2:source.at + 2 + 4 * min(count, MAX_THREADS)]
    return ["#" + table[i + 1:i + 4].hex() for i in range(0, len(table) - 3, 4)]


def _pes_threads(source: _Reader) -> list[str]:
    """The thread list in a PES header, or [] for a version without one or a header that cannot be followed.
    The stitches carry palette colors of their own, so a header that is not understood loses only the
    exact shades."""
    skips = _PES_HEADERS.get(source.data[4:8])
    if skips is None:
        return []

    def text():
        source.take(source.uint(1))

    hoop, image, counts = skips
    try:
        source.seek(16)
        for _ in range(5):              # name, category, author, keywords, comments
            text()
        if hoop is not None:
            source.take(hoop)
            text()
        source.take(image)
        text()
        source.take(counts)
        if any(source.take(6)):         # fills, motifs or feather patterns come before the threads
            return []
        colors = []
        for _ in range(min(source.uint(2), MAX_THREADS)):
            text()
            colors.append("#" + source.take(3).hex())
            source.take(5)
            for _ in range(3):
                text()
        return colors
    except ImportError_:
        return []


def _read_pes(source: _Reader, out: _Stitches) -> list[str]:
    magic = source.take(8)
    if magic == b"#PEC0001":
        start, chart = 8, []
    elif magic.startswith(b"#PES"):
        start = source.uint(4)
        chart = _pes_threads(source)
    else:
        raise ImportError_("This is not a PES file.")
    source.seek(start)
    if source.take(3) != b"LA:":
        raise ImportError_("The PES file is damaged: its stitches are not where its header says.")
    source.take(45)
    count = (source.uint(1) + 1) % 256  # 0xFF stands for no threads
    indexes = source.take(count)
    colors = ["#" + _PEC_THREADS[index - 1] if 1 <= index <= len(_PEC_THREADS) else "" for index in indexes]
    if len(chart) >= count:
        colors = chart
    elif chart:
        # A shorter list has each thread once, in the order the palette numbers first appear.
        listed = dict(zip(dict.fromkeys(indexes), chart))
        colors = [listed.get(index, color) for index, color in zip(indexes, colors)]
    source.seek(start)
    source.take(532)

    def axis(first):
        """(distance, whether the needle is up) from a one or two byte value."""
        if not first & 0x80:
            return _signed(first, 7), False
        return _signed((first & 0x0F) << 8 | source.uint(1), 12), bool(first & 0x30)

    while True:
        first = source.uint(1)
        following = source.data[source.at:source.at + 1]
        if first == 0xFF and following == b"\x00":
            return colors
        if first == 0xFE and following == b"\xb0":
            source.take(2)
            out.change()
            continue
        dx, up = axis(first)
        dy, also_up = axis(source.uint(1))
        (out.jump if up or also_up else out.stitch)(dx, dy)


_READERS = {".pes": _read_pes, ".dst": _read_dst, ".exp": _read_exp, ".jef": _read_jef, ".xxx": _read_xxx}


def _outline(run) -> tuple[list[tuple[int, int]], bool]:
    """(points, closed). A run that comes back to its first point and touches no other point twice is a
    closed outline, such as an applique placement line."""
    if len(run) > 3 and run[0] == run[-1] and len(set(run)) == len(run) - 1:
        return run[:-1], True
    return run, False


def load(path) -> Imported:
    """Read an embroidery file, chosen by extension."""
    suffix = Path(path).suffix.lower()
    kind = suffix[1:].upper()
    with open(path, "rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ImportError_(f"{kind} file exceeds the {MAX_BYTES // (1024 * 1024)} MiB size limit.")
    out = _Stitches(kind)
    colors = _READERS[suffix](_Reader(data, kind), out)
    out.end_run()
    runs = [point for thread in out.threads for run in thread for point in run]
    if not runs:
        raise ImportError_(f"The {kind} file has no lines of stitches.")
    left, top = min(x for x, _ in runs), min(y for _, y in runs)
    width, height = max(x for x, _ in runs) - left, max(y for _, y in runs) - top

    paths, number = [], 0
    for index, thread in enumerate(out.threads):
        if not thread:
            continue
        number += 1
        color = (colors[index] if index < len(colors) else "") or _PLAIN_COLORS[(number - 1) % len(_PLAIN_COLORS)]
        for run in thread:
            points, closed = _outline(run)
            paths.append(CutPath(tuple([((x - left) * UNIT_MM, (y - top) * UNIT_MM) for x, y in points]),
                                 closed, f"Color {number}|{color}", layer=(f"Color {number}",)))
    warnings = ["Every stitch is a line to cut, in one layer per thread color. "
                "In Design, delete the fill and satin stitches you do not want to cut."]
    if out.single:
        warnings.append(f"{out.single:,} single stitch(es) between jumps have no length and were left out.")
    return Imported(tuple(paths), width * UNIT_MM, height * UNIT_MM, str(path),
                    f"{kind} stitches are in 0.1 mm steps", warnings)
