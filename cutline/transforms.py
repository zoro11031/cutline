"""Silhouette Studio's Transform and Replicate panels (user manual chapter 06).

Every function takes the document's shapes and the selected indices and
returns new shapes (and, where copies are made, which indices are new), so
Design can commit the result as one undoable step.
"""

from __future__ import annotations

import array
import bisect
import ctypes
import math
from dataclasses import replace

from . import _native, editor_model as model, matrix_copy, nesting, path_edit, perforation, sketch_edge, template

SIDES = ("left", "right", "above", "below")


def _box(shapes, indices):
    if not indices:
        raise ValueError("Select an object first.")
    return model.bounds(shapes[i] for i in indices)


def _center(shapes, indices):
    box = _box(shapes, indices)
    return box.x + box.w / 2, box.y + box.h / 2


def _append(shapes, copies):
    """Copies added after the originals, their groups renumbered."""
    out = model.paste(shapes, copies)
    return out, tuple(range(len(shapes), len(out)))


# ---- Transform: move, rotate, scale, shear ------------------------------------

def move_by(shapes, indices, dx, dy):
    _box(shapes, indices)
    return model.move(shapes, indices, dx, dy)


def move_to(shapes, indices, x, y):
    box = _box(shapes, indices)
    return model.move(shapes, indices, x - box.x, y - box.y)


def rotate_by(shapes, indices, angle, center=None):
    """Turn the selection as one, about its center or a chosen center of rotation."""
    _box(shapes, indices)
    return model.rotate_selection(shapes, indices, angle, center=center or _center(shapes, indices))


def rotate_to(shapes, indices, angle):
    """Studio's Rotate To: each object to an absolute angle about its own center."""
    _box(shapes, indices)
    out = shapes
    for i in indices:
        out = model.rotate_selection(out, (i,), (angle - out[i].rotation) % 360)
    return out


def scale_by(shapes, indices, percent):
    if not math.isfinite(percent) or percent <= 0:
        raise ValueError("Enter a scale above 0%.")
    return model.scale_selection(shapes, indices, _center(shapes, indices), percent / 100)


def _map_shape(shape, mapping):
    """Apply a point mapping to a shape, returning a path (or a compound for text and compounds)."""
    seen = replace(shape, visible=True)   # a hidden object keeps its curves too
    if path_edit.editable(seen):
        nodes = path_edit.nodes(seen)
        moved = replace(nodes, points=tuple(mapping(p) for p in nodes.points),
                        handles=tuple((mapping(e[0]), mapping(e[1]), e[2]) if e else () for e in nodes.handles))
        return path_edit.to_shape(moved, shape)
    if shape.kind in ("Compound", "Text"):
        paths = tuple(template.CutPath(tuple(mapping(p) for p in path.points), True) for path in shape.paths())
        return replace(model.styled_contours(paths, shape, compound=True), group=shape.group)
    raise ValueError("Images can be moved, scaled and rotated, but not sheared or distorted.")


def shear(shapes, indices, horizontal, vertical):
    """Studio's Shear: slant by angles in degrees about the selection's center."""
    if not all(math.isfinite(v) and -89 < v < 89 for v in (horizontal, vertical)):
        raise ValueError("Enter shear angles between -89° and 89°.")
    if any(shapes[i].kind == "Sticker" for i in indices):
        raise ValueError("Images can be moved, scaled and rotated, but not sheared or distorted.")
    if not horizontal and not vertical:
        return shapes
    cx, cy = _center(shapes, indices)
    th, tv = math.tan(math.radians(horizontal)), math.tan(math.radians(vertical))

    def slant(point):
        x, y = point[0] - cx, point[1] - cy
        return cx + x + th * y, cy + tv * x + y

    out = list(shapes)
    for i in indices:
        out[i] = _map_shape(shapes[i], slant)
    return tuple(out)


# ---- Mirror and Replicate ------------------------------------------------------

def _offset(box, side, gap):
    return {"left": (-(box.w + gap), 0), "right": (box.w + gap, 0),
            "above": (0, -(box.h + gap)), "below": (0, box.h + gap)}[side]


def mirror_copy(shapes, indices, side, gap=0.0):
    """Studio's Mirror menu: a flipped copy placed to one side."""
    box = _box(shapes, indices)
    copies = tuple(shapes[i] for i in sorted(indices))
    flipped = model.transform_selection(copies, range(len(copies)), "horizontal" if side in ("left", "right")
                                        else "vertical")
    return _append(shapes, model.move(flipped, range(len(flipped)), *_offset(box, side, gap)))


