"""The tool path a cut stream carries, move by move, for the sheet preview.

This reads the bytes the job checks and sends, not the paths they were built
from, so the picture is of what the cutter is told: every cut in the order it
is made, the tool-up travel between cuts, and the holder, force and speed
each cut is made with.

Point Overcut is the one thing drawn that is not a move in the stream: the
stream carries it as a setting (FF) and the cutter makes the extra cuts itself.
The view draws them from that setting, at the corners it takes the cutter to mean
(ToolPath.overcuts).

Playback follows distance. What a speed setting is in millimeters per second
is disputed (docs/how-it-works.md, Materials and presets), so every move plays
at one rate and the preview gives no time.
"""

from __future__ import annotations

import bisect
import ctypes
import dataclasses
import functools
import gc
import math
import struct
from typing import NamedTuple

from . import _native

COLOR_MODES = {"order": "Cut order", "pass": "Pass", "settings": "Tool and settings"}
# Millimetres of tool movement per second of playback at 1×.
PLAYBACK_MM_PER_S = 100.0
PLAYBACK_SPEEDS = {0.25: "0.25×", 0.5: "0.5×", 1.0: "1×", 2.0: "2×", 4.0: "4×", 8.0: "8×", 16.0: "16×"}

TRAVEL_COLOR = "#75808c"
# Point Overcut's start and end extensions: a color no cut, travel or tool marker has. They are
# tenths of a millimeter long, a pixel or two at the zoom the sheet opens at, so each corner they are
# made at is ringed too, OVERCUT_RING_PX across the screen whatever the zoom.
OVERCUT_COLOR = "#0b7285"
OVERCUT_RING_PX = 4.0
# The cutter overcuts "straight corners", not curves, and nothing in the stream says which
# vertices it takes for corners. A curve arrives as short chords that turn a few degrees each,
# so the view takes a turn of at least this much for a corner. It is this program's reading.
OVERCUT_CORNER_DEGREES = 30.0
PENDING_COLOR = "#bcc4cc"
# The tool marker: a crosshair while the blade is down, a triangle pointing up while the tool is lifted.
HEAD_COLOR = "#d6336c"
LIFTED_HEAD_COLOR = "#7048e8"
# A legend row's third field is False for a line, True for a dashed line, or one of these for a tool marker.
MARKER_DOWN, MARKER_UP = "down", "up"
# ... or this, for the cut-order ramp from its first color to its last.
RAMP = "ramp"
BLOCKED_LABEL = "Blocked: this job will not be sent"
# The cut-order ramp: matplotlib's viridis up to its green, without the yellow end that is lost on white paper.
_ORDER_RAMP = ((68, 1, 84), (59, 82, 139), (33, 145, 140), (53, 183, 121))
ORDER_STOPS = tuple("#%02x%02x%02x" % stop for stop in _ORDER_RAMP)      # the ramp's colors, evenly spaced
# Okabe and Ito's palette for color-blind readers, without yellow.
_PALETTE = ("#0072b2", "#d55e00", "#009e73", "#cc79a7", "#e69f00", "#56b4e9")


def rgb(color):
    """A #rrggbb color as three floats from 0 to 1."""
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _ramp(fraction):
    scaled = min(1.0, max(0.0, fraction)) * (len(_ORDER_RAMP) - 1)
    lower = min(int(scaled), len(_ORDER_RAMP) - 2)
    low, high = _ORDER_RAMP[lower], _ORDER_RAMP[lower + 1]
    return "#%02x%02x%02x" % tuple(round(a + (b - a) * (scaled - lower)) for a, b in zip(low, high))


@dataclasses.dataclass(frozen=True)
class Block:
    """The tool state a run of cuts is made with, as the stream set it."""

    holder: int
    force: int | None
    speed: int | None
    depth: int | None = None
    # Point Overcut's (start, end) extensions in mm; (0, 0) when it is off.
    overcut_mm: tuple[float, float] = (0.0, 0.0)

    @property
    def label(self):
        parts = [f"Holder {self.holder}"]
        for name, value in (("force", self.force), ("speed", self.speed), ("depth", self.depth)):
            if value is not None:
                parts.append(f"{name} {value}")
        if any(self.overcut_mm):
            parts.append("corner overcut {:g}+{:g} mm".format(*self.overcut_mm))
        return ", ".join(parts)


