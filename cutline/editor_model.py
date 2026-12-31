"""Editable cutter shapes and versioned template projects in millimeters."""

import array
import ctypes
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
import itertools
import json
import math
import re
import struct
import zlib

from . import _native, actions, files, geometry, graphtec, importer, perforation, regmarks, template, toolpath, vector_regions
from .sticker_assets import Sticker
from . import sketch, sketch_edge, stipple, text_runs


KINDS = ("Rectangle", "Rounded rectangle", "Ellipse", "Line")


def shape_to_add(tool):
    """What Add Shape places: the chosen shape tool's shape, or a rectangle
    when the tool is not a shape tool, so the button always does something."""
    return tool if tool in KINDS else "Rectangle"


ADD_SHAPE_TIP = "Add the shape tool's shape, or a rectangle, at the center of the page."
ACTIONS = ("Cut", "Score", "None")
# Every style but Solid cuts as a perforation (perforation.PATTERNS), as in Studio.
LINE_STYLES = {"solid": "Solid", "dotted": "Dashed 1 mm", "dashed": "Dashed 2.5 mm", "dashed-5": "Dashed 5 mm",
               "dashed-3-1": "Dashed 3 mm, 1 mm gap", "dash-dot": "Dash Dot"}
# Studio's Corner Style and End Cap Style. They change how a line looks and prints, never how it cuts.
LINE_CORNERS = {"corner": "Corner", "round": "Rounded"}
LINE_CAPS = {"flat": "Flat", "square": "Square", "round": "Rounded"}
PRINTED_LINE_MM = 0.35   # the width a hairline takes when its line is set to print: 1 point
ALL_ACTIONS = "All actions"
ALIGNMENTS = ("Align Left", "Center Horizontally", "Align Right",
              "Align Top", "Center Vertically", "Align Bottom",
              "Space Horizontally", "Space Vertically")
CENTER_ON_PAGE = "Center on Page"
ALIGN_TO = ("Selection", "Page")
"""What Align and Space measure against, as VectorCraft's Align To: the box round the selection, or the
page (its artboard)."""
REFERENCE_POINTS = ("Top left", "Top", "Top right", "Left", "Center", "Right",
                    "Bottom left", "Bottom", "Bottom right")
"""The nine points of a selection's box, row by row from the top left, as VectorCraft's reference point
locator numbers them. X and Y are where the chosen one is; a typed size keeps it where it is."""
CENTER_REFERENCE = REFERENCE_POINTS.index("Center")
SHAPE_LIMIT = 1000
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
MULTI_CONTOUR_KINDS = ("Compound", "Text", "Sticker")
# Studio's Modify family; the compound-path pair sits in the Object menu itself.
MODIFY_OPERATIONS = ("Weld", "Subtract", "Subtract All", "Intersect", "Divide", "Crop")
PATH_OPERATIONS = (*MODIFY_OPERATIONS, "Make Compound Path", "Release Compound Path")


@dataclass(frozen=True)
class TextSpec:
    """Text as Silhouette Studio's Text Style panel describes it (manual chapter 05)."""

    value: str
    family: str
    size_mm: float
    bold: bool = False
    italic: bool = False
    align: str = "left"             # left, center or right, for wrapped or multi-line text
    char_spacing: float = 100.0     # percent; 100 is the font's own spacing
    line_spacing: float = 100.0     # percent
    wrap_mm: float = 0.0            # text box width; 0 keeps each line on one line
    path: tuple = ()                # Text to Path: the guide line's points on the page
    path_offset: float = 0.0        # mm above (+) or below (-) the guide line
    path_start: float = 0.0         # mm along the guide line where the text begins
    underline: bool = False
    runs: tuple = ()                # letters in another style (text_runs)

    @property
    def styled(self):
        """Whether anything beyond the original font, size and text is used."""
        return self != TextSpec(self.value, self.family, self.size_mm)


TEXT_ALIGNMENTS = ("left", "center", "right")


def _valid_runs(spec):
    end = 0
    for run in spec.runs:
        if not (isinstance(run, tuple) and len(run) == 7 and type(run[0]) is int and type(run[1]) is int
                and end <= run[0] < run[1] <= len(spec.value) and _valid_style(*run[2:])):
            return False
        end = run[1]
    return True


def _valid_style(family, size_mm, bold, italic, underline):
    return (isinstance(family, str) and 1 <= len(family) <= 200 and "\0" not in family and _number(size_mm, 1, 100)
            and all(type(value) is bool for value in (bold, italic, underline)))


def valid_text(spec):
    return (isinstance(spec.value, str) and 1 <= len(spec.value) <= 2048 and bool(spec.value.strip())
            and "\0" not in spec.value and _valid_style(*text_runs.style(spec))
            and isinstance(spec.runs, tuple) and _valid_runs(spec) and spec.align in TEXT_ALIGNMENTS
            and _number(spec.char_spacing, 10, 500) and _number(spec.line_spacing, 10, 500)
            and _number(spec.wrap_mm, 0, SHAPE_LIMIT) and _number(spec.path_offset, -100, 100)
            and _number(spec.path_start, 0, 10 * SHAPE_LIMIT) and isinstance(spec.path, tuple)
            and (not spec.path or (2 <= len(spec.path) <= 4096 and all(
                isinstance(p, tuple) and len(p) == 2 and all(_number(v) for v in p) for p in spec.path))))


# The modes of cutline_editor_outline: page points, points in the shape's 0..1 frame, and an ellipse.
_PAGE, _FRAME, _ELLIPSE = 0, 1, 2
_NATIVE_STATUS = {
    1: "a required pointer was null",
    2: "the geometry is invalid or not finite",
    3: "the geometry is too large",
    4: "the native library hit an internal error",
}
_UINT_PTR = "Q" if array.array("Q").itemsize == ctypes.sizeof(ctypes.c_size_t) else "L"
_FRAME_PARAMS = struct.Struct("10d")  # x, y, width, height, then the turn (see Shape._params)
# Turning or measuring this few points is quicker here than through the library.
_FEW_TURNED, _FEW_STRAIGHT = 12, 24
_bound_lib = None


def _native_editor():
    global _bound_lib
    lib = _native.require()
    if lib is _bound_lib:
        return lib
    try:
        pointer, size, real, flag = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_double, ctypes.c_int32
        lib.cutline_editor_outline.argtypes = [flag, pointer, size, pointer, size, pointer, flag,
                                               pointer, flag, pointer, size, pointer, pointer]
        lib.cutline_editor_outline.restype = ctypes.c_int64
        lib.cutline_editor_hit.argtypes = [pointer, pointer, size, size, flag, real, real, real]
        lib.cutline_editor_hit.restype = ctypes.c_int64
        lib.cutline_editor_touched.argtypes = [pointer, pointer, size, size, flag, real, real, real, real]
        lib.cutline_editor_touched.restype = ctypes.c_int64
    except AttributeError:
        raise _native.NativeMissing(_native.MISSING_MESSAGE) from None
    _bound_lib = lib
    return lib


def _checked(result):
    if result < 0:
        _native.raise_status("The shape geometry", -result, _NATIVE_STATUS)
    return result


def _address(buffer):
    return None if buffer is None else buffer.buffer_info()[0]


def _pack(points):
    values = tuple(itertools.chain.from_iterable(points))
    if len(values) != 2 * len(points):
        raise ValueError("Each point must be a 2D (x, y) pair.")
    # Much quicker than array.array("d", values).
    return array.array("d", struct.pack(f"{len(values)}d", *values))


def _offsets(rings):
    return array.array(_UINT_PTR, itertools.accumulate(map(len, rings), initial=0))


def _pairs(flat):
    values = iter(flat.tolist())
    return tuple(zip(values, values))


@dataclass(frozen=True)
class Shape:
    kind: str
    x: float = 45
    y: float = 45
    width: float = 40
    height: float = 30
    radius: float = 3
    rotation: float = 0
    flip_x: bool = False
    flip_y: bool = False
    visible: bool = True
    action: str = "Cut"
    points: tuple[tuple[float, float], ...] = ()
    closed: bool = True
    stroke: str = ""
    fill: str = ""
    group: int | None = None
    holder: int | None = None
    line_style: str = "solid"
    line_width_mm: float = 0.0
    line_corner: str = "corner"
    line_cap: str = "flat"
    print_line: bool = False   # Studio's Print Lines: the line prints on the Print & Cut sheet
    contours: tuple[tuple[tuple[float, float], ...], ...] = ()
    text: TextSpec | None = None
    sticker: Sticker | None = None
    layer: str = ""
    # Bezier handles for a Path or Compound, one entry per point (a Compound's
    # contours one after another): () for a plain corner, or (in handle, out
    # handle, smooth) in the same 0..1 frame as the points (handles may lie
    # outside it). Empty for every other kind.
    handles: tuple = ()
    name: str = ""
    locked: bool = False
    # Studio's Shadow: (x offset mm, y offset mm, "#rrggbb", opacity percent),
    # or () for none. Printed and shown under the object; never cut.
    shadow: tuple = ()
    # Studio's gradient fill: ("#rrggbb" end color, angle in degrees),
    # blending from `fill`; or () for a plain fill.
    gradient: tuple = ()
    # Studio's pattern fill: (PNG as base64, tile width in mm), or ().
    pattern: tuple = ()
    # A sketch fill, as cutline/sketch.py describes it, or (). Its lines or dots
    # are cut or drawn as the object is.
    sketch: tuple = ()
    # What a foreign document said about this object that Cutline has no field
    # for, kept as JSON text so saving back to that format loses nothing (see
    # cutline/stencilcraft.py). Opaque here; "" for none.
    extra: str = ""
    # A sketch edge in place of the outline, as cutline/sketch_edge.py describes it, or ().
    edge: tuple = ()

    def paths(self):
        """The cut paths on the page. A shape never changes, so they are
        worked out once per shape and kept."""
        cached = self.__dict__.get("_paths")
        if cached is None:
            if self.kind not in MULTI_CONTOUR_KINDS:
                cached = (self.path(),)
            elif self.handles or ((self.rotation or self.flip_x or self.flip_y)
                                  and sum(map(len, self.contours)) > _FEW_TURNED):
                flat, offsets = self._outline()
                points = _pairs(flat)
                cached = tuple(self._labeled(points[a:b], True) for a, b in zip(offsets, offsets[1:]))
            else:
                cached = tuple(self._cut_path(tuple((self.x + x * self.width, self.y + y * self.height)
                                                    for x, y in ring), True) for ring in self.contours)
            object.__setattr__(self, "_paths", cached)
        return cached

    def rings(self):
        """(points, handles) of each contour of a Path or Compound, in the shape's 0..1 frame."""
        contours = self.contours if self.kind in MULTI_CONTOUR_KINDS else (self.points,)
        handles = self.handles or ((),) * sum(map(len, contours))
        starts = itertools.accumulate(map(len, contours), initial=0)
        return tuple((ring, handles[start:start + len(ring)]) for ring, start in zip(contours, starts))

    def path(self):
        if self.kind in MULTI_CONTOUR_KINDS:
            raise ValueError("Use paths() to retrieve every contour of a compound object.")
        closed = self.closed if self.kind == "Path" else self.kind != "Line"
        turned = self.rotation or self.flip_x or self.flip_y
        if self.kind == "Ellipse" or (self.kind == "Path" and (
                self.handles or (turned and len(self.points) > _FEW_TURNED))):
            return self._labeled(_pairs(self._outline()[0]), closed)
        if self.kind == "Path":  # straight, and unturned or short
            return self._cut_path(tuple((self.x + p[0] * self.width, self.y + p[1] * self.height)
                                        for p in self.points), closed)
        rect = geometry.Rect(self.x, self.y, self.width, self.height)
        if self.kind == "Line":
            points = ((rect.x, rect.y), (rect.x2, rect.y2))
        else:
            radius = self.radius if self.kind == "Rounded rectangle" else 0
            points = template.rounded_rect_points(rect, radius)
        return self._cut_path(points, closed)

    def _floats(self):
        """Whether every coordinate of the outline is a float, as the library returns them."""
        return bool(self.kind == "Ellipse" or self.rotation or self.flip_x or self.flip_y
                    or (float in (type(self.x), type(self.width)) and float in (type(self.y), type(self.height))))

    def _local(self):
        """The library's input: (mode, points, offsets, handles, point count, ring count). None of it
        depends on the shape's position, so move() hands it to the shape it makes."""
        cached = self.__dict__.get("_input")
        if cached is None:
            flat = offsets = handles = None
            rings = 0
            if self.kind == "Ellipse":
                count = 4 * template._arc_segments(max(self.width / 2, self.height / 2))
                return _ELLIPSE, None, None, None, count, 0  # depends on the size only, and is cheap
            if self.kind == "Path":
                count = len(self.points)
                flat = _pack(self.points)
            else:
                flat = _pack(tuple(itertools.chain.from_iterable(self.contours)))
                offsets = _offsets(self.contours)
                count, rings = len(flat) // 2, len(self.contours)
            if self.handles:
                # A point without a handle stands for its own handles.
                ends = []
                for points, entries in self.rings():
                    for p, entry in zip(points, entries):
                        ends += (entry[0], entry[1]) if entry else (p, p)
                handles = _pack(ends)
            cached = _FRAME, flat, offsets, handles, count, rings
            object.__setattr__(self, "_input", cached)
        return cached

    def _params(self):
        """The frame, and the turn and flip as (center x, center y, cos * flip x, sin * flip y,
        sin * flip x, cos * flip y); and whether there is a turn or flip."""
        if not (self.rotation or self.flip_x or self.flip_y):
            return _FRAME_PARAMS.pack(self.x, self.y, self.width, self.height, 0, 0, 0, 0, 0, 0), False
        r = math.radians(self.rotation)
        c, s = math.cos(r), math.sin(r)
        fx, fy = (-1 if self.flip_x else 1), (-1 if self.flip_y else 1)
        return _FRAME_PARAMS.pack(self.x, self.y, self.width, self.height, self.x + self.width / 2,
                                  self.y + self.height / 2, c * fx, s * fy, s * fx, c * fy), True

    def _call(self, source, out, cap, extent, starts=None):
        mode, flat, offsets, handles, count, rings = source
        params, turned = self._params()
        return _checked(_native_editor().cutline_editor_outline(
            mode, _address(flat), count, _address(offsets), rings, _address(handles), self.closed,
            params, turned, _address(out), cap, extent, _address(starts)))

    def _outline(self):
        """The outline from the library, flat: (x, y, x, y, ...) and each ring's first point."""
        source = self._local()
        _, _, offsets, handles, count, rings = source
        starts = None
        extent = (ctypes.c_double * 4)()
        if handles is not None:
            # A segment gives at most 64 points. Long paths are counted first.
            count = max(rings, 1) + 64 * count if count <= 16 else self._call(source, None, 0, extent)
            if offsets is not None:
                offsets = starts = array.array(_UINT_PTR, offsets)
        out = array.array("d", bytes(16 * count))
        written = self._call(source, out, count, extent, starts)
        del out[2 * written:]
        return out, offsets if offsets is not None else array.array(_UINT_PTR, (0, written))

    def local_point(self, point):
        """A page point in the shape's own unrotated, unflipped frame."""
        if not (self.rotation or self.flip_x or self.flip_y):
            return point
        cx, cy = self.x + self.width / 2, self.y + self.height / 2
        r = math.radians(-self.rotation)
        c, s = math.cos(r), math.sin(r)
        dx, dy = point[0] - cx, point[1] - cy
        lx, ly = c * dx - s * dy, s * dx + c * dy
        fx, fy = (-1 if self.flip_x else 1), (-1 if self.flip_y else 1)
        return cx + fx * lx, cy + fy * ly

    def frame(self):
        """Transformed image frame in top-left, top-right, bottom-right, bottom-left order."""
        x, y, w, h = self.x, self.y, self.width, self.height
        return self._cut_path(((x, y), (x + w, y), (x + w, y + h), (x, y + h)), True)

    def orienter(self):
        """A function that turns and flips a page point about the shape's
        center, the inverse of local_point."""
        cx, cy = self.x + self.width / 2, self.y + self.height / 2
        r = math.radians(self.rotation)
        c, s = math.cos(r), math.sin(r)
        fx, fy = (-1 if self.flip_x else 1), (-1 if self.flip_y else 1)
        return lambda x, y: (cx + c * fx * (x - cx) - s * fy * (y - cy), cy + s * fx * (x - cx) + c * fy * (y - cy))

    def _cut_path(self, points, closed):
        """The path of unturned page points, turned and flipped with the shape."""
        if self.rotation or self.flip_x or self.flip_y:
            if len(points) <= _FEW_TURNED:
                orient = self.orienter()
                points = tuple(orient(x, y) for x, y in points)
            else:
                out = array.array("d", bytes(16 * len(points)))
                self._call((_PAGE, _pack(points), None, None, len(points), 0), out, len(points),
                           (ctypes.c_double * 4)())
                points = _pairs(out)
        return self._labeled(points, closed)

    def _labeled(self, points, closed):
        return template.CutPath(points, closed=closed,
                                label=f"{self.kind}|{self.stroke}" if self.stroke else self.kind,
                                fill=self.fill)