def duplicate_side(shapes, indices, side, gap=0.0):
    """Studio's Duplicate Left / Right / Above / Below."""
    box = _box(shapes, indices)
    copies = tuple(shapes[i] for i in sorted(indices))
    return _append(shapes, model.move(copies, range(len(copies)), *_offset(box, side, gap)))


def replicate_line(shapes, indices, count, axis, gap=0.0):
    """Studio's Row of Three/Four (axis 0) and Column of Three/Four (axis 1): `count` in all."""
    box = _box(shapes, indices)
    step = (box.w + gap, 0) if axis == 0 else (0, box.h + gap)
    original = tuple(shapes[i] for i in sorted(indices))
    copies = []
    for k in range(1, count):
        copies.extend(model.move(original, range(len(original)), step[0] * k, step[1] * k))
    return _append(shapes, tuple(copies))


def rotate_copies(shapes, indices, count):
    """Studio's Rotate One/Two/Three/Five Copies: copies turned evenly about the center."""
    center = _center(shapes, indices)
    original = tuple(shapes[i] for i in sorted(indices))
    copies = []
    for k in range(1, count + 1):
        copies.extend(model.rotate_selection(original, range(len(original)), 360 * k / (count + 1), center=center))
    return _append(shapes, tuple(copies))


def replicate_direction(shapes, indices, copies, gap, angle):
    """Studio's Replicate advanced options: copies in any direction, `gap` apart."""
    if copies < 1:
        return shapes, ()
    box = _box(shapes, indices)
    radians = math.radians(angle)
    ux, uy = math.cos(radians), math.sin(radians)
    extent = abs(box.w * ux) + abs(box.h * uy)
    original = tuple(shapes[i] for i in sorted(indices))
    made = []
    for k in range(1, copies + 1):
        made.extend(model.move(original, range(len(original)), ux * (extent + gap) * k, uy * (extent + gap) * k))
    return _append(shapes, tuple(made))


def fill_page(shapes, indices, area, gap=0.0):
    """Studio's Fill Page: as many copies as fit in `area` (x, y, w, h), starting
    with the original moved into the first place."""
    box = _box(shapes, indices)
    ax, ay, aw, ah = area
    columns, rows = matrix_copy.fits(aw, box.w, gap), matrix_copy.fits(ah, box.h, gap)
    if columns < 1 or rows < 1:
        raise ValueError("The selection is larger than the cutting area.")
    moved = model.move(shapes, indices, ax - box.x, ay - box.y)
    original = tuple(moved[i] for i in sorted(indices))
    copies = []
    for row in range(rows):
        for column in range(columns):
            if row or column:
                copies.extend(model.move(original, range(len(original)), column * (box.w + gap), row * (box.h + gap)))
    return _append(moved, tuple(copies))


def along_path(shapes, indices, path_index, count, *, rotate=True):
    """Studio's Object to Path: `count` copies of the selection spaced evenly
    along another shape's line, turned to follow it."""
    if count < 1:
        raise ValueError("Place at least one copy.")
    carried = [i for i in indices if i != path_index]
    if not carried:
        raise ValueError("Select the object to place, then the path to place it on.")
    lines = shapes[path_index].paths()
    if not lines:
        raise ValueError("Trace the image before placing objects along its outline.")
    line = lines[0]
    points = list(line.points) + ([line.points[0]] if line.closed else [])
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.dist(a, b))
    total = lengths[-1]
    if total <= 0:
        raise ValueError("The path has no length.")
    center = _center(shapes, carried)
    original = tuple(shapes[i] for i in sorted(carried))
    made = []
    spacing = total / count if line.closed else total / max(1, count - 1)
    for k in range(count):
        target = min(total, k * spacing)
        segment = bisect.bisect_right(lengths, target) - 1 if target < total else len(points) - 2
        segment = min(segment, len(points) - 2)
        a, b = points[segment], points[segment + 1]
        span = math.dist(a, b) or 1
        t = (target - lengths[segment]) / span
        at = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        placed = model.move(original, range(len(original)), at[0] - center[0], at[1] - center[1])
        if rotate:
            angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
            if angle % 360:
                placed = model.rotate_selection(placed, range(len(placed)), angle, center=at)
        made.extend(placed)
    return _append(shapes, tuple(made))


# ---- Nesting ----------------------------------------------------------------------

_bound_lib: object | None = None


