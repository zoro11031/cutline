"""Read Graphtec ROBO Master and early Silhouette `.gsd` drawings.

The format, the files it was checked against and what is left out are described in docs/file-formats.md. A file
is a 128-byte header followed by records of tag (u16), value type (u8), count (u8) and that many values, all
little-endian. Coordinates are millimeters with Y pointing up from the bottom of the page.

Files are untrusted. A shape type, field or value outside what has been checked against real files is refused, so a
drawing is never cut with a part missing or misread. Text is the one exception: it is left out and reported.
"""

from __future__ import annotations

import math
import struct
from collections import Counter, defaultdict, deque

from .importer import (CHORD_TOLERANCE_MM, ImportError_, Imported, _arc_steps, _cubic, _PointBudget, _steps_for)
from .template import CutPath

MAGIC = b"GRAPHTEC PRT&CUT"
HEADER_BYTES = 0x80
MAX_BYTES = 20 * 1024 * 1024
MAX_SHAPES = 100_000
MAX_PAGE_MM = 10_000.0
BOX_SLACK_MM = 0.5    # a shape may leave its stored box by this much; real files stay within 0.04 mm
MAX_COORDINATE = 1e6  # far past any page, and small enough that no sum or square overflows
JOIN_MM = 0.001       # grid on which two line ends count as touching

# Value type -> (struct code, bytes). Type 0 keeps its one value in the count byte.
_VALUES = {1: ("B", 1), 2: ("H", 2), 3: ("i", 4), 4: ("d", 8), 5: ("s", 1)}

_SHAPE_COUNT, _PAGE_MIN, _PAGE_MAX = 0x0301, 0x0302, 0x0303
_SHAPE, _TYPE, _COLOR = 0x0400, 0x0401, 0x0404
_POINT, _VERTEX, _CONTROL = 0x040A, 0x040C, 0x040E
_ANGLE, _RATIO, _FLAG, _DEGREE, _KNOT = 0x0414, 0x0415, 0x0416, 0x0417, 0x0412
_BOX = (0x0440, 0x0441, 0x0442, 0x0443)

LINE, POLYLINE, ARC, SPLINE, TEXT, RECTANGLE, ROUNDED = 0, 1, 4, 5, 6, 7, 9

# Fields every shape carries, then the ones each type adds.
_COMMON = {0x0400, 0x0401, 0x0402, 0x0403, 0x0404, 0x0406, 0x0407, 0x0408, *_BOX, 0x0444,
           0x0500, 0x0501, 0x0510, 0x0512, 0x0513, 0x0514, 0x0515, 0x0516, 0x0517, 0x0518, 0x0520, 0x0521}
_FIELDS = {LINE: {_POINT}, POLYLINE: {_FLAG, 0x040B, _VERTEX}, ARC: {_POINT, _RATIO, _ANGLE, _FLAG},
           SPLINE: {_FLAG, _DEGREE, 0x0418, 0x040D, _CONTROL, 0x040F, 0x0410, 0x0411, _KNOT, 0x0419},
           TEXT: {_POINT, _ANGLE, *range(0x0420, 0x0428)}, RECTANGLE: {_POINT}, ROUNDED: {_POINT, _RATIO, _FLAG}}


def _damaged(what: str) -> ImportError_:
    return ImportError_(f"The GSD file is damaged: {what}.")


def _records(data: bytes):
    at = HEADER_BYTES
    while at < len(data):
        if at + 4 > len(data):
            raise _damaged("it ends inside a record")
        tag, kind, count = struct.unpack_from("<HBB", data, at)
        at += 4
        if kind == 0:
            yield tag, (count,)
            continue
        if kind not in _VALUES:
            raise _damaged(f"unknown value type {kind} at byte {at - 2}")
        code, size = _VALUES[kind]
        if at + size * count > len(data):
            raise _damaged("it ends inside a record")
        values = struct.unpack_from(f"<{count}{code}", data, at)
        if kind == 4 and not all(map(math.isfinite, values)):
            raise _damaged("a coordinate is not a number")
        if kind == 4 and tag not in (_PAGE_MIN, _PAGE_MAX) and any(abs(value) > MAX_COORDINATE for value in values):
            raise _damaged("a coordinate is too large")
        yield tag, values
        at += size * count