def _extent(shape):
    """(x0, y0, x1, y1) of the shape's selection paths, or None when it has no
    points. A shape never changes, so this is worked out once and kept."""
    cached = shape.__dict__.get("_extent", False)
    if cached is False:
        if _measured_natively(shape):
            # Measured by the library without building the paths.
            out = (ctypes.c_double * 4)()
            cached = tuple(out) if shape._call(shape._local(), None, 0, out) else None
        else:
            xs, ys = [], []
            for path in _selection_paths(shape):
                for x, y in path.points:
                    xs.append(x)
                    ys.append(y)
            cached = (min(xs), min(ys), max(xs), max(ys)) if xs else None
        object.__setattr__(shape, "_extent", cached)
    return cached


def _measured_natively(shape):
    """Whether the library measures the shape sooner than its paths can be built and read."""
    kind = shape.kind
    if kind == "Ellipse":
        return True
    if shape.sticker or not (kind == "Path" or kind in MULTI_CONTOUR_KINDS) or not shape._floats():
        return False
    if shape.handles:
        return True
    count = len(shape.points) if kind == "Path" else sum(map(len, shape.contours))
    return count > (_FEW_TURNED if shape.rotation or shape.flip_x or shape.flip_y else _FEW_STRAIGHT)


def _packed(shape):
    """The selection paths as the library reads them for hit() and touched():
    (points, offsets, ring count, point count, closed). Kept, as the paths are."""
    cached = shape.__dict__.get("_packed")
    if cached is None:
        if "_paths" not in shape.__dict__ and _measured_natively(shape):
            flat, offsets = shape._outline()
            closed = shape.closed if shape.kind == "Path" else True
        else:
            paths = _selection_paths(shape)
            if len(paths) == 1:
                flat, offsets = _pack(paths[0].points), array.array(_UINT_PTR, (0, len(paths[0].points)))
            else:
                flat = _pack(tuple(itertools.chain.from_iterable(path.points for path in paths)))
                offsets = _offsets([path.points for path in paths])
            closed = bool(paths) and paths[0].closed  # one shape's paths are all open or all closed
        cached = flat, offsets, len(offsets) - 1, offsets[-1], closed
        object.__setattr__(shape, "_packed", cached)
    return cached


def bounds(shapes):
    """Bounds of the actual transformed paths."""
    boxes = [box for box in map(_extent, shapes) if box is not None]
    if not boxes:
        raise ValueError("not enough values to unpack (expected 2, got 0)")
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    return geometry.Rect(x0, y0, x1 - x0, y1 - y0)


def hit(shape, point, tolerance):
    box = _extent(shape)
    if box is None:
        return False
    margin = tolerance + 1e-9
    if point[0] < box[0] - margin or point[0] > box[2] + margin \
            or point[1] < box[1] - margin or point[1] > box[3] + margin:
        return False
    flat, offsets, rings, count, closed = _packed(shape)
    return bool(_checked(_native_editor().cutline_editor_hit(
        _address(flat), _address(offsets), rings, count, closed, point[0], point[1], tolerance)))


def touched(shape, left, top, right, bottom):
    """Whether a selection box touches the object: a point of its outline is inside the box, or a
    segment of it crosses the box. VectorCraft's rule, and its default. A box that holds the object
    whole touches it; a box drawn wholly inside a shape, reaching none of its outline, does not, and
    neither does one that only overlaps the empty corner of its bounds."""
    flat, offsets, rings, count, closed = _packed(shape)
    return bool(_checked(_native_editor().cutline_editor_touched(
        _address(flat), _address(offsets), rings, count, closed, left, top, right, bottom)))


def _selection_paths(shape):
    return (shape.frame(),) if shape.sticker else shape.paths()


def move(shapes, indices, dx, dy):
    selected = [shapes[i] for i in indices]
    if not selected:
        return shapes
    dx = max(-SHAPE_LIMIT - min(s.x for s in selected), min(dx, SHAPE_LIMIT - max(s.x for s in selected)))
    dy = max(-SHAPE_LIMIT - min(s.y for s in selected), min(dy, SHAPE_LIMIT - max(s.y for s in selected)))
    # Clamped again: x + (limit - x) can round to just past the limit, which a saved project may not hold.
    clamp = lambda value: max(-SHAPE_LIMIT, min(SHAPE_LIMIT, value))  # noqa: E731
    return tuple(_at(shape, clamp(shape.x + dx), clamp(shape.y + dy)) if i in indices else shape
                 for i, shape in enumerate(shapes))


def _at(shape, x, y):
    """replace(shape, x=x, y=y), which is slow for thousands of shapes. The library's input does
    not depend on position and is kept; everything worked out on the page is dropped."""
    moved = object.__new__(type(shape))
    state = moved.__dict__
    state.update(shape.__dict__)
    for name in ("_paths", "_extent", "_packed"):
        state.pop(name, None)
    state["x"], state["y"] = x, y
    return moved


def snap_move(shapes, indices, dx, dy, width, height, tolerance, guides=(), hidden=frozenset()):
    selection = bounds(shapes[i] for i in indices)
    others = [_extent(shape) for i, shape in enumerate(shapes)  # per-shape extents are cached
              if shape.visible and shape.layer.strip() not in hidden and i not in indices]
    if None in others:
        raise ValueError("not enough values to unpack (expected 2, got 0)")
    targets = ([0, width / 2, width], [0, height / 2, height])
    for orient, pos in guides:
        if orient == "v":
            targets[0].append(pos)
        elif orient == "h":
            targets[1].append(pos)
    for x0, y0, x1, y1 in others:
        w, h = x1 - x0, y1 - y0
        targets[0].extend((x0, x0 + w / 2, x0 + w))
        targets[1].extend((y0, y0 + h / 2, y0 + h))
    moves = []
    for axis, size, delta, candidates in zip(("x", "y"), ("w", "h"), (dx, dy), targets):
        start, length = getattr(selection, axis) + delta, getattr(selection, size)
        anchors = tuple(start + length * anchor for anchor in (0, 0.5, 1))
        shift = min([guide - anchor for guide in candidates for anchor in anchors], key=abs)
        moves.append(delta + shift if abs(shift) <= tolerance else delta)
    return tuple(moves)


def _place_center(shape, x, y, **changes):
    x, y = x - shape.width / 2, y - shape.height / 2
    if not _number(x) or not _number(y):
        raise ValueError("This move would place a shape too far from the page.")
    return replace(shape, x=x, y=y, **changes)


def rotate_page(project, clockwise):
    shapes = []
    for shape in project.shapes:
        x, y = shape.x + shape.width / 2, shape.y + shape.height / 2
        center = (project.height - y, x) if clockwise else (y, project.width - x)
        rotation = (shape.rotation + (90 if clockwise else -90)) % 360
        shapes.append(_place_center(shape, *center, rotation=rotation))
    # Guides and separate mark insets turn with the page: a point (x, y) goes to (H - y, x) clockwise and to
    # (y, W - x) counter-clockwise, so a vertical guide becomes horizontal and the inset sides rotate one place.
    w, h = project.width, project.height
    guides = tuple(("h", pos) if orient == "v" else ("v", h - pos) for orient, pos in project.guides) if clockwise \
        else tuple(("h", w - pos) if orient == "v" else ("v", pos) for orient, pos in project.guides)
    registration = project.registration
    if registration is not None and registration.insets_mm:
        left, top, right, bottom = registration.insets_mm
        sides = (bottom, left, top, right) if clockwise else (top, right, bottom, left)
        registration = replace(registration, insets_mm=sides)
    return replace(project, width=h, height=w, shapes=tuple(shapes), guides=guides, registration=registration)


def page_orientation(project, portrait, rotate, origin_portrait, turned):
    """Page Setup's Orientation and its 'Rotate objects with page' box, in either order. The page takes `portrait`'s
    orientation, and its objects are turned a quarter turn from how they lay on the page Page Setup opened with
    (`origin_portrait`) exactly when the box is ticked and the orientation differs from that one: ticking after
    the change turns them, unticking turns them back. `turned` is whether they are turned now; returns the project
    and that flag after. A square page has no orientation. Raises rotate_page's ValueError for a refused turn."""
    short, long = sorted((project.width, project.height))
    if short == long:
        return project, turned
    size = lambda p: {"width": short, "height": long} if p else {"width": long, "height": short}
    want = rotate and portrait != origin_portrait
    if want != turned:
        laid = origin_portrait != turned   # the orientation the objects are laid out for now
        project = rotate_page(replace(project, **size(laid)), clockwise=laid)   # into landscape is clockwise
    return replace(project, **size(portrait)), want


class PageTurn:
    """What Page Setup remembers while it is open: the orientation it opened with, and whether the objects of each
    project it has produced are turned. Undo and redo bring back a project it has seen, so the turn comes back with
    it; an edit keeps the turn of the project it was made on, since only an orientation change turns objects.
    `history` is the document's: another document (a new History) starts a new PageTurn."""

    def __init__(self, project, history=None):
        self.origin, self.turned, self.history = project.width <= project.height, False, history
        self._seen = [(project, False)]   # the projects themselves, so `is` never matches a recycled id

    def turn_of(self, project):
        """Whether `project`'s objects are turned: its own record, else that of the newest project it was edited from
        (the History's past, undone steps already off it), else not turned."""
        chain = (project, *reversed(self.history.past)) if self.history and project is self.history.current else (project,)
        return next((turned for p in chain for seen, turned in reversed(self._seen) if seen is p), False)

    def apply(self, project, portrait, rotate):
        """The project for this orientation and box; page_orientation's ValueError on a refused turn."""
        self.turned = self.turn_of(project)
        result, turned = page_orientation(project, portrait, rotate, self.origin, self.turned)
        self.turned = turned
        return result

    def record(self, project):
        """The project the editor holds after applying, under the turn it has."""
        self._seen.append((project, self.turned))


def transform_selection(shapes, indices, operation):
    if operation in ("left", "right"):
        return rotate_selection(shapes, indices, -90 if operation == "left" else 90)
    if not indices:
        return shapes
    area = bounds(shapes[i] for i in indices)
    cx, cy = area.x + area.w / 2, area.y + area.h / 2
    result = list(shapes)
    for index in indices:
        shape = shapes[index]
        x, y = shape.x + shape.width / 2, shape.y + shape.height / 2
        if operation == "horizontal":
            result[index] = _place_center(shape, 2 * cx - x, y,
                                          rotation=-shape.rotation, flip_x=not shape.flip_x)
        elif operation == "vertical":
            result[index] = _place_center(shape, x, 2 * cy - y,
                                          rotation=-shape.rotation, flip_y=not shape.flip_y)
    return tuple(result)


def rotate_point(point, center, angle):
    """Rotate paper coordinates clockwise around a fixed center."""
    radians = math.radians(angle)
    c, s = round(math.cos(radians), 15), round(math.sin(radians), 15)
    cx, cy = center
    dx, dy = point[0] - cx, point[1] - cy
    return cx + c * dx - s * dy, cy + s * dx + c * dy


def rotate_selection(shapes, indices, angle, *, center=None):
    if not indices or not angle % 360:
        return shapes
    if center is None:
        area = bounds(shapes[i] for i in indices)
        center = (area.x + area.w / 2, area.y + area.h / 2)
    result = list(shapes)
    for index in indices:
        shape = shapes[index]
        point = (shape.x + shape.width / 2, shape.y + shape.height / 2)
        result[index] = _place_center(shape, *rotate_point(point, center, angle),
                                      rotation=(shape.rotation + angle) % 360)
    return tuple(result)


def _valid_scale_factor(factor):
    return math.isfinite(factor) and factor > 0


def _valid_scaled_size(kind, width, height):
    return max(abs(width), abs(height)) >= 0.1 and (
        kind in ("Line", "Path") or min(width, height) >= 0.1
    )


def scale_selection(shapes, indices, anchor, factor):
    """Scale selected objects proportionally about a fixed paper coordinate."""
    if not indices or factor == 1:
        return shapes
    if not _valid_scale_factor(factor):
        raise ValueError("Drag away from the opposite corner to scale.")
    cx, cy = anchor
    result = list(shapes)
    for index in indices:
        shape = shapes[index]
        x, y = cx + (shape.x - cx) * factor, cy + (shape.y - cy) * factor
        width, height = shape.width * factor, shape.height * factor
        radius = shape.radius * factor if shape.kind == "Rounded rectangle" else shape.radius
        if not all(_number(v) for v in (x, y, width, height, radius)):
            raise ValueError("This scale would place a shape outside the editable size or coordinate range.")
        if not _valid_scaled_size(shape.kind, width, height):
            raise ValueError("The shape is too small to scale further.")
        result[index] = replace(shape, x=x, y=y, width=width, height=height, radius=radius)
    return tuple(result)