def _native_nest() -> ctypes.CDLL:
    """Return the native library with the nesting entry point bound."""
    lib = _native.require()
    global _bound_lib
    if lib is not _bound_lib:
        c_dptr = ctypes.POINTER(ctypes.c_double)
        c_u8ptr = ctypes.POINTER(ctypes.c_uint8)
        c_u32ptr = ctypes.POINTER(ctypes.c_uint32)

        lib.cutline_nest_pack.argtypes = [
            c_dptr, ctypes.c_size_t, c_u32ptr, ctypes.c_size_t,
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_uint32,
            c_u8ptr, c_dptr, c_dptr,
        ]
        lib.cutline_nest_pack.restype = ctypes.c_int32
        _bound_lib = lib
    return lib


_NEST_STATUS = {
    1: "a required pointer was null",
    2: "the shape offsets do not match the coordinates",
    3: "a coordinate, the area or the padding is not finite",
    4: "too many rotations; the most is 3600",
    5: "the native library hit an internal error",
}


def _native_nest_pack(lib, shapes, units, area, *, padding, rotations):
    ax, ay, aw, ah = area
    coords = array.array("d")
    offsets = [0]
    for unit in units:
        start = len(coords)
        for i in unit:
            for path in model._selection_paths(shapes[i]):
                for px, py in path.points:
                    coords.append(px)
                    coords.append(py)
        if len(coords) == start:
            raise ValueError("Nesting failed: an object has no outline to place.")
        offsets.append(len(coords) // 2)

    unit_count = len(units)
    coords_buf = (ctypes.c_double * len(coords)).from_buffer(coords)
    offsets_buf = (ctypes.c_uint32 * len(offsets))(*offsets)
    out_placed = (ctypes.c_uint8 * unit_count)()
    out_angles = (ctypes.c_double * unit_count)()
    out_rects = (ctypes.c_double * (4 * unit_count))()

    status = lib.cutline_nest_pack(
        coords_buf,
        len(coords),
        offsets_buf,
        unit_count,
        float(ax),
        float(ay),
        float(aw),
        float(ah),
        float(padding),
        min(max(1, int(rotations)), 0xFFFFFFFF),
        out_placed,
        out_angles,
        out_rects,
    )
    if status != 0:
        _native.raise_status("Nesting", status, _NEST_STATUS)

    half_pad = padding / 2
    return _moved(shapes, units, [
        (float(out_angles[u]), float(out_rects[4 * u]) + half_pad, float(out_rects[4 * u + 1]) + half_pad)
        if out_placed[u] else None for u in range(unit_count)])


def _moved(shapes, units, places, grounds=None):
    """`shapes` with each unit turned and moved to its (angle, x, y), as (shapes, placed, left out).
    `grounds` are the Parts that were packed, where they reach past the shapes' own bounds."""
    out = list(shapes)
    placed, left_out = [], []
    for number, (unit, place) in enumerate(zip(units, places)):
        if place is None:
            left_out.extend(unit)
            continue
        angle, x, y = place
        center = None
        if grounds:
            angle, center, (dx, dy) = nesting.move(grounds[number], place)
        turned = model.rotate_selection(tuple(out[i] for i in unit), range(len(unit)), angle, center=center)
        if not grounds:
            box = model.bounds(turned)
            dx, dy = x - box.x, y - box.y
        for i, shape in zip(unit, model.move(turned, range(len(turned)), dx, dy)):
            out[i] = shape
        placed.extend(unit)
    return tuple(out), tuple(sorted(placed)), tuple(sorted(left_out))


def _reach(shape):
    """How far a sketch edge can stray from the shape's outline."""
    return sketch_edge.reach(shape.edge) if shape.edge and model.edgeable(shape) else 0


def _part(shape):
    """The ground a shape takes on the material. Only a cut leaves a hole to use."""
    holes = (shape.action == "Cut" and not shape.sticker and model.outline_cut(shape)
             and perforation.pattern(shape.line_style) is None)
    if reach := _reach(shape):
        return nesting.Part((*((path.points, True) for path in shape.paths() if path.closed),
                             *nesting.around(shape.paths(), reach)))
    return nesting.part(model._selection_paths(shape), holes)


def nest(shapes, indices, area, *, padding=1.0, rotations=4, interlock=False, border=None, avoid=()):
    """Studio's Nesting: pack the selection into `area` (x, y, w, h), trying
    `rotations` evenly spaced turns of each object. Objects are packed by their
    bounding boxes, largest first, each at the lowest then leftmost place it
    fits. With `interlock` they are packed by their outlines, so small objects
    can sit in the gaps and holes of larger ones. `border` is a closed shape to
    stay inside, and `avoid` holds shapes to keep clear of. Returns
    (shapes, placed indices, indices that did not fit)."""
    units = list(model.selected_units(shapes, indices).values())
    if not units:
        raise ValueError("Select the objects to nest.")
    avoid = [shape for shape in avoid if _in_the_way(shape, area, padding)]
    strays = [border] if border and _reach(border) else []   # its edge strays into the area too
    plain = not (avoid or strays or any(_reach(shapes[i]) for unit in units for i in unit))
    results = []
    if border is None or _fills_its_box(border):
        border = None
        if plain:
            results.append(_native_nest_pack(_native_nest(), shapes, units, area, padding=padding, rotations=rotations))
    parts = [[part for part in (_part(shapes[i]) for i in unit) if part] for unit in units]
    if not all(parts):
        raise ValueError("Nesting failed: an object has no outline to place.")
    # Outlines take their rows in small steps, so boxes that fit exactly can beat them.
    for boxes in ((False,) if interlock else ()) + (() if results else (True,)):
        fixed = [part for part in (_box_part(shape) if boxes else _part(shape) for shape in avoid) if part]
        fixed.extend(nesting.Part(nesting.around(shape.paths(), _reach(shape))) for shape in strays)
        results.append(_moved(shapes, units, nesting.pack(
            parts, area, padding=padding, rotations=rotations, border=border and _part(border), fixed=fixed,
            boxes=boxes), parts))
    return min(results, key=_rank)


def _in_the_way(shape, area, padding):
    """Whether a shape's outline comes near what is nested in `area`. One that runs round the
    whole area does not: the area's own edges keep everything clear of it."""
    x, y, w, h = area
    reach = _reach(shape)
    inside, near = padding / 2 + 1e-6 - reach, padding + reach
    if model.touched(shape, x + inside, y + inside, x + w - inside, y + h - inside):
        return True
    box = model.bounds((shape,))
    around = box.x <= x and box.y <= y and box.x + box.w >= x + w and box.y + box.h >= y + h
    return not around and model.touched(shape, x - near, y - near, x + w + near, y + h + near)


def _box_part(shape):
    box = model.bounds((shape,))
    reach = _reach(shape)
    x, y, right, bottom = box.x - reach, box.y - reach, box.x + box.w + reach, box.y + box.h + reach
    return nesting.Part(((((x, y), (right, y), (right, bottom), (x, bottom)), True),))


def _rank(result):
    """Sorts nesting results: the fewest objects left over, then the least length of material."""
    shapes, placed, left = result
    box = model.bounds(shapes[i] for i in placed) if placed else None
    return len(left), round(box.y + box.h, 3) if box else 0


def _fills_its_box(shape):
    """Whether a border is an upright rectangle with square corners, which its bounds describe."""
    paths, box = shape.paths(), model.bounds((shape,))
    points = paths[0].points
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, (*points[1:], points[0])))) / 2
    return len(paths) == 1 and area >= box.w * box.h * (1 - 1e-9)