@dataclasses.dataclass(frozen=True)
class Move:
    """One straight move in sheet millimeters."""

    start: tuple[float, float]
    end: tuple[float, float]
    cut: bool             # False: the tool is up
    path: int             # the cut this is part of or travels to; the cut count once the cuts are done
    block: int            # index into ToolPath.blocks; meaningful on cuts
    passes: int           # times the blade has been along this stretch, this move included
    begins_mm: float      # tool movement before this move
    length_mm: float

    @property
    def ends_mm(self):
        return self.begins_mm + self.length_mm


@dataclasses.dataclass(frozen=True)
class Stroke:
    """Consecutive moves drawn alike, as one polyline."""

    points: tuple[tuple[float, float], ...]
    marks: tuple[float, ...]     # tool movement at each point
    cut: bool
    color: str
    starts_cut: bool             # its first point is where a cut begins
    key: str = "cuts"            # which row of the legend it belongs to, and is shown or hidden with

    @property
    def begins_mm(self):
        return self.marks[0]

    @property
    def ends_mm(self):
        return self.marks[-1]

    def upto(self, distance_mm):
        """The part of the polyline the tool has covered by distance_mm."""
        if distance_mm >= self.ends_mm:
            return self.points
        if distance_mm <= self.begins_mm:
            return self.points[:1]
        last = bisect.bisect_right(self.marks, distance_mm) - 1
        (ax, ay), (bx, by) = self.points[last], self.points[last + 1]
        fraction = (distance_mm - self.marks[last]) / (self.marks[last + 1] - self.marks[last])
        return self.points[:last + 1] + ((ax + (bx - ax) * fraction, ay + (by - ay) * fraction),)


class _Columns(NamedTuple):
    """The moves of a tool path as parallel lists, which is how the native reader returns them."""

    ends: list           # (x, y) where each move ends
    begins: list         # tool movement before each move
    lengths: list
    paths: list
    blocks: list
    passes: list
    cut: list            # bool for each move