def reference_point(shapes, indices, reference=0):
    """Where the chosen one of the nine REFERENCE_POINTS of the selection's box is on the page. One
    object's box is its own, turned with it, so the point stays on the object as it rotates; several
    objects share the upright box round them all."""
    fx, fy = (reference % 3) / 2, (reference // 3) / 2
    if len(indices) == 1:
        shape = shapes[indices[0]]
        left, top = min(shape.x, shape.x + shape.width), min(shape.y, shape.y + shape.height)
        point = (left + abs(shape.width) * fx, top + abs(shape.height) * fy)
        center = (shape.x + shape.width / 2, shape.y + shape.height / 2)
        return rotate_point(point, center, shape.rotation) if shape.rotation else point
    area = bounds(shapes[i] for i in indices)
    return area.x + area.w * fx, area.y + area.h * fy


def place_reference(shapes, indices, reference, x=None, y=None):
    """Move the selection so its reference point is at x, at y, or both."""
    if not indices:
        return shapes
    px, py = reference_point(shapes, indices, reference)
    return move(shapes, indices, 0 if x is None else x - px, 0 if y is None else y - py)


def keep_reference(before, after, indices, reference):
    """`after`, moved so the selection's reference point is where it was in `before`: a size or an
    angle typed for an object changes it about the chosen point, not about its top left."""
    if not indices:
        return after
    (bx, by), (ax, ay) = reference_point(before, indices, reference), reference_point(after, indices, reference)
    return move(after, indices, bx - ax, by - ay)


def edit_selection_bounds(shapes, selection, field, value, reference=0):
    """Several objects as one box: X and Y put its reference point there, a size scales it
    proportionally with that point staying where it is."""
    if field == "x":
        return place_reference(shapes, selection, reference, x=value)
    if field == "y":
        return place_reference(shapes, selection, reference, y=value)
    area = bounds(shapes[i] for i in selection)
    current = area.w if field == "width" else area.h
    if current <= 0:
        raise ValueError("The selection has no size in that direction to scale.")
    return scale_selection(shapes, selection, reference_point(shapes, selection, reference), value / current)


def matching_color(shapes, indices, field, hidden=frozenset()):
    colors = {getattr(shapes[index], field) for index in indices}
    return tuple(i for i, shape in enumerate(shapes)
                 if shape.visible and shape.layer.strip() not in hidden and getattr(shape, field) in colors)


def convert_path(shape, simplify=False):
    if shape.sticker:
        if not shape.contours:
            raise ValueError("Trace the sticker before converting its outlines to paths.")
        if simplify:
            raise ValueError("Convert the sticker’s outlines to paths before simplifying them.")
    paths = tuple(_simplify_path(path) if simplify else path for path in shape.paths())
    return styled_contours(paths, shape)


def _simplify_path(path):
    points = path.points
    if len(points) > (3 if path.closed else 2):
        reduced = simplified_points(points, 0.1, closed=path.closed)
        if len(reduced) >= (3 if path.closed else 2):
            points = reduced
    return replace(path, points=points)


def offset_shape(shape, distance, join="corner"):
    if not math.isfinite(distance) or not distance:
        raise ValueError("Enter a nonzero offset distance.")
    result = vector_regions.modify("Offset", (_closed_contours(shape),), distance=distance, join=join)
    if not result:
        raise ValueError("This inset is too large and leaves no cut area.")
    return replace(styled_contours(tuple(template.CutPath(ring, True) for ring in result), shape), group=None)


def offset_copies(shapes, selection, distance, join="corner", *, internal=False):
    """Studio's Offset and Internal Offset: one new copy per selected closed
    shape, added above the originals. Internal Offset always insets."""
    def closed(shape):
        paths = shape.paths()
        return bool(paths) and all(path.closed for path in paths)

    sources = [index for index in selection if closed(shapes[index])]
    if not sources:
        raise ValueError("Select a closed shape to offset.")
    if internal:
        distance = -abs(distance)
    copies = tuple(offset_shape(shapes[index], distance, join) for index in sources)
    return shapes + copies, range(len(shapes), len(shapes) + len(copies))


def slice_shape(shape, p1, p2):
    """Slice a closed shape with a line from p1 to p2 into multiple shapes."""
    contours = _closed_contours(shape)
    pieces = vector_regions.slice_contours(contours, p1, p2)
    if not pieces:
        return (shape,)
    result = []
    for piece in pieces:
        paths = tuple(template.CutPath(ring, True) for ring in piece)
        result.append(replace(styled_contours(paths, shape, compound=len(piece) > 1), group=None))
    return tuple(result)


def _closed_contours(shape):
    paths = shape.paths()
    if not paths:
        raise ValueError("Trace the sticker before working with its cut outline.")
    if any(not path.closed for path in paths):
        raise ValueError("Choose a closed shape. Open lines have no filled area.")
    return tuple(path.points for path in paths)


def modify_selection(shapes, indices, operation):
    indices = tuple(sorted(indices))
    if operation == "Release Compound Path":
        if len(indices) != 1 or shapes[indices[0]].kind != "Compound":
            raise ValueError("Select one compound path to release its contours.")
        start = indices[0]
        shape = shapes[start]
        replacement = tuple(styled_contours((path,), shape) for path in shape.paths())
        if shape.handles:
            from . import path_edit
            replacement = tuple(path_edit.to_shape(ring, path)
                                for ring, path in zip(path_edit.nodes(replace(shape, visible=True)).split(), replacement))
    else:
        if len(indices) < 2:
            raise ValueError(f"Select at least two closed objects for {operation.lower()}.")
        start = indices[0]
        if any(shapes[i].sticker for i in indices):
            raise ValueError("Convert sticker outlines to paths before combining them with other objects.")
        selected = tuple(_closed_contours(shapes[i]) for i in indices)
        if operation in ("Divide", "Subtract All", "Crop"):
            return _split_operation(shapes, indices, operation, selected)
        if operation == "Make Compound Path":
            rings = vector_regions.outlines(tuple(ring for contours in selected for ring in contours), nonzero=False)
        else:
            rings = vector_regions.modify(operation, selected)
        if not rings:
            raise ValueError("This operation leaves no cut area. Adjust the selected objects.")
        result = styled_contours(tuple(template.CutPath(ring, True) for ring in rings), shapes[start],
                                 compound=operation == "Make Compound Path")
        replacement = (replace(result, group=None),)
    remaining = tuple(shape for i, shape in enumerate(shapes) if i not in indices)
    return remaining[:start] + replacement + remaining[start:], range(start, start + len(replacement))


def _pieces(polygons, style):
    """Polygons as shapes in a source shape's style: one ring a path, more a compound."""
    out = []
    for rings in polygons:
        rings = tuple(ring for ring in rings if len(set(ring)) >= 3)
        if rings:
            paths = tuple(template.CutPath(ring, True) for ring in rings)
            out.append(replace(styled_contours(paths, style, compound=len(rings) > 1), group=None))
    return out


def _split_operation(shapes, indices, operation, selected):
    if operation == "Divide":
        if len(indices) > 8:
            raise ValueError("Divide works on up to eight objects at once.")
        replacement = []
        for owner, polygons in vector_regions.divide(selected):
            replacement.extend(_pieces(polygons, shapes[indices[owner]]))
    elif operation == "Crop":
        replacement = _pieces(vector_regions.crop(selected), shapes[indices[0]])
    else:
        results = vector_regions.subtract_all(selected)
        replacement = [piece for index, polygons in zip(indices, results) for piece in _pieces(polygons, shapes[index])]
    if not replacement:
        raise ValueError("This operation leaves no cut area. Adjust the selected objects.")
    start = indices[0]
    remaining = tuple(shape for i, shape in enumerate(shapes) if i not in indices)
    return remaining[:start] + tuple(replacement) + remaining[start:], range(start, start + len(replacement))


def set_print_line(shapes, indices, value):
    """The shapes with Print line on or off. A hairline has no width to print, so it gets one."""
    return tuple(shape if i not in indices else replace(
        shape, print_line=value, line_width_mm=(shape.line_width_mm or PRINTED_LINE_MM) if value else shape.line_width_mm)
        for i, shape in enumerate(shapes))


def line_look(shape):
    """Everything about how a shape's line looks, for replace() on another shape."""
    return {name: getattr(shape, name) for name in
            ("line_style", "line_width_mm", "line_corner", "line_cap", "print_line")}


def detach_lines(shapes, indices):
    """Studio's Detach Lines: a filled shape becomes its fill (printed, not cut)
    and its outline (cut), as two objects. A sketch fill becomes an object of its
    own too, so its lines and the outline, or the sketch edge that replaces it, can
    use different tools."""
    filled = [i for i in indices if shapes[i].closed
              and (shapes[i].fill or (sketchable(shapes[i]) and shapes[i].sketch and
                                      (shapes[i].sketch[3] or shapes[i].edge)))]
    if not filled:
        raise ValueError("Detach Lines needs a selected shape with a fill or sketch fill.")
    out, made = [], []
    for index, shape in enumerate(shapes):
        if index in filled:
            if shape.fill:
                out.append(replace(shape, stroke="", line_width_mm=0.0, print_line=False, action="None",
                                   group=None, sketch=(), edge=()))
            if shape.sketch:
                made.append(len(out))
                out.append(replace(shape, fill="", gradient=(), pattern=(), shadow=(), group=None,
                                   sketch=(*shape.sketch[:3], False), edge=()))
            if not shape.sketch or shape.sketch[3] or shape.edge:
                made.append(len(out))
                out.append(replace(shape, fill="", group=None, sketch=()))
        else:
            out.append(shape)
    return tuple(out), tuple(made)


def simplified_points(points, tolerance, *, closed=False):
    """Douglas-Peucker on a drawn line; a closed one keeps at least three points."""
    points = tuple(points)
    if len(points) < 3:
        return points
    if closed:
        split = max(range(1, len(points)), key=lambda i: math.dist(points[0], points[i]))
        first = _simplify_line(points[:split + 1], tolerance)
        second = _simplify_line(points[split:] + points[:1], tolerance)
        return tuple(first[:-1] + second[:-1])
    return tuple(_simplify_line(points, tolerance))


def _simplify_line(points, tolerance):
    keep = {0, len(points) - 1}
    work = [(0, len(points) - 1)]
    while work:
        start, end = work.pop()
        if end <= start + 1:
            continue
        a, b = points[start], points[end]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length_sq = dx * dx + dy * dy
        split, distance = start, tolerance
        for index in range(start + 1, end):
            x, y = points[index]
            along = ((x - a[0]) * dx + (y - a[1]) * dy) / length_sq if length_sq else 0
            along = min(1, max(0, along))
            error = math.hypot(x - a[0] - along * dx, y - a[1] - along * dy)
            if error > distance:
                split, distance = index, error
        if split != start:
            keep.add(split)
            work.extend(((start, split), (split, end)))
    return tuple(points[index] for index in sorted(keep))


def reorder_objects(shapes, indices, destination):
    """Insert selected objects at a boundary in the original list."""
    selected = tuple(sorted(set(indices)))
    moving = set(selected)
    start = destination - sum(index < destination for index in selected)
    rest = tuple(shape for i, shape in enumerate(shapes) if i not in moving)
    start = min(len(rest), max(0, start))
    ordered = rest[:start] + tuple(shapes[i] for i in selected) + rest[start:]
    return ordered, tuple(range(start, start + len(selected)))


def selected_units(shapes, indices):
    units = {}
    for index in indices:
        group = shapes[index].group
        key = ("shape", index) if group is None else ("group", group)
        units.setdefault(key, []).append(index)
    return {unit[0]: unit for unit in units.values()}


def align_target(shapes, indices, align_to):
    """What an alignment measures against: one object alone can only align to the page, so it does,
    whatever is chosen (VectorCraft and Illustrator do the same)."""
    return "Page" if len(selected_units(shapes, indices)) == 1 else align_to


def alignment_needs(operation, target):
    """How many objects (a group is one) the operation needs before it can move anything."""
    if target == "Page":
        return 2 if operation.startswith("Space ") else 1
    return 3 if operation.startswith("Space ") else 2


def align(shapes, indices, operation, page=None):
    """Align or space the selection's objects, a group moving as one. They meet the edges and middle of
    the box round them all, or of the page when `page` is its (width, height). Spacing leaves equal
    gaps between the outer two where they are, or with `page` between the page's own edges."""
    units = selected_units(shapes, indices)
    if len(units) < alignment_needs(operation, "Page" if page else "Selection"):
        return shapes
    boxes = {i: bounds(shapes[index] for index in unit) for i, unit in units.items()}
    selection = geometry.Rect(0, 0, *page) if page else bounds(shapes[i] for i in indices)
    option = ALIGNMENTS.index(operation)
    horizontal = option < 3 or option == 6
    axis = "x" if horizontal else "y"
    size = "w" if horizontal else "h"
    starts = {i: getattr(box, axis) for i, box in boxes.items()}
    lengths = {i: getattr(box, size) for i, box in boxes.items()}
    origin, extent = getattr(selection, axis), getattr(selection, size)
    if option < 6:
        anchor = (option % 3) / 2
        targets = {i: origin + (extent - lengths[i]) * anchor for i in units}
    else:
        ordered = sorted(units, key=lambda i: (starts[i], i))
        if page:
            position = origin
        else:
            extent = starts[ordered[-1]] + lengths[ordered[-1]] - starts[ordered[0]]
            position = starts[ordered[0]]
        gap = (extent - sum(lengths.values())) / (len(ordered) - 1)
        targets = {}
        for i in ordered:
            targets[i] = position
            position += lengths[i] + gap
    result = list(shapes)
    for unit, target in targets.items():
        for i in units[unit]:
            value = getattr(shapes[i], axis) + target - starts[unit]
            if not _number(value):
                raise ValueError("Alignment exceeds the editable coordinate range.")
            result[i] = replace(shapes[i], **{axis: value})
    return tuple(result)


def center_on_page(shapes, indices, width, height):
    """The selection, moved as one block so the middle of its bounds is the middle of the page."""
    if not indices:
        return shapes
    box = bounds(shapes[i] for i in indices)
    return move(shapes, indices, width / 2 - (box.x + box.w / 2), height / 2 - (box.y + box.h / 2))


def group_members(shapes, index):
    group = shapes[index].group
    return tuple(i for i, shape in enumerate(shapes) if shape.group == group) if group else (index,)


def group_selection(shapes, indices, *, release=False):
    if not indices or (len(indices) < 2 and not release):
        return shapes
    if not release and shapes[indices[0]].group is not None and len(selected_units(shapes, indices)) == 1:
        return shapes
    group = None if release else _next_group(shapes)
    selected = set(indices)
    existing = {shapes[i].group for i in indices if shapes[i].group is not None}
    return tuple(replace(shape, group=group) if i in selected or shape.group in existing else shape
                 for i, shape in enumerate(shapes))


def _next_group(shapes):
    return max((shape.group or 0 for shape in shapes), default=0) + 1


def import_as_group(shapes, imported):
    """A drawing that brings several objects into a design arrives as one group, so it moves and scales as it
    was drawn; Ungroup releases it. `shapes` is the design it joins."""
    if len(imported) < 2:
        return imported
    group = _next_group(shapes)
    return tuple(replace(shape, group=group) for shape in imported)


def _copy_selection(shapes, indices, offsets):
    base = tuple(shapes[i] for i in sorted(indices))
    copies = []
    next_group = _next_group(shapes)
    for dx, dy in offsets:
        groups = {}
        for shape in base:
            group = shape.group
            if group is not None:
                if group not in groups:
                    groups[group] = next_group
                    next_group += 1
                group = groups[group]
            copy = replace(shape, x=shape.x + dx, y=shape.y + dy, group=group)
            if not (_number(copy.x) and _number(copy.y)):
                raise ValueError("The copy exceeds the editable coordinate range.")
            copies.append(copy)
    return shapes + tuple(copies)


def duplicate(shapes, indices):
    return _copy_selection(shapes, indices, [(5, 5)])


def replicate(shapes, indices, columns, rows, gap_x, gap_y):
    if not indices or columns == rows == 1:
        return shapes
    box = bounds(shapes[i] for i in indices)
    offsets = ((col * (box.w + gap_x), row * (box.h + gap_y))
               for row in range(rows) for col in range(columns) if row or col)
    return _copy_selection(shapes, indices, offsets)


def operation_shapes(result):
    """The shapes an operation returns, whether alone or as (shapes, made) or
    (shapes, placed, left over)."""
    if isinstance(result, tuple) and result and isinstance(result[0], (tuple, list)):
        return tuple(result[0])
    return tuple(result)


def preview_shapes(before, after):
    """The shapes an operation adds or moves: what the canvas draws as a
    preview before the operation is applied."""
    return tuple(shape for index, shape in enumerate(after)
                 if index >= len(before) or (shape is not before[index] and shape != before[index]))


def preview_paths(shape):
    """What the canvas draws for a previewed shape: its outline and the lines of its sketch fill."""
    try:
        return *shape.paths(), *sketch_lines(shape)
    except ValueError:      # a fill too dense to draw, which is refused when it is applied
        return shape.paths()


SHADOW_DEFAULT = (1.5, 1.5, "#000000", 50)


def valid_shadow(shadow):
    """A shadow as Studio's Shadow panel sets one: offsets within 50 mm, a
    color, and an opacity from 1 to 100 percent."""
    return (isinstance(shadow, (tuple, list)) and len(shadow) == 4
            and _number(shadow[0], -50, 50) and _number(shadow[1], -50, 50)
            and isinstance(shadow[2], str) and bool(_COLOR.fullmatch(shadow[2]))
            and type(shadow[3]) is int and 1 <= shadow[3] <= 100)


def valid_gradient(gradient):
    """A linear gradient: an end color and an angle from -360° to 360°."""
    return (isinstance(gradient, (tuple, list)) and len(gradient) == 2 and isinstance(gradient[0], str)
            and bool(_COLOR.fullmatch(gradient[0])) and _number(gradient[1], -360, 360))


def valid_pattern(pattern):
    """A pattern: a PNG image and a tile width from 1 to 500 mm."""
    if not (isinstance(pattern, (tuple, list)) and len(pattern) == 2 and isinstance(pattern[0], str)
            and _number(pattern[1], 1, 500)):
        return False
    try:
        pattern_image(pattern[0])
    except ValueError:
        return False
    return True


def valid_sketch(value):
    """A sketch fill as cutline/sketch.py describes it: lines, a named line pattern, or dots."""
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return False
    if isinstance(value[0], str):
        if value[0] in stipple.KINDS:
            return (type(value[1]) is int and _number(value[1], *stipple.DENSITY) and
                    _number(value[2], *stipple.SIZE_MM) and not stipple.problem(value[1], value[2], value[0]) and
                    type(value[3]) is bool)
        return (value[0] in sketch.NAMED and _number(value[1], *sketch.SPACING_MM) and
                _number(value[2], -360, 360) and type(value[3]) is bool)
    return (_number(value[0], *sketch.SPACING_MM)
            and _number(value[1], -360, 360) and type(value[2]) is bool and type(value[3]) is bool)


def valid_edge(value):
    """A sketch edge as cutline/sketch_edge.py describes it: strokes, or dots."""
    if not isinstance(value, (tuple, list)) or len(value) != 3 or value[0] not in list(sketch_edge.PATTERNS):
        return False
    if value[0] in sketch_edge.DOTTED:
        return (_number(value[1], *sketch_edge.SPACING_MM) and _number(value[2], *stipple.SIZE_MM) and
                not sketch_edge.problem(value[1], value[2]))
    return (type(value[1]) is int and _number(value[1], *sketch_edge.STROKES) and
            _number(value[2], *sketch_edge.WANDER_MM))


def sketchable(shape):
    """Whether a sketch fill has an inside to fill: a closed outline, not a placed image."""
    return shape.sticker is None and shape.kind != "Line" and shape.closed


def edgeable(shape):
    """Whether an object has an outline of its own for a sketch edge: not a placed image."""
    return shape.sticker is None


def sketch_lines(shape, *, wait=True):
    """The lines of a shape's sketch fill and edge on the page, with its dots and rings as closed
    paths. See sketch.marks for `wait` and the ValueError for a fill that is too dense."""
    fills = shape.sketch and sketchable(shape)
    edged = shape.edge and edgeable(shape)
    if not fills and not edged:
        return ()
    # Kept with the place it was worked out for, so a copy of the shape elsewhere does not reuse it.
    place, cached = shape.__dict__.get("_sketch_lines", (None, None))
    if place != (shape.x, shape.y):
        # The same outline anywhere on the page has the same lines, so a move does not hatch again.
        outline = Shape(shape.kind, 0, 0, shape.width, shape.height, shape.radius, shape.rotation,
                        shape.flip_x, shape.flip_y, points=shape.points, contours=shape.contours,
                        handles=shape.handles, closed=shape.closed)
        found = []
        if fills:
            lines = sketch.marks(outline, lambda: (path.points for path in outline.paths()), shape.sketch, wait=wait)
            if lines is None:
                return None
            closed = sketch.closed(shape.sketch)
            found.extend((line, closed) for line in lines)
        if edged:
            found.extend(_edge_marks(outline, shape.edge))
        label = f"Sketch|{shape.stroke}" if shape.stroke else "Sketch"
        cached = tuple(template.CutPath(tuple((shape.x + x, shape.y + y) for x, y in line), closed=closed,
                                        label=label, fill=shape.fill, kerf=False) for line, closed in found)
        object.__setattr__(shape, "_sketch_lines", ((shape.x, shape.y), cached))
    return cached


@lru_cache(maxsize=256)
def _edge_marks(outline, edge):
    return sketch_edge.marks([(path.points, path.closed) for path in outline.paths()], edge)


def outline_cut(shape):
    """Whether the shape's outline is part of the job, not only the lines of its sketch fill or edge."""
    if shape.edge and edgeable(shape):
        return False
    return not (shape.sketch and sketchable(shape)) or shape.sketch[3]


def set_sketch(shapes, indices, value):
    """The shapes with a sketch fill, or none for (), on every selected object that can hold one.
    Raises ValueError when the lines would be too many for one of them."""
    out = list(shapes)
    for i in indices:
        if not value or sketchable(out[i]):
            out[i] = replace(out[i], sketch=value)
            sketch_lines(out[i])
    return tuple(out)


def selected_sketch(shapes, indices):
    """The sketch fill the selected objects share, or ()."""
    found = {shapes[i].sketch for i in indices if sketchable(shapes[i])}
    return found.pop() if len(found) == 1 else ()


def set_edge(shapes, indices, value):
    """The shapes with a sketch edge, or none for (), on every selected object that can have one.
    Raises ValueError when it would be too much for one of them."""
    out = list(shapes)
    for i in indices:
        if not value or edgeable(out[i]):
            out[i] = replace(out[i], edge=value)
            if value:
                sketch_lines(out[i])
    return tuple(out)


def selected_edge(shapes, indices):
    """The sketch edge the selected objects share, or ()."""
    found = {shapes[i].edge for i in indices if edgeable(shapes[i])}
    return found.pop() if len(found) == 1 else ()


def pattern_image(encoded):
    """A pattern's tile image, checked as a placed image is."""
    from . import sticker_assets
    return sticker_assets._image(encoded)


# What a layer may change over its material, with the range each accepts. Force
# and speed go up to the highest any cutter takes, as Send's panel does for the
# chosen model; Send then warns and clamps a value above the cutter in use.
# Unknown fields are refused on load.
LAYER_OVERRIDES = {"force": (1, max(device.max_pressure for device in graphtec.DEVICES)),
                   "speed": (1, max(device.max_speed for device in graphtec.DEVICES)),
                   "depth": (0, 10), "passes": (1, graphtec.MAX_PASSES)}


@dataclass(frozen=True)
class Layer:
    """A layer of objects with what it cuts with, as Studio's Send by Layer.

    Objects name their layer in `Shape.layer`. `material` is a saved
    material preset ("" for Send's current blade settings), `overrides` are
    (field, value) pairs from LAYER_OVERRIDES applied over it, and the
    layer's place in `Project.layers` is its cut order. A hidden layer or one
    whose `cut` is off sends nothing."""
    name: str
    visible: bool = True
    locked: bool = False
    cut: bool = True
    material: str = ""
    holder: int | None = None
    overrides: tuple[tuple[str, int], ...] = ()
    color: str = ""   # "#rrggbb", or "" for the one layer_color gives it
    # Studio's Cut Edge: the layer's solid Cut objects of one line color send as the outline of their union,
    # holes kept (Studio 5.0.556.1 USB capture, 2026-12-10).
    cut_edge: bool = False
    # Studio's Pause: the job stops after this layer until the operator resumes it.
    pause_after: bool = False


# Illustrator's layer colors, in the order it gives them to new layers.
LAYER_COLORS = (("Light Blue", "#4f80ff"), ("Red", "#ff4f4f"), ("Green", "#4fff4f"), ("Blue", "#4f4fff"),
                ("Yellow", "#ffff4f"), ("Magenta", "#ff4fff"), ("Cyan", "#4fffff"), ("Gray", "#808080"),
                ("Black", "#000000"), ("Orange", "#ff6600"))


def layer_color(layer) -> str:
    """The color a layer marks its rows and selected objects with: its own, else,
    as in Illustrator, Layer 1 light blue, Layer 2 red and so on. A layer with
    another name gets one by its name, so moving it never changes its color."""
    if layer.color:
        return layer.color
    numbered = re.fullmatch(r"Layer (\d{1,6})", layer.name)
    slot = int(numbered[1]) - 1 if numbered else zlib.crc32(layer.name.encode())
    return LAYER_COLORS[slot % len(LAYER_COLORS)][1]


def object_colors(project):
    """Each object's layer color, in object order: one pass for a whole redraw."""
    layers = layer_list(project)
    colors = {layer.name: layer_color(layer) for layer in layers}
    return tuple(colors[layer_of(project, shape, layers)] for shape in project.shapes)


def selection_color(project, indices, colors=None):
    """The color that marks selected objects, as in Illustrator: their layer's,
    or None when they are on layers of different colors. `colors` is
    object_colors(project), for a caller that already has it."""
    colors = colors or object_colors(project)
    found = {colors[i] for i in indices}
    return found.pop() if len(found) == 1 else None


def layer_problem(layer) -> str | None:
    """Why a layer is not one a project can hold, or None."""
    if not (isinstance(layer.name, str) and layer.name == layer.name.strip() and
            0 < len(layer.name) <= 100 and "\0" not in layer.name):
        return "A layer needs a name of 1 to 100 characters."
    if not all(type(value) is bool for value in (layer.visible, layer.locked, layer.cut, layer.cut_edge,
                                                  layer.pause_after)):
        return f"Layer {layer.name!r} has an invalid setting."
    if not (isinstance(layer.material, str) and len(layer.material) <= 100 and "\0" not in layer.material):
        return f"Layer {layer.name!r} has an invalid material name."
    if not (layer.holder is None or (type(layer.holder) is int and layer.holder in (1, 2))):
        return f"Layer {layer.name!r} can use tool holder 1 or 2."
    if not (isinstance(layer.color, str) and (layer.color == "" or re.fullmatch(r"#[0-9a-f]{6}", layer.color))):
        return f"Layer {layer.name!r} has an invalid color."
    fields = [field for field, _ in layer.overrides]
    if not all(isinstance(field, str) for field in fields):
        return f"Layer {layer.name!r} has an invalid override name."
    if len(set(fields)) != len(fields):
        return f"Layer {layer.name!r} overrides a setting twice."
    for field, value in layer.overrides:
        low, high = LAYER_OVERRIDES.get(field, (None, None))
        if low is None:
            return f"Layer {layer.name!r} cannot override {field!r}."
        if type(value) is not int or not low <= value <= high:
            return f"Layer {layer.name!r}: {field} must be a whole number from {low} to {high}."
    return None


def stroke_color(value):
    if value == "":
        return value
    canonical = importer.normalize_color(value)
    if not isinstance(canonical, str) or not _COLOR.fullmatch(canonical):
        raise ValueError("Enter a color such as #336699 or leave it blank.")
    return canonical.lower()


def artwork(shapes, width, height, action="Cut", layers=(), *, kerf=None):
    """What Send cuts from a design, as drawn. Each path says which object it belongs
    to and whether a kerf may move it, and a design kerf that applies to output rides
    along as the result's `kerf`: the job is compensated when it is built (job.build),
    with the kerf of the tool holder that cuts each object."""
    paths = []
    # With layers listed, an object naming none is on the first (layer_of), so it sends with that layer, as the
    # Layers panel shows it. Without, objects naming no layer are grouped by their action ("Cut", "Score"); when
    # an object's layer has that name too, they are keyed apart so they never take that layer's place.
    first = layers[0].name if layers else ""
    named = {shape.layer.strip() for shape in shapes if shape.layer.strip()} | {layer.name for layer in layers}
    unlayered = {}
    for action_name in ACTIONS:
        key = action_name
        suffix = 1
        while key in named:
            key = f"{action_name} (no layer)" if suffix == 1 else f"{action_name} (no layer {suffix})"
            suffix += 1
        unlayered[action_name] = key
    cutting = {shape.layer.strip() or first for shape in shapes if shape.visible and shape.action == "Cut"}
    edged = {layer.name for layer in layers if layer.cut_edge}
    edges = {}   # (layer tuple, stroke): the contours of each object to weld, in first-seen order
    for number, shape in enumerate(live_shapes(shapes, layers)):
        if not shape.visible or shape.action == "None":
            continue
        if action not in (shape.action, ALL_ACTIONS):
            continue
        home = shape.layer.strip() or first
        base_layer = home or unlayered[shape.action]
        # A layer's Score lines send as their own group, never with Cut lines on the same layer.
        scored = (SCORE_GROUP,) if shape.action == "Score" and home in cutting - {""} else ()
        layer_tuple = ((base_layer, *scored, actions.HOLDER_SETTINGS[shape.holder])
                       if shape.holder else (base_layer, *scored))
        moves = shape.action == "Cut" and kerf_applies(shape)
        paths.extend(replace(path, layer=layer_tuple, shape=number, group=shape.group) for path in sketch_lines(shape))
        if not outline_cut(shape):
            continue
        if home in edged and shape.action == "Cut" and perforation.pattern(shape.line_style) is None:
            rings = [path.points for path in shape.paths() if path.closed]
            if rings:
                edges.setdefault((layer_tuple, shape.stroke), []).append(rings)
            paths.extend(replace(path, layer=layer_tuple, shape=number, group=shape.group, kerf=moves)
                         for path in shape.paths() if not path.closed)
            continue
        for path in drawn_paths(shape):
            paths.append(replace(path, layer=layer_tuple, shape=number, group=shape.group, kerf=moves))
    for (layer_tuple, stroke), objects in edges.items():
        # Welded outlines belong to no one object; the kerf takes them together.
        label = f"Cut Edge|{stroke}" if stroke else "Cut Edge"
        paths.extend(template.CutPath(ring, closed=True, label=label, layer=layer_tuple, kerf=True)
                     for ring in vector_regions.modify("Weld", objects))
    asked = ((kerf.width_mm, kerf.join, kerf.limit)
             if kerf is not None and kerf.apply and kerf.width_mm > 0 and not kerf.problem() else None)
    return importer.Imported(tuple(paths), width, height,
                             "Template editor", "editor coordinates in millimeters", [],
                             page_size_mm=(width, height), use_document_page=True, kerf=asked)


def drawn_paths(shape):
    """The paths a shape cuts: its outline, or its dashes for a dashed line style."""
    if perforation.pattern(shape.line_style) is None:
        return shape.paths()
    return tuple(perforation.perforate_all(shape.paths(), shape.line_style))


def kerf_applies(shape):
    """StencilCraft compensates only its plain Cut passes: not kiss cuts, die cuts or the
    rest, which an object opened from StencilCraft remembers in `extra`."""
    if not shape.extra:
        return True
    try:
        kind = json.loads(shape.extra).get("kind")
    except (ValueError, AttributeError):
        return True
    return kind in (None, "cut")


DEFAULT_LAYER = "Layer 1"
SCORE_GROUP = "Score"   # the Send group a layer's Score lines make: "Layer 1 / Score"


def with_layers(project):
    """The project with its layers written out: every layer listed, every
    object naming its own. Until a layer is changed, an object on none sits on
    the first layer (layer_of), so a design nobody layers stays as it was;
    every layer edit pins them first."""
    layers = layer_list(project)
    first = layers[0].name
    shapes = tuple(shape if shape.layer.strip() else replace(shape, layer=first) for shape in project.shapes)
    if layers == project.layers and shapes == project.shapes:
        return project
    return replace(project, layers=layers, shapes=shapes)


def _stored(project):
    """What a project file holds: a design whose only layer is an untouched
    Layer 1 is written as before layers, so older releases still open it."""
    if project.layers in ((Layer(DEFAULT_LAYER),), (Layer(DEFAULT_LAYER, color=LAYER_COLORS[0][1]),)):
        return replace(project, layers=(), shapes=tuple(
            replace(shape, layer="") if shape.layer == DEFAULT_LAYER else shape for shape in project.shapes))
    return project


def layer_rows(project, collapsed_layers=(), collapsed_groups=()):
    """Display rows for the Layers panel, layers first in cut order, each with
    its objects nested under it: ("layer", name, members), then ("group",
    gid, members, depth) and ("shape", index, depth) as object_rows gives."""
    rows = []
    layers = layer_list(project)
    homes = [layer_of(project, shape, layers) for shape in project.shapes]
    for layer in layers:
        members = tuple(i for i, home in enumerate(homes) if home == layer.name)
        rows.append(("layer", layer.name, members))
        if layer.name in collapsed_layers:
            continue
        seen = set()
        for index in members:
            group = project.shapes[index].group
            if group is None:
                rows.append(("shape", index, 1))
                continue
            if group in seen:
                continue
            seen.add(group)
            grouped = tuple(i for i in members if project.shapes[i].group == group)
            rows.append(("group", group, grouped, 1))
            if group not in collapsed_groups:
                rows.extend(("shape", i, 2) for i in grouped)
    return tuple(rows)


def drop_objects(project, indices, layer_name, destination=None):
    """Objects dragged onto a layer, or between its objects: they join it, and
    with a destination they also move in the stacking order to before that
    index (as reorder_objects). Returns (project, new indices). Objects
    joining a hidden or locked layer are refused with ValueError; reordering
    within the layer they are on is not."""
    layers = layer_list(project)
    if any(layer_of(project, project.shapes[i], layers) != layer_name for i in indices) and \
            (refusal := layer_refusal(project, layer_name)):
        raise ValueError(refusal)
    shapes, selected = project.shapes, tuple(sorted(set(indices)))
    if destination is not None:
        shapes, selected = reorder_objects(shapes, selected, destination)
    moved = move_to_layer(replace(project, shapes=shapes), selected, layer_name)
    return moved, selected


def place_layer(project, name, position):
    """Drag a layer to a place in the list (its cut order)."""
    project = with_layers(project)
    layers = [layer for layer in project.layers if layer.name != name]
    moving = next(layer for layer in project.layers if layer.name == name)
    layers.insert(max(0, min(len(layers), position)), moving)
    return replace(project, layers=tuple(layers))


def layer_list(project):
    """Every layer the design has, in order, as Illustrator always has one: the
    saved ones, then any name an object carries (from an SVG, say) that has no
    settings yet, else Layer 1."""
    listed = [layer.name for layer in project.layers]
    named = [shape.layer.strip() for shape in project.shapes if shape.layer.strip()]
    extra = [Layer(name) for name in dict.fromkeys(named) if name not in listed]
    return (*project.layers, *extra) or (Layer(DEFAULT_LAYER),)


def layer_of(project, shape, layers=None):
    """The layer an object is on: its own, or the first layer when it names none."""
    return shape.layer.strip() or (layers or layer_list(project))[0].name


def _with_layers(project, layers):
    for layer in layers:
        if problem := layer_problem(layer):
            raise ValueError(problem)
    if len({layer.name for layer in layers}) != len(layers):
        raise ValueError("Another layer already has that name.")
    return replace(project, layers=tuple(layers))


def add_layer(project):
    """A new layer at the top of the list, so first in cut order; returns (project, its name)."""
    project = with_layers(project)
    names = {layer.name for layer in project.layers}
    name = next(f"Layer {number}" for number in range(1, len(names) + 2) if f"Layer {number}" not in names)
    return _with_layers(project, (Layer(name), *project.layers)), name


def update_layer(project, layer_name, /, **changes):
    """Change one layer's settings. As in Illustrator, a layer's eye and lock
    sit over its objects' own (see shown and locked) and never change them."""
    project = with_layers(project)
    layers = list(project.layers)
    position = next((i for i, layer in enumerate(layers) if layer.name == layer_name), None)
    if position is None:
        raise ValueError(f"There is no layer {layer_name!r}.")
    old = layers[position]
    new = replace(old, **changes)
    if new.name != old.name and new.name.strip() != new.name:
        new = replace(new, name=new.name.strip())
    if new.name != old.name and not new.color:   # a new name keeps the color the layer had
        new = replace(new, color=layer_color(old))
    layers[position] = new
    project = _with_layers(project, layers)
    if new.name != old.name:
        project = replace(project, shapes=tuple(replace(shape, layer=new.name) if shape.layer.strip() == old.name
                                                else shape for shape in project.shapes))
    return project


def remove_layer(project, name):
    """Delete a layer and the objects on it, as Illustrator does (Undo brings
    them back). A design keeps at least one layer."""
    project = with_layers(project)
    layers = project.layers
    if name not in {layer.name for layer in layers}:
        raise ValueError(f"There is no layer {name!r}.")
    if len(layers) == 1:
        raise ValueError("A design keeps at least one layer.")
    return replace(project, layers=tuple(layer for layer in layers if layer.name != name),
                   shapes=tuple(shape for shape in project.shapes if shape.layer.strip() != name))


def kept_selection(old, new, indices):
    """The selection after a layer edit took old to new: the same objects where
    they survive (Delete Layer removes some), keeping only those still
    selectable, since hiding or locking a layer lets go of its objects."""
    if len(new.shapes) != len(old.shapes):
        names = {layer.name for layer in layer_list(new)}
        layers = layer_list(old)
        survivors = [i for i, shape in enumerate(old.shapes) if layer_of(old, shape, layers) in names]
        if len(survivors) != len(new.shapes):
            return ()
        place = {old_index: new_index for new_index, old_index in enumerate(survivors)}
        indices = [place[i] for i in indices if i in place]
    return tuple(i for i in indices if i < len(new.shapes) and selectable(new, new.shapes[i]))


def move_layer(project, name, step):
    """Move a layer up (-1) or down (+1) the list, which is its cut order."""
    project = with_layers(project)
    layers = list(project.layers)
    position = next(i for i, layer in enumerate(layers) if layer.name == name)
    target = max(0, min(len(layers) - 1, position + step))
    layers.insert(target, layers.pop(position))
    return replace(project, layers=tuple(layers))


def move_to_layer(project, indices, name):
    """Put these objects on a layer, keeping their own eye and lock."""
    project = with_layers(project)
    if name not in {layer.name for layer in project.layers}:
        raise ValueError(f"There is no layer {name!r}.")
    chosen = set(indices)
    return replace(project, shapes=tuple(
        replace(shape, layer=name) if i in chosen else shape for i, shape in enumerate(project.shapes)))


def layer_refusal(project, name):
    """Why objects cannot go onto this layer now (it is hidden or locked), or None."""
    layer = next((layer for layer in project.layers if layer.name == name), None)
    if layer is not None and layer.locked:
        return f"{name} is locked. Unlock it to put objects on it."
    if layer is not None and not layer.visible:
        return f"{name} is hidden. Show it to put objects on it."
    return None


def hidden_layers(project):
    return frozenset(layer.name for layer in project.layers if not layer.visible)


def _home(shape, layers):
    return shape.layer.strip() or (layers[0].name if layers else "")


def shown(project, shape) -> bool:
    """Drawn, hit and selectable on the canvas: the object's own eye and its
    layer's both open. A hidden layer leaves its objects' eyes as they were."""
    return shape.visible and _home(shape, project.layers) not in hidden_layers(project)


def selectable(project, shape) -> bool:
    """Taken by Select All and kept selected across layer edits: shown, and not on a locked layer. An object's
    own lock still lets it be selected, as before layers."""
    return shown(project, shape) and _home(shape, project.layers) not in {layer.name for layer in project.layers
                                                                          if layer.locked}


def locked(project, shape) -> bool:
    """Not editable: the object is locked, or its layer is."""
    return shape.locked or _home(shape, project.layers) in {layer.name for layer in project.layers if layer.locked}


def layer_summary(layer):
    """One line for the layer list: what the layer cuts with."""
    if not layer.cut:
        return "no cut"
    parts = [layer.material or "current settings"]
    if layer.holder:
        parts.append(f"holder {layer.holder}")
    if layer.overrides:
        parts.append(actions.describe_overrides(layer.overrides))
    if layer.cut_edge:
        parts.append("Cut Edge")
    if layer.pause_after:
        parts.append("pause after")
    return " · ".join(parts)


def live_shapes(shapes, layers=()):
    """The objects Send sees: none from a hidden layer or one set not to cut."""
    off = {layer.name for layer in layers if not (layer.visible and layer.cut)}
    return tuple(shape for shape in shapes if _home(shape, layers) not in off) if off else tuple(shapes)


def holder_defaults(drawing):
    labels = set(actions.HOLDER_SETTINGS.values())
    groups = actions.group_paths(drawing.paths, "layer")
    if len(groups) > 1 or any(key.rsplit(" / ", 1)[-1] in labels for key in groups):
        return {key: (True, label if (label := key.rsplit(" / ", 1)[-1]) in labels else actions.CURRENT_SETTINGS,
                      None, position)
                for position, key in enumerate(groups, 1)}
    return {}

@dataclass(frozen=True)
class Registration:
    inset_mm: float
    length_mm: float
    thickness_mm: float
    pattern: str
    insets_mm: tuple[float, float, float, float] | None = None  # Studio's separate insets: left, top, right, bottom
    # The top-left square's side, and where each L's inset point is (regmarks.ANCHORS).
    # Card Maker's by default; StencilCraft's print-and-cut sheet uses 6 mm and OUTER.
    square_mm: float = regmarks.SQUARE_MM
    anchor: str = regmarks.CENTER

    @classmethod
    def from_marks(cls, marks):
        return cls(marks.inset_mm, marks.length_mm, marks.thickness_mm, marks.pattern, marks.insets_mm,
                   marks.square_mm, marks.anchor)

    def on_page(self, width, height):
        return regmarks.marks(width, height, self.inset_mm, self.length_mm,
                              self.thickness_mm, self.pattern, insets_mm=self.insets_mm,
                              square_mm=self.square_mm, anchor=self.anchor)

    @property
    def card_maker_shape(self):
        """Whether the square and the L placement are Card Maker's: the marks every
        Send setting can describe."""
        return self.square_mm == regmarks.SQUARE_MM and self.anchor == regmarks.CENTER

    def job_options(self):
        """These marks as job.build's mark options."""
        return dict(pattern=self.pattern, mark_inset_mm=self.inset_mm, mark_insets_mm=self.insets_mm,
                    mark_length_mm=self.length_mm, mark_thickness_mm=self.thickness_mm,
                    mark_square_mm=self.square_mm, mark_anchor=self.anchor)


def _configured(layer):
    return layer != Layer(layer.name, visible=layer.visible, locked=layer.locked, color=layer.color)


def send_defaults(project, drawing):
    """Send's layer rows for a design: each layer the project lists sends with its
    material and holder, in the project's layer order; the rest as holder_defaults.
    A shape's own tool holder still picks that holder's settings. Layers with no
    settings of their own send as a design without layers does."""
    defaults = holder_defaults(drawing)
    if not any(_configured(layer) for layer in project.layers):
        return defaults
    rank = {layer.name: number for number, layer in enumerate(project.layers)}
    by_name = {layer.name: layer for layer in project.layers}
    labels = set(actions.HOLDER_SETTINGS.values())
    keys = sorted(actions.group_paths(drawing.paths, "layer"), key=lambda key: rank.get(_layer_of(key, labels), len(rank)))
    rows = {}
    for position, key in enumerate(keys, 1):
        name = _layer_of(key, labels)
        layer = by_name.get(name)
        if name != key and key.rsplit(" / ", 1)[-1] in labels:  # a shape-level holder: that holder's settings
            rows[key] = (True, key.rsplit(" / ", 1)[-1], None, position)
        elif name != key:  # the layer's Score lines: Send's current settings, as before layers
            rows[key] = (True, actions.CURRENT_SETTINGS, None, position)
        elif layer is None:
            rows[key] = (True, actions.CURRENT_SETTINGS, None, position)
        else:
            rows[key] = (True, layer.material or actions.CURRENT_SETTINGS, layer.holder, position)
    return rows


def send_overrides(project, drawing):
    """The overrides each of Send's layer groups carries from its project layer."""
    by_name = {layer.name: layer.overrides + (((actions.PAUSE_AFTER, 1),) if layer.pause_after else ())
               for layer in project.layers if layer.overrides or layer.pause_after}
    labels = set(actions.HOLDER_SETTINGS.values())
    return {key: by_name[name] for key in actions.group_paths(drawing.paths, "layer")
            if (name := _layer_of(key, labels)) in by_name and not key.endswith(f" / {SCORE_GROUP}")}


def _layer_of(key, labels):
    head, separator, tail = key.rpartition(" / ")
    if separator and tail in labels:
        key, separator, tail = head, *head.rpartition(" / ")[1:]
        head = key.rpartition(" / ")[0]
    return head if separator and tail == SCORE_GROUP else key


@dataclass(frozen=True)
class Kerf:
    """The kerf a document carries, as StencilCraft defines it (cutline/kerf.py): the
    width the blade or beam removes, whether the document says it applies to output,
    and the corner join and limit. Cutline keeps it for the document and does not edit
    it: when it applies, Send takes it as its tool holders' kerf override."""
    width_mm: float = 0.0
    apply: bool = False
    join: str = "miter"
    limit: float = 4.0

    def problem(self):
        from . import kerf as kerf_mod
        try:
            kerf_mod.check(self.width_mm, self.join, self.limit)
        except ValueError as error:
            return str(error)
        return None if type(self.apply) is bool else "Kerf apply must be true or false."

    def describe(self):
        return (f"kerf {self.width_mm:g} mm ({self.join} joins"
                + (f", corner limit {self.limit:g}" if self.join == "miter" else "") + ")")


@dataclass(frozen=True)
class Project:
    width: float
    height: float
    shapes: tuple[Shape, ...] = ()
    registration: Registration | None = None
    mat: str = "auto"
    guides: tuple[tuple[str, float], ...] = ()
    layers: tuple[Layer, ...] = ()
    kerf: Kerf | None = None
    # Document-level content of a foreign document Cutline has no field for,
    # kept as JSON text for saving back (see Shape.extra).
    extra: str = ""
    # Send the page flipped left to right, to emboss from the back (cutline/emboss.py). Drawn as designed.
    mirrored: bool = False

    def artwork(self, action="Cut"):
        drawing = artwork(self.shapes, self.width, self.height, action, self.layers, kerf=self.kerf)
        if self.registration is not None and not self.registration.card_maker_shape:
            # Send's mark settings cannot describe these marks, so the cut carries them.
            drawing = replace(drawing, sheet_marks=self.registration.on_page(self.width, self.height))
        if self.mirrored:
            from . import emboss
            drawing = emboss.mirrored(drawing)
        return drawing


def send_action(shapes):
    """The actions a design carries to Send: Cut, Score, or both."""
    present = {shape.action for shape in shapes if shape.visible and shape.action in ACTIONS[:2]}
    if len(present) > 1:
        return ALL_ACTIONS
    return present.pop() if present else None


def with_shapes(current, shapes, current_layer):
    """(project, refusal): *current* holding *shapes*, with objects new since
    *current* placed on *current_layer*. Refusal says why they were not, or is None.

    This happens only once the project writes out its layers; until then an
    object naming no layer is on Layer 1 already. A hidden or locked layer
    refuses new objects, which would vanish or be stuck there."""
    shapes = tuple(shapes)
    project = replace(current, shapes=shapes)
    existing = {id(shape) for shape in current.shapes}
    fresh = [i for i, shape in enumerate(shapes) if id(shape) not in existing and not shape.layer]
    if not (project.layers and current_layer and len(shapes) > len(current.shapes) and fresh
            and current_layer in {layer.name for layer in project.layers}):
        return project, None
    refusal = layer_refusal(project, current_layer)
    return (project, refusal) if refusal else (move_to_layer(project, fresh, current_layer), None)


def toggle_locked(shapes, indices):
    """Lock the shapes at *indices*, or unlock them when all are locked."""
    lock = not all(shapes[i].locked for i in indices)
    return tuple(replace(shape, locked=lock) if i in indices else shape for i, shape in enumerate(shapes))


def sticker_send_refusal(project, exported, has_bundle, pdf):
    """Why a sticker design cannot go to Send yet, or "". *exported* is the
    (PDF, project) of its last Print & Cut export; *pdf* is the PDF open in
    Printed Sheet."""
    if exported is None or not has_bundle or pdf != exported[0]:
        return ("Export Print & Cut… first, then print the PDF at 100%.")
    if project != exported[1]:
        return ("Design changed after export. Export Print & Cut… again and print the new PDF.")
    return ""


def send_handoff(project, origin, applied):
    """What switching to Send does with the design, as Silhouette Studio's
    SEND tab does: Send cuts the design. A design left as it was opened, or
    already in Send, changes nothing. If the edited design supplied Send's
    current job, removing its last cut path blocks the handoff.

    Returns (verdict, action): "apply", "keep", "empty", "stickers" (those
    go through Export Print & Cut) or "invalid" (refused, with the reason
    as the second item)."""
    if project == applied or (applied is None and project == origin):
        return "keep", None
    shapes = live_shapes(project.shapes, project.layers)
    if any(shape.visible and shape.sticker for shape in shapes):
        return "stickers", None
    action = send_action(shapes)
    if action is None:
        if applied is not None:
            return "invalid", "No cut paths in this design. Add a cut path or undo the last edit."
        return "empty", None
    try:
        drawing = project.artwork(action)
    except ValueError as error:
        return "invalid", str(error)
    if not drawing.paths or any(path.length_mm() <= 0 for path in drawing.paths):
        return "invalid", "Draw or resize the paths before sending."
    return "apply", action


class History:
    def __init__(self, project):
        self.current = project
        self.past = []
        self.future = []

    def commit(self, project):
        if project != self.current:
            self.past.append(self.current)
            self.current = project
            self.future.clear()

    def undo(self):
        if self.past:
            self.future.append(self.current)
            self.current = self.past.pop()

    def redo(self):
        if self.future:
            self.past.append(self.current)
            self.current = self.future.pop()


def _sketch_version(value):
    """The first project version that can hold a sketch fill."""
    return 15 if not isinstance(value[0], str) else 16 if value[0] == stipple.KIND else 21


def project_version(project):
    """The lowest format version that can hold every feature the project uses."""
    project = _stored(project)
    version = 2
    if any(shape.kind in MULTI_CONTOUR_KINDS for shape in project.shapes):
        version = 3
    if any(shape.sticker for shape in project.shapes):
        version = 4
    if any(shape.layer for shape in project.shapes) or project.guides:
        version = 5
    if any(shape.handles or (shape.text and shape.text.styled) for shape in project.shapes):
        version = 6
    if any(shape.name or shape.locked for shape in project.shapes):
        version = 7
    if any(shape.sticker and any(shape.sticker.effects) for shape in project.shapes):
        version = 8
    if any(shape.shadow for shape in project.shapes):
        version = 9
    if any(shape.gradient or shape.pattern for shape in project.shapes):
        version = 10
    if project.registration and project.registration.insets_mm:
        version = 11
    if project.layers:
        version = 12
    if project.kerf is not None or project.extra or any(shape.extra for shape in project.shapes):
        version = 13
    if project.registration and not project.registration.card_maker_shape:
        version = 14
    if any(shape.sketch for shape in project.shapes):
        version = 15
    if any(shape.sketch and shape.sketch[0] == stipple.KIND for shape in project.shapes):
        version = 16
    if any(shape.text and shape.text.underline for shape in project.shapes):
        version = 17
    if any(shape.text and shape.text.runs for shape in project.shapes):
        version = 18
    if project.mirrored:
        version = 19
    if any(shape.kind == "Compound" and shape.handles for shape in project.shapes):
        version = 20
    if any(shape.sketch and _sketch_version(shape.sketch) == 21 for shape in project.shapes):
        version = 21
    if any(shape.edge for shape in project.shapes):
        version = 22
    if any(shape.line_corner != "corner" or shape.line_cap != "flat" or shape.print_line for shape in project.shapes):
        version = 23
    return version


def _registration_document(registration):
    if registration is None:
        return None
    fields = asdict(registration)
    if fields["insets_mm"] is None:
        del fields["insets_mm"]  # so older releases still open the file
    else:
        fields["insets_mm"] = list(fields["insets_mm"])
    # Card Maker's square and placement stay out, so files that use them are unchanged.
    if fields["square_mm"] == regmarks.SQUARE_MM:
        del fields["square_mm"]
    if fields["anchor"] == regmarks.CENTER:
        del fields["anchor"]
    return fields


def unsaveable(project):
    """Why a Cutline project file of this design would be refused when opened again
    (project_from_document's page, kerf and kept-data checks), or "" when it would open."""
    if not (_number(project.width, 1) and _number(project.height, 1)):
        return f"Its page must be from 1 to {SHAPE_LIMIT:,} mm on each side."
    if project.kerf is not None and (problem := project.kerf.problem()):
        return f"Its kerf cannot be kept in a project: {problem}"
    kept = [text for text in (project.extra, *(shape.extra for shape in project.shapes)) if text]
    if any(len(text) > MAX_EXTRA_CHARS for text in kept):
        return (f"The StencilCraft data it keeps is larger than the {MAX_EXTRA_CHARS // (1024 * 1024)} MiB a "
                "project holds; save it as a .stencilcraft document instead.")
    if not all(valid_extra(text) for text in kept):
        return "The data it keeps from another format is not valid."
    return ""


def project_document(project):
    """The design as Cutline's project document. Raises ValueError for a design whose
    project file Cutline would refuse to open (unsaveable)."""
    if problem := unsaveable(project):
        raise ValueError(f"This design cannot be saved as a Cutline project. {problem}")
    project = _stored(project)
    objects = []
    for shape in project.shapes:
        fields = asdict(shape)
        for name, default in (("holder", None), ("line_style", "solid"), ("line_width_mm", 0.0),
                              ("line_corner", "corner"), ("line_cap", "flat"), ("print_line", False),
                              ("text", None), ("contours", ()), ("sticker", None), ("layer", ""),
                              ("handles", ()), ("name", ""), ("locked", False), ("shadow", ()),
                              ("gradient", ()), ("pattern", ()), ("sketch", ()), ("edge", ()), ("extra", "")):
            if fields[name] == default:
                del fields[name]
        if fields.get("text"):
            for name in ("underline", "runs"):  # so older releases still open the file
                if not fields["text"][name]:
                    del fields["text"][name]
        if fields.get("sticker"):
            # Unused image effects stay out, so older releases still open the file.
            for effect in ("brightness", "contrast", "saturation", "hue"):
                if fields["sticker"][effect] == 0:
                    del fields["sticker"][effect]
        objects.append(fields)
    document = {"version": project_version(project), "page_mm": [project.width, project.height],
                "registration": _registration_document(project.registration),
                "mat": project.mat, "objects": objects}
    if project.guides:
        document["guides"] = [list(g) for g in project.guides]
    if project.layers:
        # A layer's color, Cut Edge and pause are written only when set, so a design without them stays
        # readable by versions that lacked them.
        document["layers"] = [{key: value for key, value in dict(
            asdict(layer), overrides=[list(pair) for pair in layer.overrides]).items()
            if key not in ("color", "cut_edge", "pause_after") or value} for layer in project.layers]
    if project.kerf is not None:
        document["kerf"] = asdict(project.kerf)
    if project.mirrored:
        document["mirrored"] = True
    if project.extra:
        document["extra"] = project.extra
    return document


def arrange(shapes, indices, where):
    """Bring to Front ("front") or Send to Back ("back"), keeping the
    selection's own order. Returns (shapes, new indices of the selection)."""
    chosen = set(indices)
    moving = [shape for i, shape in enumerate(shapes) if i in chosen]
    rest = [shape for i, shape in enumerate(shapes) if i not in chosen]
    ordered = rest + moving if where == "front" else moving + rest
    start = len(rest) if where == "front" else 0
    return tuple(ordered), range(start, start + len(moving))


def selection_project(project, indices):
    """Studio's Save Selection: the same page with only the selected objects,
    whole groups included, in their stacking order."""
    chosen = set()
    for index in indices:
        chosen.update(group_members(project.shapes, index))
    if not chosen:
        raise ValueError("Select the objects to save.")
    return replace(project, shapes=tuple(shape for i, shape in enumerate(project.shapes) if i in chosen))


def save_project(path, project):
    document = project_document(project)
    files.write(path, json.dumps(document, indent=2, allow_nan=False) + "\n")


def write_project(path, shapes, width, height):
    save_project(path, Project(width, height, tuple(shapes)))


def _number(value, low=-SHAPE_LIMIT, high=SHAPE_LIMIT):
    return type(value) in (int, float) and low <= value <= high


def document_registration(drawing):
    """(Registration or None, a note or "") for a design opened from a file that stores Studio's Print & Cut
    marks: a .studio3 document. Other files leave Page Setup as it was (None)."""
    marks = drawing.inkscape_marks
    if marks is not None and marks.insets_mm is not None:
        return Registration(marks.inset_mm, marks.length_mm, marks.thickness_mm, marks.pattern, marks.insets_mm), ""
    return None, drawing.inkscape_mark_error or ""


def sent_registration(plan, drawing, *, paused=False):
    """The marks a design drawn from Send's job gets, or None. `paused`: Matrix Copy took the mark scan off
    this job, not off the design. The job then does not hold the marks `drawing` has itself, which
    job.build puts before Send's settings."""
    if not (plan.registration or paused):
        return None
    if drawing is not None and (own := drawing.inkscape_marks) is not None:
        inset, insets = own.inset_mm, own.insets_mm
        if own.window_mm is not None:   # a design has no window for its marks: say how far each side is from the edge
            left, top, right, bottom = own.window_mm
            sides = (left, top, plan.grid.sheet_w_mm - right, plan.grid.sheet_h_mm - bottom)
            if max(sides) - min(sides) > 0.01:
                if max(sides) > regmarks.MAX_INSET_MM:
                    raise ValueError(f"This file's registration marks are more than {regmarks.MAX_INSET_MM:g} mm from the "
                                     "page edge. A design cannot keep them there. Send the file as it is.")
                inset, insets = max(sides), sides
        return Registration(inset, own.length_mm, own.thickness_mm, own.pattern, insets)
    if plan.registration:
        return Registration.from_marks(plan.marks)
    if drawing is not None and drawing.sheet_marks is not None:
        return Registration.from_marks(drawing.sheet_marks)
    return Registration.from_marks(plan.marks)


def same_sheet(one, other):
    """Whether two projects have the same page, mat and marks, to the 0.01 mm Send's fields keep."""
    def sizes(project):
        marks = project.registration
        return (project.width, project.height, *(() if marks is None else (
            *(marks.insets_mm or (marks.inset_mm,) * 4), marks.length_mm, marks.thickness_mm, marks.square_mm)))

    def kinds(project):
        marks = project.registration
        return project.mat, marks and (marks.pattern, marks.anchor)

    return kinds(one) == kinds(other) and all(abs(a - b) <= 0.0051 for a, b in zip(sizes(one), sizes(other)))


def import_shapes(path):
    return editable_import(importer.load(path))


def editable_import(drawing):
    omissions = [w for w in drawing.warnings if w.startswith((
        "ignored ", "the file uses CSS", "Excluded Inkscape layers"))]
    if omissions:
        raise ValueError("\n".join(omissions))
    images, skipped = image_shapes(drawing.images)
    notes = [drawing.scale_note, *drawing.warnings]
    if skipped:
        notes.append(f"{skipped} slanted image(s) could not be placed.")
    return images + shapes_from_paths(drawing.paths), "\n".join(notes)


def image_shapes(images):
    """(Sticker shapes, how many were skipped) for a .studio3 document's placed images. Studio keeps each as
    a matrix over a -1..1 square: rotation, then the half width (negative when flipped) and half height
    (Studio 5.0.556.1 saves, 2026-12-10). A slanted one has no Cutline equivalent and is skipped."""
    from . import sticker_assets
    shapes, skipped = [], 0
    for image in images:
        a, b, tx, c, d, ty = image.matrix
        half_w, half_h = math.hypot(a, c), math.hypot(b, d)
        if min(half_w, half_h) < 1e-6 or abs(a * b + c * d) > 1e-4 * half_w * half_h:
            skipped += 1
            continue
        flip = a * d - b * c < 0
        sign = -1 if flip else 1
        rotation = round(math.degrees(math.atan2(sign * c, sign * a)), 6) % 360
        if not (_number(tx - half_w) and _number(ty - half_h) and _number(2 * half_w, 0.1) and _number(2 * half_h, 0.1)):
            raise ValueError("The image positions are outside the design workspace's editable range.")
        sticker, _size = sticker_assets.load_bytes(image.data, image.name[:255] or "Image")
        shapes.append(Shape("Sticker", tx - half_w, ty - half_h, 2 * half_w, 2 * half_h,
                            rotation=rotation if rotation < 359.999999 else 0.0, flip_x=flip, sticker=sticker))
    return tuple(shapes), skipped


def shape_from_path(contour):
    xs, ys = zip(*contour.points)
    x, y = min(xs), min(ys)
    w, h = max(xs)-x, max(ys)-y
    if not all(_number(value) for value in (x, y, w, h)):
        raise ValueError("The vector positions are outside the design workspace's editable range.")
    sw, sh = w or 1, h or 1
    points = tuple([((u-x)/sw, (v-y)/sh) for u, v in contour.points])
    layer = " / ".join(contour.layer).replace("\0", "").strip()[:100].strip()
    return Shape("Path", x, y, w, h, points=points, closed=contour.closed,
                 stroke=contour.stroke if _COLOR.fullmatch(contour.stroke) else "",
                 fill=contour.fill if _COLOR.fullmatch(contour.fill) else "",
                 layer=layer)


def shapes_from_paths(paths):
    return tuple(shape_from_path(contour) for contour in paths)


def card_shapes(paths, cards):
    """A generated layout's cut paths, named Card 1, Card 2... in slot order
    when there is one path per card. Cross-cut layouts keep plain names."""
    shapes = shapes_from_paths(paths)
    if len(shapes) != cards:
        return shapes
    return tuple(replace(shape, name=f"Card {number}") for number, shape in enumerate(shapes, 1))


def styled_contours(paths, original, *, compound=False):
    if len(paths) == 1 and not compound:
        converted = shape_from_path(paths[0])
    else:
        converted = compound_shape(tuple(path.points for path in paths))
    return replace(converted, stroke=original.stroke, fill=original.fill, visible=original.visible,
                   action=original.action, group=original.group, holder=original.holder,
                   **line_look(original), layer=original.layer, name=original.name, locked=original.locked,
                   sketch=original.sketch, edge=original.edge, extra=reshaped_extra(original.extra))


def reshaped_extra(extra):
    """What an object remembers from StencilCraft once its outline has changed: how it is cut (kiss
    cut and the rest) and the number that finds its operation's settings, not the old outline."""
    try:
        kept = json.loads(extra) if extra else {}
    except ValueError:
        return ""
    if not isinstance(kept, dict):
        return ""
    kept = {key: kept[key] for key in ("id", "kind", "production") if key in kept}
    return json.dumps(kept, separators=(",", ":")) if kept else ""


def compound_shape(rings, *, text=None):
    if not rings or any(len(set(ring)) < 3 for ring in rings):
        raise ValueError("The object needs at least one closed contour with an area.")
    xs, ys = zip(*(point for ring in rings for point in ring))
    x, y = min(xs), min(ys)
    w, h = max(xs) - x, max(ys) - y
    if not _number(x) or not _number(y) or not all(_number(n, 0.1) for n in (w, h)):
        raise ValueError("The contours are outside the editable range or smaller than 0.1 mm.")
    normalized = tuple(tuple(((u-x)/w, (v-y)/h) for u, v in ring) for ring in rings)
    return Shape("Text" if text else "Compound", x, y, w, h, contours=normalized, text=text)


def smooth_points(points, *, closed=True, steps=10):
    """A Catmull-Rom curve through every placed point, flattened to a polyline.

    The Curve tool's outline passes through each click, so a template traced
    around a blank lands where the user clicked, between them it bends."""
    points = tuple(points)
    if len(points) < 3:
        return points
    count = len(points)
    if closed:
        at = lambda i: points[i % count]  # noqa: E731
        segments = range(count)
    else:
        at = lambda i: points[max(0, min(count - 1, i))]  # noqa: E731
        segments = range(count - 1)
    curve = []
    for i in segments:
        p0, p1, p2, p3 = at(i - 1), at(i), at(i + 1), at(i + 2)
        for step in range(steps):
            t = step / steps
            t2, t3 = t * t, t * t * t
            curve.append(tuple(0.5 * (2 * p1[k] + (p2[k] - p0[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                                      + (3 * p1[k] - p0[k] - 3 * p2[k] + p3[k]) * t3) for k in (0, 1)))
    if not closed:
        curve.append(points[-1])
    return tuple(curve)


def paste(shapes, clipboard, *, offset=False):
    """Paste copied objects, giving their groups fresh numbers."""
    if offset and clipboard:
        clipboard = move(clipboard, range(len(clipboard)), bounds(clipboard).w + 2, 0)
    groups = {}
    next_group = _next_group(shapes)
    pasted = []
    for shape in clipboard:
        group = shape.group
        if group is not None:
            group = groups.setdefault(group, next_group + len(groups))
        pasted.append(replace(shape, group=group))
    return tuple(shapes) + tuple(pasted)


def erase(shapes, indices, stroke, radius, layers=()):
    """Erase a brush stroke from the chosen shapes. A closed shape keeps its
    style in every piece left; a piece with holes becomes a compound path.
    Objects on a hidden or locked layer are left alone, as on the canvas."""
    off = {layer.name for layer in layers if not layer.visible or layer.locked}
    chosen = [i for i in indices if shapes[i].visible and not shapes[i].sticker and not shapes[i].locked
              and shapes[i].layer.strip() not in off]
    inputs = [(all(path.closed for path in shapes[i].paths()), tuple(path.points for path in shapes[i].paths()))
              for i in chosen]
    results = dict(zip(chosen, vector_regions.erase(inputs, stroke, radius)))
    out, changed = [], False
    for index, shape in enumerate(shapes):
        result = results.get(index)
        if result is None:
            out.append(shape)
            continue
        changed = True
        closed = all(path.closed for path in shape.paths())
        for piece in result:
            if closed:
                paths = tuple(template.CutPath(ring, True) for ring in piece)
                out.append(replace(styled_contours(paths, shape, compound=len(piece) > 1), group=shape.group))
            elif len(set(piece)) >= 2:
                out.append(replace(styled_contours((template.CutPath(piece, False),), shape), group=shape.group))
    return tuple(out), changed


def _valid_handles(handles, count):
    """Stored handles as tuples, or None if they are not a handle per point."""
    if not isinstance(handles, (list, tuple)) or len(handles) != count:
        return None
    out = []
    for entry in handles:
        if not entry:
            out.append(())
            continue
        if not isinstance(entry, (list, tuple)) or len(entry) != 3 or type(entry[2]) is not bool:
            return None
        pair = tuple(tuple(point) for point in entry[:2])
        if not all(len(point) == 2 and all(_number(v, -10, 11) for v in point) for point in pair):
            return None
        out.append((*pair, entry[2]))
    return tuple(out)


def load_project(path, legacy_registration=None):
    return project_from_document(files.parse_json(path.read_text(encoding="utf-8")), legacy_registration)


def project_from_document(document, legacy_registration=None):
    """A project from its saved JSON, every field checked (a .2mf carries one)."""
    if not isinstance(document, dict) or document.get("version") not in range(1, 24):
        raise ValueError("Unsupported template project version.")
    page = document.get("page_mm")
    if not isinstance(page, list) or len(page) != 2 or not all(_number(v, 1) for v in page):
        raise ValueError("Invalid project page size.")
    legacy = document['version'] == 1
    registration = legacy_registration if legacy else None
    if not legacy and document.get('registration') is not None:
        try:
            registration = Registration(**document['registration'])
            registration = replace(registration, anchor=regmarks.ANCHOR_ALIASES.get(
                registration.anchor, registration.anchor))
            insets = registration.insets_mm
            if insets is not None:
                if (document['version'] < 11 or not isinstance(insets, list) or len(insets) != 4 or
                        not all(regmarks.INSET.allows(side) for side in insets)):
                    raise ValueError('Invalid project registration settings.')
                registration = replace(registration, insets_mm=tuple(insets))
            if (registration.pattern not in regmarks.PATTERNS or
                    not regmarks.INSET.allows(registration.inset_mm) or
                    not regmarks.LENGTH.allows(registration.length_mm) or
                    not regmarks.THICKNESS.allows(registration.thickness_mm) or
                    not regmarks.SQUARE.allows(registration.square_mm) or
                    registration.anchor not in regmarks.ANCHORS or
                    (not registration.card_maker_shape and document['version'] < 14)):
                raise ValueError('Invalid project registration settings.')
        except (TypeError, OverflowError) as error:
            raise ValueError('Invalid project registration settings.') from error
    mat = document.get("mat", "auto")
    if not isinstance(mat, str) or mat not in graphtec.MAT_OPTIONS:
        raise ValueError("Invalid project cutting mat.")
    # Older releases could emit guides and layers in v4 projects with stickers.
    if document["version"] < 4 and "guides" in document:
        raise ValueError("This file format version does not support guides.")
    guides_data = document.get("guides", [])
    if not isinstance(guides_data, list) or any(
            not isinstance(guide, list) or len(guide) != 2 or guide[0] not in ("h", "v") or not _number(guide[1])
            for guide in guides_data):
        raise ValueError("Invalid template guides.")
    guides = tuple((axis, float(position)) for axis, position in guides_data)
    layers = _document_layers(document)
    shapes = document.get("shapes" if legacy else "objects")
    if not isinstance(shapes, list):
        raise ValueError("Missing template shapes.")
    result = []
    for item in shapes:
        try:
            fields = {"kind", "x", "y", "width", "height", "radius"} if legacy else Shape.__dataclass_fields__.keys()
            required = fields if legacy else fields - {"stroke", "fill", "group", "holder", "line_style",
                                                        "line_width_mm", "contours", "text", "sticker", "layer",
                                                        "handles", "name", "locked", "shadow", "gradient",
                                                        "pattern", "sketch", "edge", "extra", "line_corner",
                                                        "line_cap", "print_line"}
            if not isinstance(item, dict) or not required <= item.keys() <= fields:
                raise TypeError("incomplete shape")
            shape = Shape(**item)
            numbers = (shape.x, shape.y, shape.width, shape.height, shape.radius)
            kinds = KINDS if legacy else (*KINDS, "Path")
            if document["version"] >= 3:
                kinds += ("Compound", "Text")
            if document["version"] >= 4:
                kinds += ("Sticker",)
            valid = (shape.kind in kinds and
                     all(_number(v) for v in numbers) and shape.radius >= 0 and
                     _number(shape.rotation, -360, 360) and shape.action in ACTIONS and
                     (shape.holder is None or (type(shape.holder) is int and shape.holder in (1, 2))) and
                     shape.line_style in LINE_STYLES and _number(shape.line_width_mm, 0, 5) and
                     shape.line_corner in LINE_CORNERS and shape.line_cap in LINE_CAPS and
                     type(shape.print_line) is bool and
                     (document["version"] >= 23 or not {"line_corner", "line_cap", "print_line"} & item.keys()) and
                     (shape.group is None or (type(shape.group) is int and shape.group > 0)) and
                     isinstance(shape.layer, str) and len(shape.layer) <= 100 and "\0" not in shape.layer and
                     (not shape.layer or document["version"] >= 4) and
                     isinstance(shape.name, str) and len(shape.name) <= 100 and "\0" not in shape.name and
                     (not shape.name or document["version"] >= 7) and
                     type(shape.locked) is bool and (not shape.locked or document["version"] >= 7) and
                     (not shape.shadow or (document["version"] >= 9 and valid_shadow(shape.shadow))) and
                     (not shape.gradient or (document["version"] >= 10 and valid_gradient(shape.gradient))) and
                     (not shape.pattern or (document["version"] >= 10 and valid_pattern(shape.pattern))) and
                     (not shape.sketch or (valid_sketch(shape.sketch) and
                                           document["version"] >= _sketch_version(shape.sketch))) and
                     (not shape.edge or (document["version"] >= 22 and valid_edge(shape.edge))) and
                     (not shape.extra or (document["version"] >= 13 and valid_extra(shape.extra))) and
                     all(type(v) is bool for v in (shape.closed, shape.visible, shape.flip_x, shape.flip_y)))
            shape = replace(shape, stroke=stroke_color(shape.stroke), fill=stroke_color(shape.fill),
                            shadow=tuple(shape.shadow) if valid and shape.shadow else (),
                            gradient=tuple(shape.gradient) if valid and shape.gradient else (),
                            pattern=tuple(shape.pattern) if valid and shape.pattern else (),
                            sketch=tuple(shape.sketch) if valid and shape.sketch else (),
                            edge=tuple(shape.edge) if valid and shape.edge else ())
            if shape.kind == "Path":
                points = tuple(tuple(p) for p in shape.points)
                valid = (valid and len(points) >= 2 and min(shape.width, shape.height) >= 0 and
                         all(len(p) == 2 and all(_number(v, 0, 1) for v in p) for p in points))
                handles = _valid_handles(shape.handles, len(points)) if shape.handles else ()
                valid = valid and (not shape.handles or (handles is not None and document["version"] >= 6))
                shape = replace(shape, points=points, handles=handles or ())
            else:
                valid = (valid and not shape.points and (not shape.handles or shape.kind == "Compound") and
                         (shape.kind == "Line" or min(shape.width, shape.height) >= 0.1))
                shape = replace(shape, points=())
            if shape.kind in MULTI_CONTOUR_KINDS:
                rings = tuple(tuple(tuple(point) for point in ring) for ring in shape.contours)
                valid = (valid and shape.closed and (bool(rings) or shape.kind == "Sticker") and all(
                    len(set(ring)) >= 3 and all(len(point) == 2 and all(_number(v, 0, 1) for v in point)
                                                for point in ring) for ring in rings))
                if shape.kind == "Text":
                    fields = dict(shape.text)
                    fields["path"] = tuple(tuple(point) for point in fields.get("path", ()))
                    fields["runs"] = tuple(tuple(run) for run in fields.get("runs", ()))
                    spec = TextSpec(**fields)
                    valid = (valid and (not spec.styled or document["version"] >= 6) and
                             (not spec.underline or document["version"] >= 17) and
                             (not spec.runs or document["version"] >= 18))
                else:
                    spec = None
                if shape.handles:
                    handles = _valid_handles(shape.handles, sum(map(len, rings)))
                    valid = valid and handles is not None and document["version"] >= 20
                    shape = replace(shape, handles=handles or ())
                valid = valid and (valid_text(spec) if spec else shape.text is None)
                shape = replace(shape, contours=rings, text=spec)
            else:
                valid = valid and not shape.contours and shape.text is None
            if shape.kind == "Sticker" and valid:
                sticker = Sticker(**shape.sticker)
                sticker.validate()
                valid = valid and (not any(sticker.effects) or document["version"] >= 8)
                shape = replace(shape, sticker=sticker)
            else:
                valid = valid and shape.sticker is None
        except (TypeError, ValueError, OverflowError, AttributeError):
            valid = False
        if not valid:
            raise ValueError("Invalid template shape.")
        result.append(shape)
    kerf = None
    if document.get("kerf") is not None:
        try:
            if document["version"] < 13 or not isinstance(document["kerf"], dict):
                raise TypeError("kerf")
            kerf = Kerf(**document["kerf"])
        except TypeError as error:
            raise ValueError("Invalid project kerf settings.") from error
        if problem := kerf.problem():
            raise ValueError(problem)
    extra = document.get("extra", "")
    if extra and (document["version"] < 13 or not valid_extra(extra)):
        raise ValueError("Invalid embedded document data.")
    mirrored = document.get("mirrored", False)
    if type(mirrored) is not bool or (mirrored and document["version"] < 19):
        raise ValueError("Invalid project mirror setting.")
    return Project(*page, tuple(result), registration, mat, guides=guides, layers=layers, kerf=kerf,
                   mirrored=mirrored, extra=extra)


# Kept foreign data is bounded like the documents it came from.
MAX_EXTRA_CHARS = 16 * 1024 * 1024


def valid_extra(value):
    """Foreign-format data kept opaque: JSON text holding one object."""
    if not isinstance(value, str) or len(value) > MAX_EXTRA_CHARS:
        return False
    try:
        return isinstance(json.loads(value), dict)
    except (ValueError, RecursionError):
        return False


def save_design(path, project):
    """Save a design: a .stencilcraft path writes StencilCraft's format, any other a Cutline project."""
    if path.suffix.casefold() == ".stencilcraft":
        from . import stencilcraft
        return stencilcraft.save(path, project)
    return save_project(path, project)


def open_design(path, legacy_registration=None):
    """A design to edit and what to tell the user: Cutline's own project, or a StencilCraft
    document with its layers, curves and settings."""
    if path.suffix.casefold() == ".stencilcraft":
        from . import stencilcraft
        return stencilcraft.to_project(path)
    return load_project(path, legacy_registration), ""


def merge_design(project, other, source="the imported design"):
    """`other` added to `project` as Import adds a file: its objects on top, on their own
    layers, with their curves, fills, holders and groups. Returns the merged project,
    the new objects' indices and a note of what was chosen.

    Layers: a layer `other` names that `project` has keeps `project`'s settings and
    takes the objects; the others are added after `project`'s layers. The page, mat and
    registration stay `project`'s. Kerf: `project`'s own if it has one, else `other`'s.
    Groups are renumbered so they stay apart from `project`'s. Kept foreign data:
    stencilcraft.merge_kept joins `other`'s to `project`'s."""
    notes = []
    base = with_layers(project) if other.layers else project
    names = {layer.name for layer in base.layers}
    added_layers = tuple(layer for layer in other.layers if layer.name not in names)
    shared = [layer.name for layer in other.layers if layer.name in names]
    if shared:
        notes.append("Merged objects into existing layers using this design's layer settings: "
                     + ", ".join(shared) + ".")
    offset = max((shape.group for shape in base.shapes if shape.group is not None), default=0)
    first_layer = (base.layers[0].name if base.layers else "")
    shapes = tuple(replace(shape, group=None if shape.group is None else shape.group + offset,
                           layer=shape.layer or ("" if not other.layers else first_layer))
                   for shape in other.shapes)
    extra, skipped = base.extra, []
    if other.extra:
        # The imported document's own data (its operations, groups, unreadable images) joins
        # this design's, so saving back to StencilCraft keeps both.
        from . import stencilcraft
        extra, shapes, skipped = stencilcraft.merge_kept(base.extra, base.shapes, other.extra, shapes, offset)
    merged = replace(base, shapes=base.shapes + shapes, layers=base.layers + added_layers,
                     guides=base.guides + tuple(g for g in other.guides if g not in base.guides), extra=extra)
    if other.kerf is not None:
        if project.kerf is None:
            merged = replace(merged, kerf=other.kerf)
            notes.append(f"This design takes {source}'s {other.kerf.describe()}"
                         + (", which Send takes as its tool holders' kerf override." if other.kerf.apply
                            else ", which the document does not apply to output."))
        elif other.kerf != project.kerf:
            notes.append(f"This design keeps its own {project.kerf.describe()}; {source}'s "
                         f"{other.kerf.describe()} was not taken.")
    if skipped:
        notes.append(f"Skipped {source} document settings ({', '.join(skipped)}). "
                     "Existing settings were kept.")
    start = len(base.shapes)
    return merged, tuple(range(start, start + len(shapes))), "\n".join(notes)


def import_design(project, path):
    """Import… for a design file Design opens whole (a StencilCraft document): the merged
    project, the new objects' indices and what to tell the user. None for other files,
    which import as plain artwork."""
    if path.suffix.casefold() != ".stencilcraft":
        return None
    from . import stencilcraft
    # Import keeps this design's page and marks, so objects keep their board positions: on a
    # design itself opened on StencilCraft's print-and-cut sheet, its board starts that margin in.
    try:
        kept = json.loads(project.extra) if project.extra else {}
    except ValueError:
        kept = {}
    margin = kept.get(stencilcraft.SHEET_KEY, 0.0) if isinstance(kept, dict) else 0.0
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not 0 <= margin <= SHAPE_LIMIT:
        margin = 0.0
    other, notes = stencilcraft.to_project(path, print_sheet=False, board_at=float(margin))
    merged, added, merge_notes = merge_design(project, other, path.name)
    return merged, added, "\n".join(filter(None, (notes, merge_notes)))


def _document_layers(document):
    data = document.get("layers", [])
    if data and document["version"] < 12:
        raise ValueError("This file format version does not support layer settings.")
    if not isinstance(data, list):
        raise ValueError("Invalid template layers.")
    layers = []
    for item in data:
        try:
            if not isinstance(item, dict) or "name" not in item or not item.keys() <= Layer.__dataclass_fields__.keys():
                raise TypeError("incomplete layer")
            overrides = item.get("overrides", [])
            if not isinstance(overrides, list) or not all(isinstance(pair, list) and len(pair) == 2 for pair in overrides):
                raise TypeError("overrides")
            layer = Layer(**dict(item, overrides=tuple(tuple(pair) for pair in overrides)))
        except TypeError as error:
            raise ValueError("Invalid template layers.") from error
        if problem := layer_problem(layer):
            raise ValueError(problem)
        layers.append(layer)
    if len({layer.name for layer in layers}) != len(layers):
        raise ValueError("Two template layers share a name.")
    return tuple(layers)


def read_project(path, width, height):
    project = load_project(path)
    if (project.width, project.height) != (width, height):
        raise ValueError("Select the project's sheet size and orientation first.")
    return project.shapes


LOCKED_MESSAGE = "Unlock the selected object before editing it."


def has_locked(shapes, indices, layers=()) -> bool:
    held = {layer.name for layer in layers if layer.locked}
    return any(shapes[i].locked or _home(shapes[i], layers) in held for i in indices)


def clean_object_name(value: str) -> str:
    text = value.strip()
    if "\0" in text or len(text) > 100:
        raise ValueError("Enter a name up to 100 characters long.")
    return text


def object_rows(shapes, collapsed_groups=()):
    """Flat display rows for Objects: top-level shapes and collapsible groups."""
    collapsed = set(collapsed_groups)
    seen_groups = set()
    rows = []
    for index, shape in enumerate(shapes):
        group = shape.group
        if group is None:
            rows.append(("shape", index, 0))
            continue
        if group in seen_groups:
            continue
        seen_groups.add(group)
        members = tuple(i for i, item in enumerate(shapes) if item.group == group)
        rows.append(("group", group, members))
        if group not in collapsed:
            for member in members:
                rows.append(("shape", member, 1))
    return tuple(rows)


_KIND_LABELS = {
    "Rounded rectangle": "Rounded rect",
    "Rounded Rectangle": "Rounded rect",
    "Rectangle": "Rectangle",
    "Ellipse": "Ellipse",
    "Polygon": "Polygon",
    "Line": "Line",
    "Compound": "Compound path",
    "Path": "Path",
    "Sticker": "Sticker",
    "Text": "Text",
}


def _dimension_text(shape: Shape, *, unit: str = "mm", spaced: bool = False) -> str:
    scale = 1 / geometry.MM_PER_INCH if unit == "in" else 1.0
    digits = 2 if unit == "in" else 1
    w = abs(shape.width) * scale
    h = abs(shape.height) * scale
    if shape.kind == "Line":
        length = round((w * w + h * h) ** 0.5, digits)
        return f"{length:g} {unit}"
    if shape.kind == "Text" and shape.text and shape.text.value.strip():
        snippet = shape.text.value.strip().split("\n")[0][:12]
        return f"‘{snippet}’"
    joiner = " × " if spaced else "×"
    suffix = f" {unit}" if unit == "in" else ""
    return f"{round(w, digits):g}{joiner}{round(h, digits):g}{suffix}"


def object_name(shape: Shape) -> str:
    """Format an informative human-readable name for an object by user name or kind and size."""
    if shape.name.strip():
        return shape.name.strip()
    label = _KIND_LABELS.get(shape.kind, shape.kind)
    return f"{label} {_dimension_text(shape)}"


def object_display_name(shapes, index: int, *, unit: str = "mm") -> str:
    """Format a distinguishable row label for *shapes[index]* in the Objects hierarchy.

    Custom names are shown verbatim. Unnamed objects sharing a kind are numbered
    sequentially (for example, `Path 1 · 63 × 88` through `Path 8 · 63 × 88`) so
    identical shapes remain individually identifiable.
    """
    return object_display_names(shapes, unit=unit, only=index)[index]


def object_display_names(shapes, *, unit: str = "mm", only=None) -> dict[int, str]:
    """object_display_name for every shape, or for index *only*, in one pass."""
    counts, ordinals = {}, {}
    for i, item in enumerate(shapes):
        if not item.name.strip():
            label = _KIND_LABELS.get(item.kind, item.kind)
            counts[label] = counts.get(label, 0) + 1
            ordinals[i] = counts[label]
    names = {}
    for i, shape in enumerate(shapes):
        if only is not None and i != only:
            continue
        if shape.name.strip():
            names[i] = shape.name.strip()
            continue
        label = _KIND_LABELS.get(shape.kind, shape.kind)
        dim = _dimension_text(shape, unit=unit, spaced=True)
        names[i] = f"{label} {ordinals[i]} · {dim}" if counts[label] > 1 else f"{label} · {dim}"
    return names


def save_state_label(path, dirty: bool) -> str:
    """Short status badge for the document's save state."""
    if dirty:
        return "Unsaved changes" if path is not None else "Unsaved"
    return "Saved" if path is not None else ""


def document_summary(project: Project, cut_count: int, selected_count: int, *, unit: str = "mm") -> str:
    """Compact footer summary of page size, active cut paths, and selection."""
    paths = "1 path" if cut_count == 1 else f"{cut_count} paths"
    if unit == "in":
        w, h = round(project.width / geometry.MM_PER_INCH, 2), round(project.height / geometry.MM_PER_INCH, 2)
        size = f"{w:g} × {h:g} in"
    else:
        size = f"{project.width:g} × {project.height:g} mm"
    return f"{size} · {paths} · {selected_count} selected"