# Studio's Replicate panel presets, in Studio's order, shared by both
# frontends. Each is (label, operation, arguments before the spacing,
# whether the panel's spacing applies).
REPLICATE_PRESETS = (
    *((f"Duplicate {side}", duplicate_side, (side,), True) for side in SIDES),
    *((f"Mirror copy {side}", mirror_copy, (side,), True) for side in SIDES),
    ("Row of 3", replicate_line, (3, 0), True),
    ("Row of 4", replicate_line, (4, 0), True),
    ("Column of 3", replicate_line, (3, 1), True),
    ("Column of 4", replicate_line, (4, 1), True),
    *((f"Rotate {count} {'copy' if count == 1 else 'copies'} around the center", rotate_copies, (count,), False)
      for count in (1, 2, 3, 5)),
)


def replicate_preset(shapes, indices, label, gap=0.0):
    """Run one of REPLICATE_PRESETS by its label."""
    for name, operation, args, spaced in REPLICATE_PRESETS:
        if name == label:
            return operation(shapes, indices, *args, *((gap,) if spaced else ()))
    raise ValueError(f"Unknown replicate preset: {label}")


def cut_area(project, device):
    """The area the cutter can reach on this page: Studio's cut area,
    inside the registration marks when the page has them."""
    width = min(project.width, device.width_mm)
    height = min(project.height, device.length_mm)
    marks = project.registration.on_page(project.width, project.height) if project.registration else None
    if marks:
        x, y = marks.origin_mm
        return x, y, min(width - x, marks.reg_width_mm), min(height - y, marks.reg_length_mm)
    return 0.0, 0.0, width, height


