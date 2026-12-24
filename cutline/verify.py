"""Decode a built cut stream and check it against what was asked for.

The job is assembled, then taken apart again and compared with the requested
layout and settings, and if any of it disagrees nothing is sent.  Card is expensive and a cut is destructive
in a way a print is not - a print on the wrong settings is a wasted sheet, a
cut on the wrong coordinates is a wasted sheet *and* a blade dragged across
the platen.

The checks that matter are the geometric ones.  Force and speed landing
correctly only proves the stream was built; measuring every decoded card back
to 63.00 x 88.00 mm proves the whole chain - layout, mark origin shift, unit
conversion, (y, x) swap and arc flattening - is right.  That is the check
worth running before every job.
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
import itertools
import math
import operator
import struct

from . import _native, graphtec, toolpath
from .geometry import Grid, Rect

# A decoded card must measure its nominal size to within this.  One
# Silhouette unit is 0.05 mm, and arc flattening is held to half of that, so
# anything above ~0.1 mm is a real error rather than quantization.
SIZE_TOLERANCE_MM = 0.12

# How far a decoded card corner may sit from where the grid put it.
POSITION_TOLERANCE_MM = 0.12


@dataclasses.dataclass
class Decoded:
    """What was found in a stream."""

    commands: list[str] = dataclasses.field(default_factory=list)
    force: int | None = None
    speed: int | None = None
    # Every value seen, not just the last. The Cameo 4 dialect sends the
    # pressure twice (upstream does it and does not know why), so checking
    # only the final FX would miss a stream whose first one was wrong - a
    # liveness probe caught exactly that.
    forces: list[int] = dataclasses.field(default_factory=list)
    speeds: list[int] = dataclasses.field(default_factory=list)
    holders: list[int] = dataclasses.field(default_factory=list)
    depth: int | None = None
    holder: int | None = None
    blade_diameter_mm: float | None = None
    acceleration: list[int] = dataclasses.field(default_factory=list)
    preamble_present: bool = False
    mark_type: str | None = None
    scan_command: str | None = None
    scan_args_mm: tuple[float, ...] | None = None
    # Each path is a list of (x, y) in mark-relative mm, as sent.
    paths: list[list[tuple[float, float]]] = dataclasses.field(
        default_factory=list)

    def __getattr__(self, name):
        # The native decoder stores the path coordinates as packed doubles and
        # builds `paths` from them the first time it is read.
        if name == "paths":
            pending = self.__dict__.pop("_pending_paths", None)
            if pending is not None:
                paths = _unpack_native_paths(*pending)
                self.paths = paths
                return paths
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    @property
    def closed_paths(self) -> list[list[tuple[float, float]]]:
        """Paths whose last point returns to the first: whole cards."""
        out = []
        for p in self.paths:
            if len(p) > 2 and abs(p[0][0] - p[-1][0]) < 1e-6 \
                    and abs(p[0][1] - p[-1][1]) < 1e-6:
                out.append(p)
        return out

    def path_bboxes(self) -> list[Rect]:
        return [Rect.around(p) for p in self.paths]

    def trimmed(self) -> "Decoded":
        """The same stream with Software Overcut's 0.1 mm lead-in and lead-out taken off each path that has
        both, so closure and size are judged on the contour itself. A lead is recognized only where it
        continues the neighboring edge in a straight line."""
        return dataclasses.replace(self, paths=[_trim_software_overcut(p) for p in self.paths])


def _is_lead(edge_from, edge_to, lead_from, lead_to):
    """True when lead_from->lead_to is a Software Overcut lead running the way of edge_from->edge_to. Both
    ends of a 0.1 mm lead are rounded to 0.05 mm plotter units, which can stretch it to about 0.17 mm and
    turn it by up to about 45 degrees, so it is matched loosely; the scheduled-geometry check holds every
    vertex to the plan exactly."""
    edge = (edge_to[0] - edge_from[0], edge_to[1] - edge_from[1])
    lead = (lead_to[0] - lead_from[0], lead_to[1] - lead_from[1])
    length, edge_length = math.hypot(*lead), math.hypot(*edge)
    if not 0.04 <= length <= 0.17 or edge_length < 1e-9:
        return False
    return (lead[0] * edge[0] + lead[1] * edge[1]) / (length * edge_length) > 0.7


def _trim_software_overcut(path):
    """The path without a lead-in along its first edge and a lead-out along its last, when it has both.
    Rounding to plotter units can repeat a point, so each edge runs to the next distinct one."""
    if len(path) < 5:
        return path
    after = next((p for p in path[2:] if p != path[1]), None)
    before = next((p for p in reversed(path[:-2]) if p != path[-2]), None)
    if (after is not None and before is not None and _is_lead(path[1], after, path[0], path[1])
            and _is_lead(before, path[-2], path[-2], path[-1])):
        return path[1:-1]
    return path


_NATIVE_HEADER = struct.Struct("<12Iqd")
_NATIVE_FLAG_PREAMBLE = 1 << 0
_NATIVE_FLAG_DEPTH = 1 << 1
_NATIVE_FLAG_BLADE_DIAMETER = 1 << 2
_NATIVE_FLAG_MARK_TYPE = 1 << 3
_NATIVE_FLAG_SCAN_COMMAND = 1 << 4
_NATIVE_SCAN_COMMANDS = (None, "TB123", "TB124", "TB23")
_NATIVE_MARK_TYPES = {b"0": "original/SD", b"2": "Cameo/Portrait"}

_native_lib_cache: ctypes.CDLL | None = None
# Status 2 means a command did not parse; the Python decoder then raises its
# own error for that stream.
_DECODE_PARSE = 2
_DECODE_STATUS = {
    0: "the native library returned no output",
    1: "a required pointer was null",
    3: "the stream is too large",
    4: "the native library hit an internal error",
}
_native_decode_fn = None
_native_free_fn = None


def _native_decoder():
    global _native_lib_cache, _native_decode_fn, _native_free_fn
    lib = _native.load()
    if lib is None:
        return None, None
    if lib is not _native_lib_cache:
        try:
            decode_fn = lib.cutline_core_decode_gpgl
            free_fn = lib.cutline_core_free_buffer
        except AttributeError:
            return None, None
        decode_fn.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_size_t),
        ]
        decode_fn.restype = ctypes.c_int32
        _native_lib_cache = lib
        _native_decode_fn = decode_fn
        _native_free_fn = free_fn
    return _native_decode_fn, _native_free_fn


def _decode_native(stream: bytes) -> Decoded | None:
    decode_fn, free_fn = _native_decoder()
    if decode_fn is None:
        return None

    raw_bytes = stream if isinstance(stream, bytes) else bytes(stream)
    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    rc = decode_fn(raw_bytes, len(raw_bytes), ctypes.byref(out_ptr), ctypes.byref(out_len))
    if rc == _DECODE_PARSE:
        return None
    if rc != 0 or not out_ptr.value:
        _native.raise_status("Decoding the cut stream", rc, _DECODE_STATUS)

    try:
        # One copy of the whole output; everything below reads from it.
        buf = ctypes.string_at(out_ptr.value, out_len.value)
    finally:
        free_fn(out_ptr, out_len)

    (
        body_offset,
        flags,
        scan_cmd_code,
        mark_start,
        mark_len,
        n_forces,
        n_speeds,
        n_holders,
        n_accel,
        n_scan_args,
        n_paths,
        n_points,
        depth_val,
        diam_val,
    ) = _NATIVE_HEADER.unpack_from(buf, 0)

    offset = _NATIVE_HEADER.size
    if n_forces:
        forces = list(struct.unpack_from(f"<{n_forces}q", buf, offset))
        offset += n_forces * 8
    else:
        forces = []

    if n_speeds:
        speeds = list(struct.unpack_from(f"<{n_speeds}q", buf, offset))
        offset += n_speeds * 8
    else:
        speeds = []

    if n_holders:
        holders = list(struct.unpack_from(f"<{n_holders}q", buf, offset))
        offset += n_holders * 8
    else:
        holders = []

    if n_accel:
        acceleration = list(struct.unpack_from(f"<{n_accel}q", buf, offset))
        offset += n_accel * 8
    else:
        acceleration = []

    if flags & _NATIVE_FLAG_SCAN_COMMAND:
        scan_command = _NATIVE_SCAN_COMMANDS[scan_cmd_code]
        scan_args_mm: tuple[float, ...] | None = (
            struct.unpack_from(f"<{n_scan_args}d", buf, offset) if n_scan_args else ()
        )
        offset += n_scan_args * 8
    else:
        scan_command = None
        scan_args_mm = None

    points_offset = offset
    offset += n_points * 16
    path_lengths = struct.unpack_from(f"<{n_paths}I", buf, offset) if n_paths else ()

    if flags & _NATIVE_FLAG_MARK_TYPE:
        raw_mark = raw_bytes[mark_start:mark_start + mark_len]
        mark_type = _NATIVE_MARK_TYPES.get(raw_mark)
        if mark_type is None:
            mark_type = raw_mark.decode("latin-1")
    else:
        mark_type = None

    text = raw_bytes[body_offset:].decode("latin-1")
    commands = text.split("\x03")
    if text.endswith("\x03") and not text.startswith("\x03") and "\x03\x03" not in text:
        del commands[-1]  # the only empty piece: the one after the final ETX
    else:
        commands = [c for c in commands if c]

    decoded = Decoded(
        commands=commands,
        force=forces[-1] if forces else None,
        speed=speeds[-1] if speeds else None,
        forces=forces,
        speeds=speeds,
        holders=holders,
        depth=depth_val if (flags & _NATIVE_FLAG_DEPTH) else None,
        holder=holders[-1] if holders else None,
        blade_diameter_mm=diam_val if (flags & _NATIVE_FLAG_BLADE_DIAMETER) else None,
        acceleration=acceleration,
        preamble_present=bool(flags & _NATIVE_FLAG_PREAMBLE),
        mark_type=mark_type,
        scan_command=scan_command,
        scan_args_mm=scan_args_mm,
    )
    pending = (buf, points_offset, n_points, path_lengths)
    if len(buf) < points_offset + n_points * 16 or sum(path_lengths) != n_points:
        # Not what the native decoder writes; build the paths now, as they
        # always were, so a short buffer raises here.
        decoded.paths = _unpack_native_paths(*pending)
    else:
        # `paths` is built from these on first read; see Decoded.__getattr__.
        del decoded.__dict__["paths"]
        decoded._pending_paths = pending
    return decoded


def _unpack_native_paths(buf, points_offset, n_points, path_lengths):
    """The decoded paths as lists of (x, y) tuples, from the native output."""
    if n_points:
        coords = struct.unpack_from(f"<{n_points * 2}d", buf, points_offset)
        it = iter(coords)
        flat_pts = list(zip(it, it))
    else:
        flat_pts = []
    paths: list[list[tuple[float, float]]] = []
    idx = 0
    for plen in path_lengths:
        nxt = idx + plen
        paths.append(flat_pts[idx:nxt])
        idx = nxt
    return paths


def _path_lengths(d: Decoded) -> list[int]:
    """The number of points in each decoded path, without building paths that
    the native decoder has not built yet."""
    pending = d.__dict__.get("_pending_paths")
    if pending is not None:
        return list(pending[3])
    return [len(p) for p in d.paths]


def _decode_python(stream: bytes) -> Decoded:
    """Pure-Python GP-GL decoder fallback."""
    d = Decoded()
    # Strip the leading escape sequences; they carry no ETX.
    body = stream
    while body[:1] == graphtec.CMD_ESC:
        body = body[2:]

    current: list[tuple[float, float]] = []
    per_mm = graphtec.SU_PER_MM
    # Latin-1 maps each byte to one character, so splitting the decoded text
    # gives the same commands as decoding each one.
    for cmd in body.decode("latin-1").split(graphtec.CMD_ETX.decode("latin-1")):
        if not cmd:
            continue
        d.commands.append(cmd)

        # Moves are most of a stream and match none of the other prefixes.
        head = cmd[:1]
        if head == "D":
            # graphtec.su_to_mm inlined.
            y, x = cmd[1:].split(",")
            current.append((int(x) / per_mm, int(y) / per_mm))
            continue
        if head == "M":
            if len(current) > 1:
                d.paths.append(current)
            y, x = cmd[1:].split(",")
            current = [(int(x) / per_mm, int(y) / per_mm)]
            continue

        if cmd.startswith("FX"):
            parts = cmd[2:].split(",")
            d.force = int(parts[0])
            d.forces.append(d.force)
            if len(parts) > 1:
                d.holder = int(parts[1])
                d.holders.append(d.holder)
        elif cmd.startswith("!"):
            parts = cmd[1:].split(",")
            d.speed = int(parts[0])
            d.speeds.append(d.speed)
            if len(parts) > 1:
                d.holder = int(parts[1])
                d.holders.append(d.holder)
        elif cmd in ("J1", "J2"):
            d.holder = int(cmd[1:])
            d.holders.append(d.holder)
        elif cmd.startswith("TF"):
            d.depth = int(cmd[2:].split(",")[0])
        elif cmd.startswith("TJ"):
            d.acceleration.append(int(cmd[2:]))
        elif cmd.startswith("FC"):
            parts = cmd[2:].split(",")
            # FC with one argument is the blade diameter; with three it is the
            # per-holder cutter offset, tracked by _observed_motion_settings.
            if len(parts) == 1:
                d.blade_diameter_mm = graphtec.su_to_mm(int(parts[0]))
        elif cmd == "TB99":
            d.preamble_present = True
        elif cmd.startswith("TB52,"):
            d.mark_type = {"0": "original/SD",
                           "2": "Cameo/Portrait"}.get(cmd[5:], cmd[5:])
        elif cmd.startswith(("TB123,", "TB124,", "TB23,")):
            name, _, args = cmd.partition(",")
            d.scan_command = name
            d.scan_args_mm = tuple(
                graphtec.su_to_mm(int(a)) for a in args.split(","))
    if len(current) > 1:
        d.paths.append(current)
    return d


def decode(stream: bytes) -> Decoded:
    """Pull a stream apart into the settings and the geometry it carries."""
    decoded = _decode_native(stream)
    if decoded is not None:
        return decoded
    return _decode_python(stream)


# --------------------------------------------------------------------------
# Proving the verifier is alive
# --------------------------------------------------------------------------

def _head_body(stream: bytes) -> tuple[bytes, bytes]:
    """The leading escape bytes and the rest of the stream."""
    start = 0
    while stream[start:start + 1] == graphtec.CMD_ESC:
        start += 2
    return stream[:start], stream[start:]


def _canonical(body: bytes) -> bool:
    """True when `body` is its commands each followed by one ETX, so that
    `_rejoin` of its commands gives `body` back unchanged."""
    etx = graphtec.CMD_ETX
    return body.endswith(etx) and not body.startswith(etx) and etx + etx not in body


def _split(stream: bytes) -> tuple[bytes, list[bytes]]:
    """The leading escape bytes, and the ETX-terminated commands after them."""
    head, body = _head_body(stream)
    if _canonical(body):
        commands = body.split(graphtec.CMD_ETX)
        del commands[-1]  # the empty piece after the final ETX
        return head, commands
    return head, [c for c in body.split(graphtec.CMD_ETX) if c]


def _starts_from_end(body: bytes, prefix: bytes):
    """Offsets in a canonical `body` of the commands that start with `prefix`,
    last first. `prefix` holds no ETX."""
    needle = graphtec.CMD_ETX + prefix
    end = len(body)
    while True:
        at = body.rfind(needle, 0, end)
        if at < 0:
            break
        yield at + 1
        end = at
    if body.startswith(prefix):
        yield 0


def _rejoin(head: bytes, commands: list[bytes]) -> bytes:
    if not commands:
        return head
    return head + graphtec.CMD_ETX.join(commands) + graphtec.CMD_ETX


def _corrupt_force(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for i, c in enumerate(cmds):
        if c.startswith(b"FX"):
            force, separator, rest = c[2:].partition(b",")
            new = max(1, (int(force) % 33) + 1)
            cmds[i] = b"FX%d%s%s" % (new, separator, rest)
            return _rejoin(head, cmds)
    return None


def _corrupt_last_setting(stream: bytes, prefix: bytes) -> bytes | None:
    head, body = _head_body(stream)
    if prefix and graphtec.CMD_ETX not in prefix and _canonical(body):
        # The same edit as below, made in place: in a canonical body the
        # rejoined commands are the body itself.
        for start in _starts_from_end(body, prefix):
            end = body.index(graphtec.CMD_ETX, start)
            value, separator, rest = body[start + len(prefix):end].partition(b",")
            if prefix == b"FE" and rest == b"0":
                continue  # legacy holder-0 boilerplate, not Cameo 3+ head lift
            command = prefix + str(int(value) ^ 1).encode() + separator + rest
            return head + body[:start] + command + body[end:]
        return None
    head, cmds = _split(stream)
    for i in range(len(cmds) - 1, -1, -1):
        if cmds[i].startswith(prefix):
            value, separator, rest = cmds[i][len(prefix):].partition(b",")
            if prefix == b"FE" and rest == b"0":
                continue  # legacy holder-0 boilerplate, not Cameo 3+ head lift
            cmds[i] = prefix + str(int(value) ^ 1).encode() + separator + rest
            return _rejoin(head, cmds)
    return None


def _corrupt_position(stream: bytes, last: bool = False) -> bytes | None:
    """Move one whole card 1 mm, keeping its shape.

    The obvious version of this probe - shift the first `M` and nothing else
    - does not test what it claims to. Moving only the start point breaks
    the loop, so the stream is rejected by the *closed loops* check and the
    position check is never consulted. It looks caught while the check it
    was written for stays unproven: two checks reading the same decoded
    stream can hide each other.

    So this shifts every coordinate of the first path: same size, same
    closure, 1 mm from where it belongs, which is 8x the position tolerance
    and nothing else's business.
    """
    head, cmds = _split(stream)
    starts = [i for i, c in enumerate(cmds) if c.startswith(b"M")
              and i + 1 < len(cmds) and cmds[i + 1].startswith(b"D")]
    if not starts:
        return None
    start = starts[-1] if last else starts[0]
    shift = graphtec.su(1.0)
    i = start
    moved = False
    while i < len(cmds):
        c = cmds[i]
        if i > start and c.startswith(b"M"):
            break                      # the next path begins
        if c.startswith((b"M", b"D")):
            y, _, x = c[1:].partition(b",")
            cmds[i] = b"%s%d,%s" % (c[:1], int(y) + shift, x)
            moved = True
        i += 1
    return _rejoin(head, cmds) if moved else None


def _corrupt_speed(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for i, c in enumerate(cmds):
        if c.startswith(b"!"):
            speed, _, rest = c[1:].partition(b",")
            new = max(1, (int(speed) % 10) + 1)
            cmds[i] = b"!%d,%s" % (new, rest) if rest else b"!%d" % new
            return _rejoin(head, cmds)
    return None


def _path_slice(cmds: list[bytes]) -> tuple[int, int] | None:
    """The index range of the first path's M/D commands."""
    start = next((i for i, c in enumerate(cmds)
                  if c.startswith(b"M") and i + 1 < len(cmds) and cmds[i + 1].startswith(b"D")),
                 None)
    if start is None:
        return None
    end = start + 1
    while end < len(cmds) and cmds[end].startswith(b"D"):
        end += 1
    return start, end