@dataclasses.dataclass(frozen=True)
class ToolPath:
    # A path from decode() keeps its moves as columns and makes the Move objects only when
    # .moves is read (see __getattr__); the drawing code works from the columns.
    moves: tuple[Move, ...] = dataclasses.field(default_factory=tuple)
    blocks: tuple[Block, ...] = ()
    cuts: int = 0
    start: tuple[float, float] = (0.0, 0.0)

    def __getattr__(self, name):
        if name != "moves" or "_cols" not in self.__dict__:
            raise AttributeError(name)
        cols = self.__dict__["_cols"]
        starts = [self.start] + cols.ends[:-1]
        new = object.__new__
        moves = []
        # Tens of thousands of long-lived objects are made at once; collection passes over them find nothing.
        collecting = gc.isenabled()
        gc.disable()
        try:
            for start, end, cut, path, block, passes, begin, length in zip(
                    starts, cols.ends, cols.cut, cols.paths, cols.blocks, cols.passes, cols.begins, cols.lengths):
                move = new(Move)
                fields = move.__dict__
                fields["start"], fields["end"], fields["cut"], fields["path"] = start, end, cut, path
                fields["block"], fields["passes"], fields["begins_mm"], fields["length_mm"] = block, passes, begin, length
                moves.append(move)
        finally:
            if collecting:
                gc.enable()
        self.__dict__["moves"] = moves = tuple(moves)
        return moves

    @functools.cached_property
    def _columns(self):
        if "_cols" in self.__dict__:
            return self.__dict__["_cols"]
        moves = self.moves
        return _Columns([move.end for move in moves], [move.begins_mm for move in moves],
                        [move.length_mm for move in moves], [move.path for move in moves],
                        [move.block for move in moves], [move.passes for move in moves],
                        [move.cut for move in moves])

    @property
    def move_count(self):
        return len(self._columns.cut)

    # Worked out once: playback asks for these on every frame.
    @functools.cached_property
    def cut_mm(self):
        cols = self._columns
        return sum(length for length, cut in zip(cols.lengths, cols.cut) if cut)

    @functools.cached_property
    def travel_mm(self):
        cols = self._columns
        return sum(length for length, cut in zip(cols.lengths, cols.cut) if not cut)

    @property
    def total_mm(self):
        cols = self._columns
        return cols.begins[-1] + cols.lengths[-1] if cols.cut else 0.0

    @functools.cached_property
    def max_passes(self):
        cols = self._columns
        return max((passes for passes, cut in zip(cols.passes, cols.cut) if cut), default=0)

    @functools.cached_property
    def begins(self):
        return self._columns.begins

    @functools.cached_property
    def _ends_mm(self):
        cols = self._columns
        return [begin + length for begin, length in zip(cols.begins, cols.lengths)]

    @functools.cached_property
    def overcuts(self):
        """Point Overcut as the cutter is set to make it: (from, to, tool movement at
        the corner) for each extension, in the order the tool reaches the corners.

        At a corner the blade cuts on past it by the end extension, lifts, and comes down
        again short of it by the start extension, on the line of the next segment. None of
        that is a move in the stream, so these are worked out from the setting each cut is
        made with, at every vertex where the cut turns OVERCUT_CORNER_DEGREES or more. The
        corner a closed cut starts and ends on is one of them, reached as the cut closes.
        A corner cut again on a later pass is listed once, and a cut that turns straight back on
        itself, as a second pass of an open cut does at its end, is not a corner. Each extension
        runs from its corner, so a drawing can mark the corner at its first point."""
        if not any(any(block.overcut_mm) for block in self.blocks):
            return ()
        limit = math.cos(math.radians(OVERCUT_CORNER_DEGREES))
        joints, first = [], {}
        for index, move in enumerate(self.moves):
            if not move.cut:
                continue
            first.setdefault(move.path, move)
            following = self.moves[index + 1] if index + 1 < len(self.moves) else None
            if following is not None and following.cut and following.path == move.path:
                joints.append((move, following, following.begins_mm))
            elif move.end == first[move.path].start and move is not first[move.path]:
                joints.append((move, first[move.path], move.ends_mm))       # the seam of a closed cut
        out, seen = [], set()
        for before, after, at in joints:
            start_mm, end_mm = self.blocks[after.block].overcut_mm
            if not (start_mm or end_mm) or not (before.length_mm and after.length_mm):
                continue
            ax, ay = ((b - a) / before.length_mm for a, b in zip(before.start, before.end))
            bx, by = ((b - a) / after.length_mm for a, b in zip(after.start, after.end))
            turn = ax * bx + ay * by
            if turn > limit or turn < -1 + 1e-9:
                continue            # not a corner: the cut runs on, bends as a curve does, or turns back
            x, y = after.start
            for extension in (((x, y), (x + ax * end_mm, y + ay * end_mm)) if end_mm else None,
                              ((x, y), (x - bx * start_mm, y - by * start_mm)) if start_mm else None):
                if extension is None:
                    continue
                key = tuple(round(value, 3) for point in extension for value in point)
                if key not in seen:
                    seen.add(key)
                    out.append((*extension, at))
        return tuple(out)

    def bounds(self):
        """(left, top, right, bottom) of everything the tool visits."""
        ends = self._columns.ends
        xs = [self.start[0]] + [end[0] for end in ends]
        ys = [self.start[1]] + [end[1] for end in ends]
        return min(xs), min(ys), max(xs), max(ys)

    def locate(self, distance_mm):
        """The move under way at distance_mm and where the tool is: (index, (x, y))."""
        cols = self._columns
        if not cols.cut:
            return None, self.start
        distance_mm = min(max(distance_mm, 0.0), self.total_mm)
        index = min(bisect.bisect_right(cols.begins, distance_mm) - 1, len(cols.cut) - 1)
        end = cols.ends[index]
        if distance_mm >= self._ends_mm[index]:
            return index, end
        start = cols.ends[index - 1] if index else self.start
        fraction = (distance_mm - cols.begins[index]) / cols.lengths[index]
        return index, tuple(a + (b - a) * fraction for a, b in zip(start, end))

    def tool(self, distance_mm):
        """Where the tool is at distance_mm and whether the blade is down: ((x, y), cutting)."""
        index, point = self.locate(distance_mm)
        return point, index is not None and self._columns.cut[index]

    def _style(self, cut, path, block, passes, color_by):
        """The (color, legend key) of a move with these fields."""
        if not cut:
            return TRAVEL_COLOR, "travel"
        if color_by == "pass":
            # Passes past the palette share a color with an earlier one, and its row.
            n = (passes - 1) % len(_PALETTE)
            return _PALETTE[n], f"pass{n + 1}"
        if color_by == "settings":
            return _PALETTE[block % len(_PALETTE)], f"block{block}"
        return _ramp(path / (self.cuts - 1) if self.cuts > 1 else 0.0), "cuts"

    def color(self, move, color_by):
        return self._style(move.cut, move.path, move.block, move.passes, color_by)[0]

    def key(self, move, color_by):
        """The legend row a move belongs to: what is shown or hidden together."""
        return self._style(move.cut, move.path, move.block, move.passes, color_by)[1]

    def strokes(self, color_by="order"):
        """The moves as polylines, in the order the tool makes them."""
        cols = self._columns
        cut, paths = cols.cut, cols.paths
        # A run ends where a cut begins or the legend row changes; the row is a function of `state`.
        if color_by == "pass":
            states = [(passes - 1) % len(_PALETTE) if c else -1 for passes, c in zip(cols.passes, cut)]
        elif color_by == "settings":
            states = [block if c else -1 for block, c in zip(cols.blocks, cut)]
        else:
            states = [-1 if not c else 0 for c in cut]
        firsts = []              # index of each run's first move
        prev_cut, prev_path, prev_state = False, -1, None
        for index, (c, path, state) in enumerate(zip(cut, paths, states)):
            if c and (not prev_cut or prev_path != path):
                firsts.append(index)
            elif state != prev_state:
                firsts.append(index)
            prev_cut, prev_path, prev_state = c, path, state
        ends, ends_mm, begins = cols.ends, self._ends_mm, cols.begins
        out = []
        bounds = firsts + [len(cut)]
        for first, last in zip(firsts, bounds[1:]):
            color, key = self._style(cut[first], paths[first], cols.blocks[first], cols.passes[first], color_by)
            out.append(Stroke((ends[first - 1] if first else self.start, *ends[first:last]),
                              (begins[first], *ends_mm[first:last]),
                              cut[first], color, bool(cut[first]) and (
                                  first == 0 or not cut[first - 1] or paths[first - 1] != paths[first]), key))
        # The corner extensions come last, so they are drawn over the cuts they belong to;
        # each appears when the tool reaches its corner.
        return (tuple(out)
                + tuple(Stroke((start, end), (at, at), True, OVERCUT_COLOR, False, "overcut")
                        for start, end, at in self.overcuts))

    def legend(self, color_by="order"):
        """What the colors and the tool marker's two shapes mean: (color, label, style, key) rows.

        style is False for a line, True for a dashed one, RAMP, or a tool marker.
        A row with a key can be switched off: its strokes carry the same key.
        """
        if not self.cuts:
            return ()
        if color_by == "pass":
            # Passes past the palette share an earlier pass's color and its row, so the row names them all.
            shared = [range(n + 1, self.max_passes + 1, len(_PALETTE)) for n in range(min(self.max_passes, len(_PALETTE)))]
            rows = [(_PALETTE[n], ("Pass " if len(passes) == 1 else "Passes ") + ", ".join(map(str, passes)),
                     False, f"pass{n + 1}") for n, passes in enumerate(shared)]
        elif color_by == "settings":
            cols = self._columns
            used = sorted({block for block, cut in zip(cols.blocks, cols.cut) if cut})
            rows = [(_PALETTE[n % len(_PALETTE)], self.blocks[n].label, False, f"block{n}") for n in used]
        elif self.cuts == 1:
            rows = [(_ramp(0), "The only cut", False, "cuts")]
        else:
            rows = [(_ramp(0), f"Cuts, first to last ({self.cuts})", RAMP, "cuts")]
        if self.overcuts:
            # Said in the row: these are not moves the job sends.
            rows.append((OVERCUT_COLOR, "Point Overcut (simulated)", False, "overcut"))
        if self.travel_mm:
            rows.append((TRAVEL_COLOR, "Travel, tool up", True, "travel"))
        rows += [(HEAD_COLOR, "Tool, blade down", MARKER_DOWN, None), (LIFTED_HEAD_COLOR, "Tool, lifted", MARKER_UP, None)]
        return tuple(rows)

    def describe(self, distance_mm):
        """One line for the place playback has reached."""
        if not self.move_count:
            return "This job has no cuts."
        if distance_mm >= self.total_mm:
            text = (f"{self.cuts} cut{'' if self.cuts == 1 else 's'} · {self.cut_mm:,.0f} mm cut · "
                    f"{self.travel_mm:,.0f} mm travel")
            return text + (f" · up to {self.max_passes} passes" if self.max_passes > 1 else "")
        index, _ = self.locate(distance_mm)
        cols = self._columns
        path = cols.paths[index]
        if not cols.cut[index]:
            text = (f"Travel to cut {path + 1} of {self.cuts}" if path < self.cuts
                    else "Travel to the end position")
        else:
            text = f"Cut {path + 1} of {self.cuts}"
            if self.max_passes > 1:
                text += f" · pass {cols.passes[index]}"
            text += f" · {self.blocks[cols.blocks[index]].label}"
        return f"{text} · {distance_mm:,.0f} of {self.total_mm:,.0f} mm"