NEST_AREAS = {"cut": "Cut area", "selected": "Selected border"}
NEST_ROTATIONS = {1: "None", 2: "180°", 4: "90°", 8: "45°"}
INTERLOCK_LABEL = "Interlock shapes"
INTERLOCK_TIP = "Fits small shapes into the gaps and holes of larger ones."


def nest_selection(shapes, selection, where, cut_area_box, *, padding=1.0, rotations=4,
                   interlock=False, page=(0, 0), layers=()):
    """Studio's Nesting: the selection packed into the cut area, or into the
    front-most selected closed shape when `where` is "selected". Unselected
    shapes that Send would cut are kept clear of. What does not fit goes beside
    the `page` (width, height), unless nothing fits and nothing moves.
    Returns (shapes, placed, left over)."""
    selection = list(selection)
    chosen = set(selection)
    live = {id(shape) for shape in model.live_shapes(shapes, layers)}
    avoid = [shape for i, shape in enumerate(shapes)
             if i not in chosen and id(shape) in live and shape.visible and shape.action != "None"
             and model._selection_paths(shape)]
    edge = None
    if where == "selected":
        def closed(shape):
            paths = shape.paths()
            return bool(paths) and all(path.closed for path in paths)

        border = max((i for i in selection if closed(shapes[i])), default=None)
        if border is None or len(selection) < 2:
            raise ValueError("Select the shapes to nest and, front-most, the border to nest them in.")
        box = model.bounds((shapes[border],))
        area = (box.x, box.y, box.w, box.h)
        selection.remove(border)
        edge = shapes[border]
    else:
        area = cut_area_box
    out, placed, left = nest(shapes, selection, area, padding=padding, rotations=rotations, interlock=interlock,
                             border=edge, avoid=avoid)
    return (_set_aside(out, left, area, page, padding) if placed and left else out), placed, left


ASIDE_MM = 5.0   # between the page and what did not fit on it


def _set_aside(shapes, left, area, page, padding):
    """`shapes` with the `left` ones moved off the page, clear of everything else."""
    right, bottom = max(page[0], area[0] + area[2]), max(page[1], area[1] + area[3])
    top_left = min(0, area[0]), min(0, area[1])
    outside = set(left)
    fixed = [part for part in (_box_part(shape) for i, shape in enumerate(shapes)
                               if i not in outside and model._selection_paths(shape)) if part]
    fixed.append(nesting.Part(((((top_left[0], top_left[1]), (right, top_left[1]), (right, bottom),
                                 (top_left[0], bottom)), True),)))
    limit = model.SHAPE_LIMIT
    units = list(model.selected_units(shapes, left).values())
    for x, y in ((right + ASIDE_MM, top_left[1]), (top_left[0], bottom + ASIDE_MM), (-limit, -limit)):
        if not units or x >= limit or y >= limit:
            continue
        parts = [[_box_part(shapes[i]) for i in unit] for unit in units]
        places = nesting.pack(parts, (x, y, limit - x, limit - y), padding=max(padding, 1.0), rotations=1,
                              fixed=fixed, boxes=True)
        shapes, _placed, _left = _moved(shapes, units, places, parts)
        for unit, place in zip(units, places):
            if place is not None:
                box = nesting.bounds([_box_part(shapes[i]) for i in unit])
                if math.dist(box[:2], place[1:]) > 1e-3:
                    raise ValueError(NO_ROOM_ASIDE)
                fixed.extend(_box_part(shapes[i]) for i in unit)
        units = [unit for unit, place in zip(units, places) if place is None]
    if units:
        raise ValueError(NO_ROOM_ASIDE)
    return shapes


NO_ROOM_ASIDE = "The shapes that do not fit have no room beside the page. Select fewer shapes."


def nest_report(placed, left):
    if not left:
        return f"Nested {len(placed)} object(s)."
    if not placed:
        return f"{len(left)} object(s) did not fit. Nothing was moved."
    return f"Nested {len(placed)} object(s); {len(left)} did not fit and {'was' if len(left) == 1 else 'were'} " \
           "moved beside the page."