def _corrupt_size(stream: bytes) -> bytes | None:
    """Stretch one card by 1 mm without moving its origin.

    Only the points on the far edge move, so the loop still closes and its
    top-left corner is where it belongs: the size check has to be the thing
    that notices, not the position or closure checks.
    """
    head, cmds = _split(stream)
    span = _path_slice(cmds)
    if span is None:
        return None
    start, end = span
    ys = [int(cmds[i][1:].partition(b",")[0]) for i in range(start, end)]
    if not ys:
        return None
    far = max(ys)
    shift = graphtec.su(1.0)
    for i in range(start, end):
        c = cmds[i]
        y, _, x = c[1:].partition(b",")
        if int(y) == far:
            cmds[i] = b"%s%d,%s" % (c[:1], far + shift, x)
    return _rejoin(head, cmds)


# Past the end of every sheet: longer than any cutter's longest cut. A shorter
# shift can leave the moved cut on a long page, and the check then has nothing to catch.
OUTSIDE_SHIFT_MM = 2 * max(device.length_mm for device in graphtec.DEVICES)


def _corrupt_outside(stream: bytes) -> bytes | None:
    """Push one card right off the registered area.

    This trips the position check too, which is fine and expected - the
    point is that the out-of-bounds check must be among the ones that
    object, because it is the one guarding the blade against the mat.
    """
    head, cmds = _split(stream)
    span = _path_slice(cmds)
    if span is None:
        return None
    start, end = span
    shift = graphtec.su(OUTSIDE_SHIFT_MM)
    for i in range(start, end):
        c = cmds[i]
        y, _, x = c[1:].partition(b",")
        cmds[i] = b"%s%d,%s" % (c[:1], int(y) + shift, x)
    return _rejoin(head, cmds)