def frame(strokes, position_mm, hidden=()):
    """What one frame shows: (stroke index, its points so far) for each stroke the tool has begun,
    less the ones whose legend row is switched off."""
    return [(index, stroke.upto(position_mm)) for index, stroke in enumerate(strokes)
            if stroke.begins_mm < position_mm and stroke.key not in hidden]


def decode(stream: bytes, origin_mm=(0.0, 0.0)) -> ToolPath:
    """Read a cut stream into moves.

    The stream measures from origin_mm: the registration origin, or the sheet
    corner without registration. The tool starts there, as toolpath.schedule
    assumes. The calibration offset is already in the stream's coordinates,
    so the moves land where the blade does. The native reader does the walk."""
    fns = _preview_native()
    decode_fn, free_fn = fns
    raw = stream if isinstance(stream, bytes) else bytes(stream)
    ox, oy = origin_mm
    out_ptr, out_len = ctypes.c_void_p(), ctypes.c_size_t()
    code = decode_fn(raw, len(raw), float(ox), float(oy), ctypes.byref(out_ptr), ctypes.byref(out_len))
    if code != 0 or not out_ptr.value:
        _native.raise_status("Reading the cut stream", code, _PREVIEW_STATUS)
    try:
        view = memoryview(ctypes.string_at(out_ptr.value, out_len.value))
        count, n_blocks, cuts, _reserved, sx, sy = _PREVIEW_HEADER.unpack_from(view, 0)
        at = _PREVIEW_HEADER.size
        blocks = []
        for _ in range(n_blocks):
            holder, force, speed, depth, over_start, over_end, flags, _pad = _PREVIEW_BLOCK.unpack_from(view, at)
            at += _PREVIEW_BLOCK.size
            blocks.append(Block(holder, force if flags & 1 else None, speed if flags & 2 else None,
                                depth if flags & 4 else None, (over_start / 10, over_end / 10)))
        columns = []
        for code_, width in (("d", 8),) * 4 + (("I", 4),) * 3 + (("B", 1),):
            columns.append(view[at:at + count * width].cast(code_).tolist())
            at += count * width
    finally:
        free_fn(out_ptr, out_len)
    end_x, end_y, begins, lengths, paths, block_of, passes, cut = columns
    path = object.__new__(ToolPath)
    fields = path.__dict__
    fields["blocks"], fields["cuts"], fields["start"] = tuple(blocks), cuts, (ox, oy)
    fields["_cols"] = _Columns(list(zip(end_x, end_y)), begins, lengths, paths, block_of, passes, list(map(bool, cut)))
    return path