class _Shape:
    """One drawing object: its type and the values of each field, in file order."""

    def __init__(self):
        self.fields = defaultdict(list)

    @property
    def type(self) -> int:
        return self.one(_TYPE)

    def _numbers(self, tag):
        rows = self.fields.get(tag, ())
        if any(isinstance(value, bytes) for row in rows for value in row):
            raise _damaged(f"a shape has text in place of a number for field {tag:#06x}")
        return rows

    def one(self, tag, size: int = 1):
        rows = self._numbers(tag)
        if len(rows) != 1 or len(rows[0]) != size:
            raise _damaged(f"a shape has no single value for field {tag:#06x}")
        return rows[0][0] if size == 1 else rows[0]

    def rows(self, tag, size: int, least: int, most: int | None = None):
        rows = self._numbers(tag)
        if len(rows) < least or (most is not None and len(rows) > most) or any(len(row) != size for row in rows):
            raise _damaged(f"a shape has the wrong number of values for field {tag:#06x}")
        return rows

    def points(self, least, most=None):
        return self.rows(_POINT, 2, least, most)

    @property
    def stroke(self) -> str:
        color = self.one(_COLOR)    # a Windows COLORREF: red is the low byte
        if not 0 <= color <= 0xFFFFFF:
            raise ImportError_("This GSD file uses a line color Cutline cannot read.")
        return f"#{color & 255:02x}{color >> 8 & 255:02x}{color >> 16 & 255:02x}"

    def check_box(self, points) -> None:
        box = [self.one(tag, 2) for tag in _BOX]
        for axis in (0, 1):
            low, high = min(corner[axis] for corner in box), max(corner[axis] for corner in box)
            if (min(point[axis] for point in points) < low - BOX_SLACK_MM
                    or max(point[axis] for point in points) > high + BOX_SLACK_MM):
                raise _damaged("a shape lies outside its stored bounds")


def _read(data: bytes):
    """The page rectangle and the shapes. Reading stops after the shapes: what follows is cutter settings,
    registration marks and grouping."""
    if not data.startswith(MAGIC) or len(data) < HEADER_BYTES:
        raise ImportError_("This is not a Graphtec GSD drawing.")
    page, declared, shapes, shape = {}, None, [], None
    for tag, values in _records(data):
        if tag >> 8 in (4, 5) and declared is not None:
            if tag == _SHAPE:
                shape = _Shape()
                shapes.append(shape)
                if len(shapes) > MAX_SHAPES:
                    raise ImportError_(f"GSD file has more than {MAX_SHAPES:,} shapes.")
            if shape is None:
                raise _damaged("a shape field comes before any shape")
            shape.fields[tag].append(values)
        elif shapes:
            break
        elif tag == _SHAPE_COUNT and len(values) == 1:
            declared = values[0]
        elif tag in (_PAGE_MIN, _PAGE_MAX) and len(values) == 2:
            page[tag] = values
        elif tag >> 8 > 5:
            break
    if declared is None or len(page) != 2:
        raise _damaged("it has no page or shape list")
    (left, bottom), (right, top) = page[_PAGE_MIN], page[_PAGE_MAX]
    if not (0 < right - left <= MAX_PAGE_MM and 0 < top - bottom <= MAX_PAGE_MM):
        raise _damaged("its page size is not usable")
    for shape in shapes:
        if shape.type not in _FIELDS:
            raise ImportError_(f"This GSD file has a kind of object Cutline cannot read (type {shape.type}). "
                               "Export it as DXF, or open it in Silhouette Studio and save it as .studio3.")
        unknown = shape.fields.keys() - _COMMON - _FIELDS[shape.type]
        if unknown:
            raise ImportError_(f"This GSD file has a shape setting Cutline cannot read ({min(unknown):#06x}). "
                               "Open it in Silhouette Studio and save it as .studio3.")
    return (left, bottom, right, top), declared, shapes