def _drop_a_path(stream: bytes) -> bytes | None:
    """Delete one whole card's cut. A sheet with an uncut card in it."""
    head, cmds = _split(stream)
    span = _path_slice(cmds)
    if span is None:
        return None
    start, end = span
    del cmds[start:end]
    return _rejoin(head, cmds)


def _without(head: bytes, body: bytes, starts) -> bytes:
    """A canonical body with the commands at the given offsets removed, as
    `_rejoin` would give it. `starts` runs from last to first."""
    pieces = [head]
    position = 0
    for start in reversed(starts):
        pieces.append(body[position:start])
        position = body.index(graphtec.CMD_ETX, start) + 1
    pieces.append(body[position:])
    return b"".join(pieces)


def _drop_preamble(stream: bytes) -> bytes | None:
    head, body = _head_body(stream)
    if _canonical(body):
        starts = [start for start in _starts_from_end(body, b"TB99")
                  if body.startswith(graphtec.CMD_ETX, start + 4)]
        return _without(head, body, starts) if starts else None
    head, cmds = _split(stream)
    out = [c for c in cmds if c != b"TB99"]
    return _rejoin(head, out) if len(out) != len(cmds) else None


def _drop_mat_setup(stream: bytes) -> bytes | None:
    head, body = _head_body(stream)
    if _canonical(body):
        starts = list(_starts_from_end(body, b"TG"))
        return _without(head, body, starts) if starts else None
    head, cmds = _split(stream)
    out = [cmd for cmd in cmds if not cmd.startswith(b"TG")]
    return _rejoin(head, out) if len(out) != len(cmds) else None