_PREVIEW_HEADER = struct.Struct("<IIIIdd")
_PREVIEW_BLOCK = struct.Struct("<8q")
_preview_fns = None
_PREVIEW_STATUS = {
    0: "the native library returned no output",
    1: "internal decoding error",
    2: "the stream is malformed",
    3: "the stream is too large",
}


def _preview_native():
    global _preview_fns
    lib = _native.require()
    if _preview_fns is None or _preview_fns[0] is not lib:
        fn = lib.cutline_core_preview_decode
        fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_double, ctypes.c_double,
                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]
        fn.restype = ctypes.c_int
        _preview_fns = (lib, fn, lib.cutline_core_free_buffer)
    return _preview_fns[1:]


def from_job(job) -> ToolPath:
    """The tool path of a built job, placed on its sheet."""
    return decode(job.stream, job.marks.origin_mm if job.registration else (0.0, 0.0))


class Playback:
    """Where a simulated cut has got to. A frontend's timer calls advance()."""

    def __init__(self):
        self.total_mm = 0.0
        self.position_mm = 0.0
        self.speed = 1.0
        self.playing = False

    def load(self, total_mm):
        """A new tool path: show all of it, stopped."""
        self.total_mm = self.position_mm = total_mm
        self.playing = False

    @property
    def fraction(self):
        return self.position_mm / self.total_mm if self.total_mm else 1.0

    def play(self):
        if not self.total_mm:
            return
        if self.position_mm >= self.total_mm:
            self.position_mm = 0.0
        self.playing = True

    def pause(self):
        self.playing = False

    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def seek(self, fraction):
        """Move to a fraction of the job."""
        self.position_mm = min(1.0, max(0.0, fraction)) * self.total_mm

    def advance(self, seconds):
        """Play for seconds of wall time. Stops at the end. Returns whether the tool moved."""
        if not self.playing:
            return False
        self.position_mm = min(self.total_mm, self.position_mm + seconds * PLAYBACK_MM_PER_S * self.speed)
        if self.position_mm >= self.total_mm:
            self.playing = False
        return True