def _arc(shape: _Shape, tolerance):
    """An ellipse as DXF stores one: center, major axis, axis ratio, then start and end parameters, always
    counterclockwise. An end at or before the start runs on into the next turn."""
    (cx, cy), (mx, my) = shape.points(2, 2)
    ratio = shape.one(_RATIO)
    # The angle field repeats; an arc uses the first two.
    start, end = (row[0] for row in shape.rows(_ANGLE, 1, 2)[:2])
    radius = math.hypot(mx, my)
    if radius <= 0 or ratio <= 0 or max(abs(start), abs(end)) > 1000:
        raise _damaged("an arc has no usable radius or angle")
    sweep = math.tau if shape.one(_FLAG) == 1 else (end - start) % math.tau
    if sweep < 1e-9:
        sweep = math.tau
    count = _arc_steps(sweep, radius * max(1.0, ratio), tolerance, 8)
    points = []
    for step in range(count + 1):
        angle = start + sweep * step / count
        c, s = math.cos(angle), math.sin(angle) * ratio
        points.append((cx + mx * c - my * s, cy + my * c + mx * s))
    if sweep == math.tau:
        points[-1] = points[0]
    return points


def _spline(shape: _Shape, tolerance, budget):
    """A cubic B-spline. Real files hold Bézier curves (four control points) and a few longer splines."""
    control = shape.rows(_CONTROL, 2, 4)
    knots = [row[0] for row in shape.rows(_KNOT, 1, 8)]
    if shape.one(_DEGREE) != 3:
        raise ImportError_("This GSD file has a curve Cutline cannot read. "
                           "Open it in Silhouette Studio and save it as .studio3.")
    if len(knots) != len(control) + 4 or any(b < a for a, b in zip(knots, knots[1:])):
        raise _damaged("a curve's knots do not match its points")
    if len(control) == 4 and knots[0] == knots[3] < knots[4] == knots[7]:
        return [control[0], *_cubic(*control, tolerance)]
    points = []
    for k in range(3, len(control)):
        low, high = knots[k], knots[k + 1]
        if high <= low:
            continue
        span = control[k - 3:k + 1]
        count = _steps_for(span, tolerance)
        for step in range(1 if points else 0, count + 1):
            at, d = low + (high - low) * step / count, list(span)
            for level in range(1, 4):
                for j in range(3, level - 1, -1):
                    first = knots[j + k - 3]
                    share = (at - first) / (knots[j + 1 + k - level] - first)
                    d[j] = tuple((1 - share) * p + share * q for p, q in zip(d[j - 1], d[j]))
            points.append(d[3])
        if len(points) > budget.left:    # one curve can hold a whole file's worth of points
            budget.spend(len(points))
    if not points:
        raise _damaged("a curve has no length")
    return points


def _corner(shape: _Shape, tolerance):
    """A rounded rectangle's corner, clockwise. The file gives the center and both ends; the ends lie exactly on
    the sides, where the radius beside them is stale once the rectangle has been resized."""
    center, _axis, first, last = shape.points(4, 4)
    a = (last[0] - center[0], last[1] - center[1])
    b = (first[0] - center[0], first[1] - center[1])
    radius = max(math.hypot(*a), math.hypot(*b))
    if radius <= 0:
        return [last]
    count = _arc_steps(math.pi / 2, radius, tolerance, 4)
    return [(center[0] + a[0] * math.cos(t) + b[0] * math.sin(t), center[1] + a[1] * math.cos(t) + b[1] * math.sin(t))
            for t in (math.pi / 2 * step / count for step in range(count + 1))]


def _outline(shape: _Shape, tolerance, budget):
    """(points, closed) for every type but text and rounded rectangles."""
    if shape.type == LINE:
        return list(shape.points(2, 2)), False
    if shape.type == RECTANGLE:
        return list(shape.points(4, 4)), True
    if shape.type == POLYLINE:
        vertices = shape.rows(_VERTEX, 3, 2)
        if any(vertex[2] for vertex in vertices):
            raise ImportError_("This GSD file has a polyline Cutline cannot read. "
                               "Open it in Silhouette Studio and save it as .studio3.")
        return [vertex[:2] for vertex in vertices], bool(shape.one(_FLAG) & 1)
    points = _arc(shape, tolerance) if shape.type == ARC else _spline(shape, tolerance, budget)
    return points, False