def _corrupt_return_to_start(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    if not cmds or cmds[-1] not in (b"H", b"TB50,0"):
        return None
    cmds[-1] = b"SO0"
    return _rejoin(head, cmds)


def _corrupt_segment_overcut(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for index, command in enumerate(cmds):
        if command.startswith(b"FF"):
            del cmds[index]
            return _rejoin(head, cmds)
    return None


def _corrupt_track_enhancing(stream: bytes) -> bytes:
    head, cmds = _split(stream)
    if b"FY0" in cmds:
        cmds.remove(b"FY0")
    else:
        cmds.insert(0, b"FY0")
    return _rejoin(head, cmds)


def _corrupt_group_force(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for i in range(len(cmds) - 1, -1, -1):
        if cmds[i].startswith(b"FX"):
            force, comma, holder = cmds[i][2:].partition(b",")
            cmds[i] = b"FX%d%s%s" % (int(force) + 1, comma, holder)
            return _rejoin(head, cmds)
    return None


def _corrupt_feed_position(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    if len(cmds) < 2 or cmds[-1] != b"SO0" or not cmds[-2].startswith(b"M"):
        return None
    y, x = cmds[-2][1:].split(b",")
    cmds[-2] = b"M%d,%s" % (int(y) + 20, x)
    return _rejoin(head, cmds)


def _corrupt_mark_arm(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for i, cmd in enumerate(cmds):
        if cmd.startswith(b"TB51,"):
            cmds[i] = b"TB51,%d" % (int(cmd[5:]) + graphtec.su(1.0))
            return _rejoin(head, cmds)
    return None


def _corrupt_mark_line(stream: bytes) -> bytes | None:
    """Thicken the line width the cutter is told (TB53) by half a millimeter."""
    head, cmds = _split(stream)
    for i, cmd in enumerate(cmds):
        if cmd.startswith(b"TB53,"):
            cmds[i] = b"TB53,%d" % (int(cmd[5:]) + graphtec.su(0.5))
            return _rejoin(head, cmds)
    return None


def _corrupt_scan_command(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for i, command in enumerate(cmds):
        if command.startswith((b"TB123,", b"TB124,", b"TB23,")):
            name, _, args = command.partition(b",")
            swapped = b"TB123" if name == b"TB23" else b"TB23"
            cmds[i] = swapped + b"," + args
            return _rejoin(head, cmds)
    return None


def _corrupt_scan_argument(stream: bytes, index: int) -> bytes | None:
    head, cmds = _split(stream)
    for i, command in enumerate(cmds):
        if command.startswith((b"TB123,", b"TB124,", b"TB23,")):
            name, _, args = command.partition(b",")
            parts = args.split(b",")
            if index < len(parts):
                parts[index] = b"%d" % (int(parts[index]) + graphtec.su(5.0))
                cmds[i] = name + b"," + b",".join(parts)
                return _rejoin(head, cmds)
    return None


# Each probe breaks the stream in one way and names the check that must
# object, even if other checks also fail.
def _corrupt_last_position(stream: bytes) -> bytes | None:
    return _corrupt_position(stream, last=True)


def _corrupt_holder(stream: bytes) -> bytes | None:
    head, body = _head_body(stream)
    if _canonical(body):
        for start in _starts_from_end(body, b"J"):
            command = body[start:start + 3]
            if command in (b"J1\x03", b"J2\x03"):
                swapped = b"J2" if command == b"J1\x03" else b"J1"
                return head + body[:start] + swapped + body[start + 2:]
        return None
    head, cmds = _split(stream)
    for i in range(len(cmds) - 1, -1, -1):
        if cmds[i] in (b"J1", b"J2"):
            cmds[i] = b"J2" if cmds[i] == b"J1" else b"J1"
            return _rejoin(head, cmds)
    return None


def _corrupt_closed_loop(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    span = _path_slice(cmds)
    if span is None or span[1] - span[0] <= 2:
        return None
    del cmds[span[1] - 1]
    return _rejoin(head, cmds)


def _corrupt_mark_type(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    for i, cmd in enumerate(cmds):
        if cmd == b"TB52,2":
            cmds[i] = b"TB52,1"
            return _rejoin(head, cmds)
    return None


def _inject_scan_command(stream: bytes) -> bytes | None:
    head, cmds = _split(stream)
    if any(cmd.startswith((b"TB123,", b"TB124,", b"TB23,")) for cmd in cmds):
        return None
    cmds.insert(0, b"TB123,1000,1000,100,100")
    return _rejoin(head, cmds)


PROBES = (
    ("card position error", _corrupt_last_position),
    ("blade force", _corrupt_force),
    ("speed", _corrupt_speed),
    ("tool holder", _corrupt_holder),
    ("autoblade depth", lambda stream: _corrupt_last_setting(stream, b"TF")),
    ("active cutter settings", lambda stream: _corrupt_last_setting(stream, b"TJ")),
    ("active cutter settings", lambda stream: _corrupt_last_setting(stream, b"FC")),
    ("active cutter settings", lambda stream: _corrupt_last_setting(stream, b"FE")),
    ("active cutter settings", lambda stream: _corrupt_last_setting(stream, b"TF")),
    ("card position error", _corrupt_position),
    ("card size error", _corrupt_size),
    ("closed loops", _corrupt_closed_loop),
    ("cuts inside the marks", _corrupt_outside),
    ("cut paths", _drop_a_path),
    ("track enhancing", _corrupt_track_enhancing),
    ("registration preamble", _drop_preamble),
    ("mark type", _corrupt_mark_type),
    ("registration mark dimensions", _corrupt_mark_arm),
    ("registration mark dimensions", _corrupt_mark_line),
    ("registration mat setup", _drop_mat_setup),
    ("scan command", _corrupt_scan_command),
    ("scan window length", lambda stream: _corrupt_scan_argument(stream, 0)),
    ("scan window width", lambda stream: _corrupt_scan_argument(stream, 1)),
    ("scan search start", lambda stream: _corrupt_scan_argument(stream, 2)),
    ("feed position", _corrupt_feed_position),
)


def _corrupt_imported_vertex(stream: bytes) -> bytes | None:
    """Change a vertex in the final pass of an imported design."""
    head, cmds = _split(stream)
    for index in range(len(cmds) - 1, -1, -1):
        command = cmds[index]
        if command.startswith(b"D"):
            y, _, x = command[1:].partition(b",")
            cmds[index] = b"D%d,%s" % (int(y) + graphtec.su(1), x)
            return _rejoin(head, cmds)
    return None


def corrupt_legacy_cut_window(stream: bytes) -> bytes | None:
    return _corrupt_last_setting(stream, b"Z")


IMPORTED_PROBES = (
    ("imported path geometry", _corrupt_imported_vertex),
    ("group blade settings", _corrupt_group_force),
    ("scheduled path geometry", _corrupt_imported_vertex),
    ("cutting mat setup", _drop_mat_setup),
    ("legacy cut window", corrupt_legacy_cut_window),
    ("no scan commands sent", _inject_scan_command),
    ("return to start", _corrupt_return_to_start),
    ("point overcut", _corrupt_segment_overcut),
    ("cuts inside the sheet", _corrupt_outside),
)


def applicable_probes(rows):
    labels = {row.label for row in rows}
    return [(label, corrupt) for label, corrupt in PROBES + IMPORTED_PROBES
            if label in labels]


def start_guard_probes(device, mat: str):
    """Probe pre-plot limits: bytes alone cannot say why a path was moved.

    On a small test sheet each bad box violates just one limit, so another
    refusal cannot stand in for the one under test. Nothing is sent.
    """
    def shifted(offset, shift, right=10, bottom=10):
        return graphtec.start_shift_errors(device, mat, (20, 20), (1, 1, right, bottom), offset, shift)

    return (
        ("near edge", lambda: shifted((-2, 0), (-2, 0))),
        ("far edge", lambda: shifted((1, 0), (1, 0), right=device.width_mm)),
        ("sheet end", lambda: shifted((0, 0), (0, 1), bottom=20)),
        ("existing overrun", lambda: shifted((0, 0), (0, 1), bottom=21)),
        ("fixed start height", lambda: graphtec.start_height_errors(1, (0, 1), 3)),
    )


def start_guard_failures(device, mat: str) -> list[str]:
    # Leave room for the probe sheet and its 2 mm overrun even on a smaller custom device.
    device = dataclasses.replace(device, width_mm=max(22, device.width_mm), length_mm=max(22, device.length_mm))

    def control():
        return (graphtec.start_shift_errors(device, mat, (20, 20), (1, 1, 10, 10), (0, 1), (0, 1))
                or graphtec.start_height_errors(1, (0, 1), 2))

    if control():
        return ["cut start: a valid start was refused before the probes"]
    missed = [f"{label}: an unsafe cut start was accepted"
              for label, probe in start_guard_probes(device, mat) if not probe()]
    if control():
        missed.append("cut start: a valid start was refused after the probes")
    return missed


def liveness_failures(stream: bytes, *args, **kwargs) -> list[str]:
    """Break the stream on purpose and confirm the checks reject it.

    This is the difference between "the checks passed" and "the checks ran
    and passed". A verifier that always returns ok prints exactly the same
    all-clear table as a working one, and on this path that table is the
    only thing standing between a wrong stream and a blade moving across
    expensive card.

    So before a job is allowed through, the real stream is corrupted four
    ways - each one a fault a named check exists to catch - and each
    corruption is fed back through the same `expectations_met`. Anything
    that comes back clean means that check is not doing its job, and the
    caller must refuse rather than report a pass.

    It has to happen in the same run as the verification it certifies. A
    separate proving run produces output indistinguishable from a blind
    check's, so it is not evidence about this job.

    Two controls bracket the probes, a no-op before and after, because a
    probe's pass has to be attributable to the probe.

    The leading control runs the **unmodified** stream. A check that is
    already failing there gives its probe a free "hit" - the probe proves
    nothing, because the check was red before it was touched. That is the
    exact mirror of a probe satisfied by another probe's event, and it is
    not hypothetical: it was reachable here until this control existed.

    The trailing control re-runs the unmodified stream afterwards and
    requires the same answer, so no probe can have left anything behind.

    Returns the probes and controls that did NOT hold; empty means the
    checks are live and the result is attributable.
    """
    missed: list[str] = []

    # Leading control.
    try:
        base_ok, base_rows = expectations_met(stream, *args, **kwargs)
    except Exception as exc:                     # noqa: BLE001
        return [f"control: verifying the unmodified stream raised ({exc}), "
                f"so nothing in this run is attributable"]
    already_failing = {r.label for r in base_rows if not r.ok}
    # Which checks this run actually performs. An unregistered job has no
    # scan window and no in-bounds check, so a probe aimed at one of those
    # has nothing to prove and is absent rather than missed.
    for label, corrupt in applicable_probes(base_rows):
        if label in already_failing:
            missed.append(
                f"{label}: this check was already failing on the "
                f"unmodified stream, so breaking it on purpose proves "
                f"nothing about whether it works")
            continue
        broken = corrupt(stream)
        if broken is None:
            # Nothing of that kind in this stream - an unregistered job has
            # no preamble, for instance. Not a failure.
            continue
        if broken == stream:
            missed.append(f"{label}: the probe did not change the stream")
            continue
        try:
            ok, rows = expectations_met(broken, *args, **kwargs)
        except Exception as exc:          # noqa: BLE001
            missed.append(f"{label}: the check raised instead of failing "
                          f"({exc})")
            continue
        if ok:
            missed.append(f"{label}: a stream corrupted to break this check "
                          f"still passed every check")
            continue
        # Rejected - but by the right check? A probe caught by some *other*
        # check looks live while the one it was written for stays unproven.
        # Two checks reading the same decoded stream can hide each other
        # that way, so the target has to be named, not merely the verdict.
        failed = {r.label for r in rows if not r.ok}
        if label not in failed:
            missed.append(
                f"{label}: the probe was rejected, but by "
                f"{', '.join(sorted(failed)) or 'nothing'} rather than by "
                f"the check it targets, which is therefore still unproven")

    # Trailing control: the probes must not have changed the answer.
    try:
        after_ok, after_rows = expectations_met(stream, *args, **kwargs)
    except Exception as exc:                     # noqa: BLE001
        missed.append(f"control: re-verifying the unmodified stream after "
                      f"the probes raised ({exc})")
        return missed
    if after_ok != base_ok or {r.label for r in after_rows if not r.ok} \
            != already_failing:
        missed.append(
            "control: the unmodified stream verified differently before and "
            "after the probes, so a probe left state behind and no result "
            "in this run is attributable")
    return missed


@dataclasses.dataclass
class Row:
    label: str
    want: str
    got: str
    ok: bool


_MOTION_FIELDS = {"FX": "force", "!": "speed", "TF": "depth", "FC": "diameter",
                  "FE": "lift", "FF": "corners"}
_MOTION_KEYS = tuple(_MOTION_FIELDS.values())


def _first_motion(commands):
    return next((i for i, command in enumerate(commands)
                 if command.startswith(("TB123,", "TB124,", "TB23,", "M", "D"))), len(commands))


def legacy_cut_window(commands, sheet_size_mm, start_offset_mm=(0.0, 0.0)) -> Row:
    """The offset moves the whole sheet; the minimum only moves paths within it."""
    width = graphtec.su(sheet_size_mm[0] + start_offset_mm[0])
    length = graphtec.su(sheet_size_mm[1] + start_offset_mm[1])
    window = f"Z{length},{width}"
    windows = [cmd for cmd in commands if cmd.startswith("Z")]
    return Row("legacy cut window", window, " ".join(windows) or "missing",
               windows == [window] and window in commands[:_first_motion(commands)])


def _in_repeated_initial_setup(commands, index: int) -> bool:
    """Only a command inside the repeated pre-motion setup may use its first FF pair."""
    # A matrix sets up its first tool twice. On Portrait 3/4 there is no J1,
    # and without tracking or a scan there is no FY0 or TB command between
    # the blocks. Only an exact repeat may start a fresh pair of FF commands.
    end = _first_motion(commands)
    if index >= end:
        return False
    header = commands[:end]
    fields = ("FX", "TJ", "!", "FC", "FE", "FF", "FF", "FX", "TJ", "FC")
    # Skip mat initialization, but never skip an earlier blade command.
    blade_commands = fields + ("TF", "J")
    start = next((i for i, cmd in enumerate(header) if cmd.startswith(blade_commands)), len(header))
    middle = (start + len(header)) // 2
    block = header[start:middle]
    if index < middle or not block or block != header[middle:]:
        return False
    if block[-1].startswith("TF"):  # optional AutoBlade depth
        fields += ("TF",)
    return len(block) == len(fields) and all(cmd.startswith(field) for cmd, field in zip(block, fields))


def _observed_motion_settings(commands):
    """Read which holder and settings were active at each drawing move."""
    per_holder = {}
    pending_forces: dict[int, set[int]] = {}
    pending_corners: dict[int, list[tuple[int, int]]] = {}
    selected = 1
    acceleration = None
    motion = []
    path = None
    # The tuple a drawing move records. It is rebuilt only after a command
    # that can change it: a setting, J1/J2 or TJ.
    state = None

    fields = _MOTION_FIELDS
    keys = _MOTION_KEYS
    for index, command in enumerate(commands):
        head = command[:1]
        if head == "D":
            if state is None:
                tool = per_holder.get(selected, {})
                state = (selected, *(tool.get(k) for k in keys), acceleration)
            if path is None:
                path = len(motion)
                motion.append(state)
                pending_forces.clear()
                pending_corners.clear()
            elif motion[path] is not state and motion[path] != state:
                motion[path] = None
            continue
        if head == "M":
            path = None
            continue
        prefix = head if head == "!" else command[:2]
        if prefix in fields:
            state = None
            values = tuple(int(part) for part in command[len(prefix):].split(","))
            value_count = 2 if prefix in ("FC", "FF") and len(values) == 3 else 1
            holder = values[-1] if len(values) > value_count else 1
            value = values[:value_count] if prefix == "FF" else values[0]
            slot = per_holder.setdefault(holder, {})
            if prefix == "FX":
                seen = pending_forces.setdefault(holder, set())
                seen.add(value)
                slot["force"] = value if len(seen) == 1 else None
            elif prefix == "FF":
                seen_ff = pending_corners.setdefault(holder, [])
                seen_ff.append(value)
                if len(seen_ff) == 4 and not motion and _in_repeated_initial_setup(commands, index):
                    seen_ff = seen_ff[:2]  # Validate the pair itself by the usual rule below.
                if len(seen_ff) == 1:
                    slot["corners"] = value
                elif len(seen_ff) == 2 and seen_ff[0][1] == 0 and seen_ff[0][0] == seen_ff[1][0]:
                    slot["corners"] = seen_ff[1]
                else:
                    slot["corners"] = None
            else:
                slot[fields[prefix]] = value
        elif command in ("J1", "J2"):
            state = None
            selected = int(command[1:])
            pending_forces.pop(selected, None)
            pending_corners.pop(selected, None)
        elif command.startswith("TJ"):
            state = None
            acceleration = int(command[2:])
        elif command == "FY0" or command.startswith(("TB123,", "TB124,", "TB23,")):
            # Pre-scan setup or roller conditioning precedes the cut setup.
            pending_forces.clear()
            pending_corners.clear()
    return motion


@dataclasses.dataclass
class _Scan:
    """What the native scan reports about a stream's drawing moves and paths."""

    motion: list
    path_lengths: list[int]
    # (su(x), su(y)) of every decoded path point, as little-endian int64.
    su_points: bytes
    extrema: tuple[float, float, float, float] | None
    last_y: int
    # Positions in the decoded command list.
    n_commands: int
    first_motion: int
    fy0: list[int]
    scan_commands: list[tuple[int, str]]
    fe_ff: list[int]


_SCAN_HEADER = struct.Struct("<9I4dq")
_SCAN_STATE_WORDS = 17
_SCAN_STATE = struct.Struct(f"<{_SCAN_STATE_WORDS}q")
_native_scan_lib = None
_native_scan_fn = None
_native_su_points_fn = None
_native_scan_free_fn = None


def _native_scanners():
    global _native_scan_lib, _native_scan_fn, _native_su_points_fn, _native_scan_free_fn
    lib = _native.load()
    if lib is None:
        return None, None, None
    if lib is not _native_scan_lib:
        try:
            scan_fn = lib.cutline_core_verify_scan
            su_fn = lib.cutline_core_su_points
            free_fn = lib.cutline_core_free_buffer
        except AttributeError:
            return None, None, None
        scan_fn.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_size_t),
        ]
        scan_fn.restype = ctypes.c_int32
        su_fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_double,
                          ctypes.c_double, ctypes.c_void_p]
        su_fn.restype = ctypes.c_int32
        _native_scan_lib = lib
        _native_scan_fn = scan_fn
        _native_su_points_fn = su_fn
        _native_scan_free_fn = free_fn
    return _native_scan_fn, _native_su_points_fn, _native_scan_free_fn


def _optional(tag, value):
    return value if tag else None


def _scan_native(stream: bytes) -> _Scan | None:
    """Motion states, path points in Silhouette units and extrema, or None to use Python."""
    scan_fn, _, free_fn = _native_scanners()
    if scan_fn is None:
        return None
    raw_bytes = stream if isinstance(stream, bytes) else bytes(stream)
    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    rc = scan_fn(raw_bytes, len(raw_bytes), ctypes.byref(out_ptr), ctypes.byref(out_len))
    if rc != 0 or not out_ptr.value:
        return None
    try:
        # One copy of the whole output; everything below reads from it.
        buf = ctypes.string_at(out_ptr.value, out_len.value)
    finally:
        free_fn(out_ptr, out_len)
    (n_states, n_paths, n_points, flags, n_commands, first_motion, n_fy0, n_scan,
     n_fe_ff, min_x, max_x, min_y, max_y, last_y) = _SCAN_HEADER.unpack_from(buf, 0)
    offset = _SCAN_HEADER.size
    states_end = offset + n_states * _SCAN_STATE_WORDS * 8
    if len(buf) < states_end:
        raise struct.error("the native scan output is shorter than its header says")
    states = buf[offset:states_end]
    offset = states_end
    su_points = buf[offset:offset + n_points * 16]
    offset += n_points * 16
    path_lengths = list(struct.unpack_from(f"<{n_paths}I", buf, offset))
    offset += n_paths * 4
    fy0 = list(struct.unpack_from(f"<{n_fy0}I", buf, offset))
    offset += n_fy0 * 4
    scan_words = struct.unpack_from(f"<{2 * n_scan}I", buf, offset)
    offset += n_scan * 8
    fe_ff = list(struct.unpack_from(f"<{n_fe_ff}I", buf, offset))

    # Most paths share one state, so each distinct state is built once.
    built = {}
    motion = []
    for w in _SCAN_STATE.iter_unpack(states):
        state = built.get(w, built)
        if state is built:
            if not w[0]:
                state = None
            else:
                corners = (None, (w[13],), (w[13], w[14]))[w[12]]
                state = (w[1], _optional(w[2], w[3]), _optional(w[4], w[5]),
                         _optional(w[6], w[7]), _optional(w[8], w[9]),
                         _optional(w[10], w[11]), corners, _optional(w[15], w[16]))
            built[w] = state
        motion.append(state)
    return _Scan(motion=motion, path_lengths=path_lengths, su_points=su_points,
                 extrema=(min_x, max_x, min_y, max_y) if flags & 1 else None,
                 last_y=last_y, n_commands=n_commands, first_motion=first_motion, fy0=fy0,
                 scan_commands=[(scan_words[i], _NATIVE_SCAN_COMMANDS[scan_words[i + 1]])
                                for i in range(0, len(scan_words), 2)],
                 fe_ff=fe_ff)


def _immutable_schedule(scheduled) -> bool:
    """True for a list or tuple of (index, points) tuples whose points are
    (x, y) tuples of floats or ints, which nothing can change in place."""
    number = (float, int)
    return (type(scheduled) in (list, tuple)
            and all(type(entry) is tuple and len(entry) == 2 and type(entry[1]) is tuple
                    and all(type(point) is tuple and len(point) == 2
                            and type(point[0]) in number and type(point[1]) in number
                            for point in entry[1])
                    for entry in scheduled))


class _ScheduleCache:
    """The last value computed from one immutable schedule and offset.

    Building a job verifies the stream once and then once per liveness probe
    against the same schedule (toolpath.schedule returns the same object), so
    the schedule's side of the comparison is the same each time. A hit needs
    the same list, holding the same entries, at the same offset; the entries
    are checked to be immutable before anything is stored."""

    def __init__(self):
        self._entry = None

    def get(self, scheduled, ox, oy):
        entry = self._entry
        if entry is None:
            return None
        c_scheduled, c_items, c_ox, c_oy, value = entry
        if (c_scheduled is scheduled and c_ox == ox and c_oy == oy
                and len(scheduled) == len(c_items)
                and all(map(operator.is_, scheduled, c_items))):
            return value
        return None

    def put(self, scheduled, ox, oy, value):
        if _immutable_schedule(scheduled):
            self._entry = (scheduled, tuple(scheduled), ox, oy, value)


_wire_paths_native_cache = _ScheduleCache()
_wire_paths_python_cache = _ScheduleCache()


def _wire_paths_native(scheduled, ox, oy) -> tuple[list[int], bytes] | None:
    """Path lengths and (su(x - ox), su(y - oy)) of every scheduled vertex as
    little-endian int64, or None to use Python.

    Only float offsets and int or float coordinates are taken, so that
    `x - ox` is the same double subtraction in both."""
    _, su_fn, _ = _native_scanners()
    if su_fn is None or type(ox) is not float or type(oy) is not float:
        return None
    cached = _wire_paths_native_cache.get(scheduled, ox, oy)
    if cached is not None:
        return cached
    try:
        lengths = [len(points) for _, points in scheduled]
        flat = list(itertools.chain.from_iterable(
            itertools.chain.from_iterable(points for _, points in scheduled)))
    except (TypeError, ValueError):
        return None
    if len(flat) != 2 * sum(lengths) or not set(map(type, flat)) <= {float, int}:
        return None
    try:
        values = array.array("d", flat)
    except (TypeError, OverflowError):
        return None
    out = bytearray(8 * len(values))
    if values:
        address = values.buffer_info()[0]
        target = (ctypes.c_char * len(out)).from_buffer(out)
        if su_fn(address, len(values), ox, oy, ctypes.addressof(target)) != 0:
            return None
        del target
    result = (lengths, bytes(out))
    _wire_paths_native_cache.put(scheduled, ox, oy, result)
    return result


def _wire_paths_python(scheduled, ox, oy) -> list[list[tuple[int, int]]]:
    """(su(x - ox), su(y - oy)) of every scheduled vertex, path by path."""
    cached = _wire_paths_python_cache.get(scheduled, ox, oy)
    if cached is not None:
        return cached
    # graphtec.su inlined: int(round(mm * SU_PER_MM)).
    k = graphtec.SU_PER_MM
    wanted = [[(int(round((x - ox) * k)), int(round((y - oy) * k))) for x, y in points]
              for _, points in scheduled]
    _wire_paths_python_cache.put(scheduled, ox, oy, wanted)
    return wanted


def _requested_motion_settings(settings, device):
    s = settings.clamped(device)
    lift = int(s.lift_head or s.sharpen_corners) if device.cameo3_on else None
    corners = ((round(s.corner_start_mm * 10), round(s.corner_end_mm * 10))
               if s.sharpen_corners else (0, 0)) if device.cameo3_on else None
    acceleration = (3 if s.acceleration is None else s.acceleration) if device.detects_tools else None
    return (s.holder, s.force, s.speed, s.depth, graphtec.su(s.blade_diameter_mm),
            lift, corners, acceleration)


def expectations_met(stream: bytes, grid: Grid, mk, settings, device,
                     mode: str = "rounded", cards=None,
                     offset_mm: tuple[float, float] = (0.0, 0.0),
                     registration: bool = True, expected_paths=None,
                     auto_search: bool = True, source_paths=None,
                     mat: str = "auto", end_position: str = "below",
                    end_feed_mm: float = 0.0, action_groups=(),
                     scan_offset_mm: tuple[float, float] = (0.0, 0.0),
                     start_shift_mm: tuple[float, float] = (0.0, 0.0),
                     start_offset_mm: tuple[float, float] = (0.0, 0.0)
                     ) -> tuple[bool, list[Row]]:
    """Check a stream against the grid, marks and blade settings.

    Returns `(ok, rows)`; `rows` is meant to be printed as a table, pass or
    fail, so that a refused job shows *what* disagreed.
    """
    d = decode(stream)
    path_lengths = _path_lengths(d)
    n_paths = len(path_lengths)
    # The native scan reads the same stream; its paths must be the decoded ones.
    scan = _scan_native(stream)
    if scan is not None and (scan.n_commands != len(d.commands)
                             or scan.path_lengths != path_lengths):
        scan = None
    s = settings.clamped(device)
    # `cards` is the cards actually being cut, which is the grid minus any
    # skipped slots. Counting against the full grid would fail every job that
    # deliberately leaves one out.
    cards = grid.cards if cards is None else tuple(cards)
    rows: list[Row] = []

    def row(label, want, got, ok):
        rows.append(Row(label, str(want), str(got), bool(ok)))

    def observed_motion():
        return scan.motion if scan is not None else _observed_motion_settings(d.commands)

    found_extrema = []

    def extrema():
        """(min x, max x, min y, max y) over every decoded path point, or None."""
        if not found_extrema:
            if scan is not None:
                found_extrema.append(scan.extrema)
            else:
                xs = [x for p in d.paths for x, _ in p]
                ys = [y for p in d.paths for _, y in p]
                found_extrema.append((min(xs), max(xs), min(ys), max(ys)) if xs else None)
        return found_extrema[0]

    if not action_groups:
        # Check every emitted force and speed for a single-settings job.
        row("blade force", s.force, ", ".join(str(f) for f in d.forces) or "missing",
            bool(d.forces) and set(d.forces) == {s.force})
        row("speed", s.speed, ", ".join(str(v) for v in d.speeds) or "missing",
            bool(d.speeds) and set(d.speeds) == {s.speed})
        holders = set(d.holders) or ({1} if not device.cameo3_on else set())
        got_holder = ", ".join(str(h) for h in sorted(holders)) or "missing"
        row("tool holder", s.holder, got_holder, holders == {s.holder})
        if device.autoblade and s.holder == 1:
            if s.depth is not None:
                row("autoblade depth", s.depth, d.depth, d.depth == s.depth)
            else:
                row("autoblade depth", "manual", d.depth if d.depth is not None else "manual",
                    d.depth is None)

        if s.sharpen_corners:
            tool = graphtec.Tool(s.holder)
            wanted = (tool.lift(True), *tool.sharpen_corners(
                round(s.corner_start_mm * 10), round(s.corner_end_mm * 10)))
            if scan is not None:
                found = tuple(d.commands[i] for i in scan.fe_ff)
            else:
                found = tuple(command for command in d.commands
                              if command.startswith(("FE", "FF")))
            row("point overcut", " ".join(wanted), " ".join(found), found == wanted)
        if n_paths:
            expected = _requested_motion_settings(s, device)
            observed = observed_motion()
            matches = len(observed) == n_paths and all(state == expected for state in observed)
            row("active cutter settings", "requested holder and settings at each cut",
                "matches" if matches else "tool settings differ", matches)

    if scan is not None:
        track_indices = scan.fy0
        first_motion = scan.first_motion
    else:
        track_indices = [i for i, command in enumerate(d.commands) if command == "FY0"]
        first_motion = _first_motion(d.commands)
    found = len(track_indices) == 1 and track_indices[0] < first_motion
    row("track enhancing", "before scan or cut" if s.track_enhancing else "off",
        "before scan or cut" if found else "off" if not track_indices else "out of sequence",
        found if s.track_enhancing else not track_indices)

    # Registration. An unregistered job has none of this by design - it
    # cuts in sheet coordinates on a blank sheet - so asserting it anyway
    # made every `--no-registration` job unsendable.
    if not registration:
        row("registration", "not used", "not used", True)
        row("no scan commands sent", "none",
            d.scan_command or "none", d.scan_command is None)
        mat_setup = graphtec.cutting_mat_commands(
            device, mat, grid.sheet_w_mm, grid.sheet_h_mm, False)
        if mat_setup:
            found = tuple(d.commands[:len(mat_setup)])
            row("cutting mat setup", " ".join(mat_setup), " ".join(found),
                found == mat_setup)
        if not device.cameo3_on:
            rows.append(legacy_cut_window(d.commands, (grid.sheet_w_mm, grid.sheet_h_mm), start_offset_mm))
    else:
        row("registration preamble", "present",
            "present" if d.preamble_present else "missing",
            d.preamble_present)
        row("mark type", "Cameo/Portrait", d.mark_type or "missing",
            d.mark_type == "Cameo/Portrait")

    if mk is not None and registration:
        if scan is not None:
            scan_at = scan.scan_commands[0][0] if scan.scan_commands else 0
        else:
            scan_at = next((i for i, command in enumerate(d.commands)
                            if command.startswith(("TB123,", "TB124,", "TB23,"))), 0)
        before_scan = d.commands[:scan_at]
        mat_setup = graphtec.cutting_mat_commands(device, mat, mk.sheet_w_mm, mk.sheet_h_mm, True)
        mat_commands = before_scan
        captured = (auto_search
                    and mat in ("auto", "cameo-12x12") and graphtec.captured_letter_scan(
                device, mk.reg_length_mm, mk.reg_width_mm, mk.origin_mm,
                (mk.length_mm, mk.thickness_mm)))
        # Where the scan must start: Studio's captured 5.9, 5.9 or 10 mm back from the first mark, then
        # moved by the operator's (right, down) offset and stopped at the top and left edges.
        scan_right, scan_down = scan_offset_mm
        start = (5.9, 5.9) if captured else (max(mk.origin_mm[1] - 10, 0), max(mk.origin_mm[0] - 10, 0))
        want_start = (graphtec.su(max(start[0] + scan_down, 0)), graphtec.su(max(start[1] + scan_right, 0)))
        if captured:
            roller_setup = ()
            if s.track_enhancing:
                tool = graphtec.Tool(s.holder)
                roller_setup = (*mat_setup, tool.select(), tool.pressure(s.force), "FY0")
            mat_setup = (*roller_setup, "TG1", "FN0", "TB50,0", "TB99", "TB52,2",
                         f"TB51,{graphtec.su(mk.length_mm)}", "TB53,20", "TB55,1",
                         f"TB123,3918,5188,{want_start[0]},{want_start[1]}", "TB99", r"\0,0", "Z3918,5188")
            mat_commands = d.commands
        if mat_setup:
            found = tuple(mat_commands[:len(mat_setup)])
            row("registration mat setup", " ".join(mat_setup),
                " ".join(found) or "missing", found == mat_setup)
        shape = graphtec.registration_preamble(device, (mk.length_mm, mk.thickness_mm))[3:5]
        sent_shape = tuple(command for command in before_scan if command.startswith(("TB51,", "TB53,")))
        row("registration mark dimensions", " ".join(shape),
            " ".join(sent_shape) or "missing", sent_shape == shape)
        want_cmd = "TB23"
        if auto_search:
            want_cmd = "TB124" if mk.pattern == "four" and device.quad_regmarks else "TB123"
        if scan is not None:
            scan_commands = [name for _, name in scan.scan_commands]
        else:
            scan_commands = [command.partition(",")[0] for command in d.commands
                             if command.startswith(("TB123,", "TB124,", "TB23,"))]
        row("scan command", want_cmd, ", ".join(scan_commands) or "missing",
            scan_commands == [want_cmd])
        args = d.scan_args_mm or ()
        if len(args) == (4 if auto_search else 2):
            got_len, got_wid = args[:2]
            ok_len = graphtec.su(got_len) == graphtec.su(mk.reg_length_mm)
            ok_wid = graphtec.su(got_wid) == graphtec.su(mk.reg_width_mm)
            row("scan window length", f"{mk.reg_length_mm:.2f} mm",
                f"{got_len:.2f} mm", ok_len)
            row("scan window width", f"{mk.reg_width_mm:.2f} mm",
                f"{got_wid:.2f} mm", ok_wid)
        else:
            row("scan window", "length, width and search point" if auto_search
                else "length and width", args or "missing", False)
        if auto_search:
            got_start = tuple(graphtec.su(value) for value in args[2:])
            row("scan search start", want_start, got_start or "missing",
                got_start == want_start)

    # Compare the wire stream to the requested contour schedule. The card
    # checks below still measure the decoded size and location independently.
    passes = s.passes
    ox, oy = mk.origin_mm if mk is not None and registration else (0.0, 0.0)
    ox -= offset_mm[0]
    oy -= offset_mm[1]
    # A cut that scans no marks is also moved by Cut start offset and Minimum start height.
    shift_x, shift_y = (0.0, 0.0) if registration else start_shift_mm
    ox -= shift_x
    oy -= shift_y
    paths_to_schedule = expected_paths if expected_paths is not None else source_paths
    scheduled = None
    if paths_to_schedule is not None:
        if action_groups:
            scheduled = []
            states = []
            for group in action_groups:
                draws = toolpath.schedule(group.paths, group.settings, (ox, oy))
                scheduled.extend(draws)
                states.extend([_requested_motion_settings(group.settings, device)] * len(draws))
            actual_states = observed_motion()
            row("group blade settings", "requested holder and settings at each cut",
                "matches" if actual_states == states else "tool settings differ",
                actual_states == states)
        else:
            scheduled = toolpath.schedule(paths_to_schedule, s, (ox, oy))
        # Both sides in Silhouette units. Equal nested lists are equal path
        # lengths and equal flattened vertices, which is what the native form
        # compares.
        wanted = _wire_paths_native(scheduled, ox, oy) if scan is not None else None
        if wanted is not None:
            got = (scan.path_lengths, scan.su_points)
            wanted_count, got_count = len(wanted[0]), len(got[0])
        else:
            wanted = _wire_paths_python(scheduled, ox, oy)
            # graphtec.su inlined: int(round(mm * SU_PER_MM)).
            k = graphtec.SU_PER_MM
            got = [[(int(round(x * k)), int(round(y * k))) for x, y in path] for path in d.paths]
            wanted_count, got_count = len(wanted), len(got)
        row("cut paths", wanted_count, got_count, wanted_count == got_count)
        label = "imported path geometry" if expected_paths is not None else "scheduled path geometry"
        row(label, "all vertices in scheduled order",
            "matches" if wanted == got else "path coordinates differ", wanted == got)

    if not registration and n_paths:
        # Inside the sheet where Cut start offset says it lies, and never above or left of the cutter's
        # corner. What Minimum start height adds moves the job within the sheet, not the sheet.
        # Every point is inside exactly when the extremes are.
        sheet_x, sheet_y = start_offset_mm
        min_x, max_x, min_y, max_y = extrema()
        inside = (-0.05 <= min_x and -0.05 <= min_x - sheet_x and max_x - sheet_x <= grid.sheet_w_mm + 0.05
                  and -0.05 <= min_y and -0.05 <= min_y - sheet_y and max_y - sheet_y <= grid.sheet_h_mm + 0.05)
        row("cuts inside the sheet", "inside", "inside" if inside else "outside", inside)

    if expected_paths is None and mode == "cross":
        if scheduled is None:
            want_paths = (2 * grid.cols + 2 * grid.rows) * passes
            row("cut paths", want_paths, n_paths, n_paths == want_paths)
    elif expected_paths is None:
        want_cards = [cards[index] for index, _ in scheduled] if scheduled is not None else cards * passes
        if scheduled is None:
            row("cut paths", len(want_cards), n_paths, n_paths == len(want_cards))
        # Seam Overcut traces a full closed contour with a lead-in and lead-out
        # along its seam, checked by the scheduled-geometry row. Software
        # Overcut's straight 0.1 mm leads are taken off before closure and
        # size are judged, so those checks still apply.
        contours = d.trimmed() if s.software_overcut else d
        if not s.overcut_mm:
            row("closed loops", len(want_cards), len(contours.closed_paths),
                len(contours.closed_paths) == len(want_cards))

        worst_size = 0.0
        worst_pos = 0.0
        boxes = contours.path_bboxes()
        for rect, box in zip(want_cards, boxes):
            worst_size = max(worst_size,
                             abs(box.w - rect.w), abs(box.h - rect.h))
            worst_pos = max(worst_pos,
                            abs((box.x + ox) - rect.x),
                            abs((box.y + oy) - rect.y))
        row("card size error", f"<= {SIZE_TOLERANCE_MM} mm",
            f"{worst_size:.3f} mm", worst_size <= SIZE_TOLERANCE_MM)
        row("card position error", f"<= {POSITION_TOLERANCE_MM} mm",
            f"{worst_pos:.3f} mm", worst_pos <= POSITION_TOLERANCE_MM)

    # Nothing may be cut outside the registered area, or the blade leaves the
    # sheet and scores the mat.
    if mk is not None and registration and n_paths:
        min_x, max_x, min_y, max_y = extrema()
        inside = (min_x >= -0.05 and min_y >= -0.05
                  and max_x <= mk.reg_width_mm + 0.05
                  and max_y <= mk.reg_length_mm + 0.05)
        row("cuts inside the marks",
            f"0..{mk.reg_width_mm:.1f} x 0..{mk.reg_length_mm:.1f} mm",
            f"{min_x:.2f}..{max_x:.2f} x {min_y:.2f}..{max_y:.2f} mm",
            inside)

    if end_position == "start":
        trailer = graphtec.return_to_start_commands(device)
        got_trailer = tuple(d.commands[-len(trailer):])
        row("return to start", " ".join(trailer), " ".join(got_trailer),
            got_trailer == trailer)
    else:
        # su rounds monotonically, so the largest su(y) is su of the largest y.
        if scan is not None:
            last_y = scan.last_y
        else:
            bounds = extrema()
            last_y = graphtec.su(bounds[3]) if bounds is not None else 0
        trailer = (f"M{max(0, last_y) + graphtec.su(end_feed_mm)},0", "SO0")
        got_trailer = tuple(d.commands[-2:])
        row("feed position", " ".join(trailer), " ".join(got_trailer), got_trailer == trailer)

    # The sheet has to fit the machine.
    row("sheet fits the cutter", f"<= {device.width_mm:g} mm wide",
        f"{grid.sheet_w_mm:g} mm", grid.sheet_w_mm <= device.width_mm)

    return all(r.ok for r in rows), rows