def _join(lines):
    """Chain open lines whose ends touch. ROBO Master stores each segment of an outline as its own shape, and cut
    apart they would lift the blade at every join. Every line is used once, and only lines of one color join."""
    def cell(point, stroke):
        return round(point[0] / JOIN_MM), round(point[1] / JOIN_MM), stroke

    ends = defaultdict(deque)
    for index, (points, stroke) in enumerate(lines):
        ends[cell(points[0], stroke)].append((index, False))
        ends[cell(points[-1], stroke)].append((index, True))
    used = [False] * len(lines)

    def take(point, stroke):
        x, y, _ = cell(point, stroke)
        for key in [(x, y, stroke)] + [(x + i, y + j, stroke) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]:
            waiting = ends.get(key)
            while waiting:
                index, backward = waiting.popleft()
                if not used[index]:
                    used[index] = True
                    return lines[index][0][::-1] if backward else lines[index][0]
        return None

    for index, (points, stroke) in enumerate(lines):
        if used[index]:
            continue
        used[index] = True
        chain, closed = list(points), False
        for _ in range(2):     # onward from the end, then from the start
            while not closed:
                closed = len(chain) > 2 and math.dist(chain[0], chain[-1]) <= 2 * JOIN_MM
                more = None if closed else take(chain[-1], stroke)
                if more is None:
                    break
                chain.extend(more[1:])
            if closed:
                break
            chain.reverse()
        if closed:
            chain.pop()
        elif all(math.dist(chain[0], point) <= 2 * JOIN_MM for point in chain):
            continue    # a sliver left over from an outline, which would only prick the material
        yield index, chain, closed, stroke


def load(path, tolerance: float = CHORD_TOLERANCE_MM) -> Imported:
    with open(path, "rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ImportError_(f"GSD file exceeds the {MAX_BYTES // (1024 * 1024)} MiB size limit.")
    (left, bottom, right, top), declared, shapes = _read(data)
    budget = _PointBudget("GSD file")
    outlines, lines = [], []      # (position in the file, points, closed, stroke), and open lines still to join
    line_positions = []
    counts = Counter()
    pending = iter(enumerate(shapes))
    found = 0
    for position, shape in pending:
        found += 1
        counts[shape.type] += 1
        if shape.type == TEXT:
            continue
        if shape.type == ROUNDED:
            # Its four corners follow as arcs that the file's own shape count leaves out.
            corners = [corner for _, corner in (next(pending, (0, None)) for _ in range(4))]
            if any(corner is None or corner.type != ARC for corner in corners):
                raise _damaged("a rounded rectangle has no corners")
            points, closed = [point for corner in corners for point in _corner(corner, tolerance)], True
        else:
            points, closed = _outline(shape, tolerance, budget)
        shape.check_box(points)
        budget.spend(len(points))
        points = [(x - left, top - y) for x, y in points]
        if len(set(points)) < 2:
            continue
        if closed:
            outlines.append((position, points, True, shape.stroke))
        else:
            lines.append((points, shape.stroke))
            line_positions.append(position)
    if found != declared:
        raise _damaged(f"it lists {declared} shapes but holds {found}")
    outlines.extend((line_positions[index], *rest) for index, *rest in _join(lines))
    outlines.sort(key=lambda outline: outline[0])
    paths = tuple(CutPath(tuple(points), closed, f"Path {number}|{stroke}")
                  for number, (_, points, closed, stroke) in enumerate(outlines, 1))
    text = counts[TEXT]
    if not paths:
        raise ImportError_("This GSD file has only text, which Cutline cannot read. Convert the text to outlines first."
                           if text else "This GSD file has no lines to cut.")
    warnings = ["GSD imports line shapes and colors. Verify which lines should cut. Registration marks, dash "
                "patterns, fills and cutter settings are not imported."]
    if text:
        warnings.append(f"{text} text object{'s were' if text > 1 else ' was'} left out. "
                        "Convert text to outlines to import it.")
    if counts[ROUNDED]:
        warnings.append("Check the corners of rounded rectangles. Their radius was not checked against the "
                        "original program.")
    size = (right - left, top - bottom)
    return Imported(paths, *size, str(path), "GSD page coordinates in mm", warnings,
                    page_size_mm=size, use_document_page=True)
