"""Read StencilCraft's native document (.stencilcraft) into cut paths.

StencilCraft (github.com/storytold/stencilcraft) saves plain JSON. The field
names, units and meaning used here come from the format's definition in
craft-libs (craft-stencilcraft-format and craft-stencilcraft-document), as
checked on 2026-12-09; docs/stencilcraft-format.md says what is read, what
is left out, and why. Cutline only reads this format.

The file is one JSON object. A header `{"stencilcraft": {"name":
"stencilcraft", "version": 2}}` shares it with the document fields. Only
version 2 exists; any other version is refused, as StencilCraft refuses it.

Every length is in millimetres on the board ("artboard"), with the origin at
its top-left corner and y growing downwards: the same convention as Cutline's
sheet, so nothing is scaled or flipped. Each shape's path is a list of
MoveTo / LineTo / QuadTo / CurveTo / ClosePath elements. Curves are flattened
to the importer's chord tolerance, as the SVG reader does. A shape with
several contours (a compound path, a letter with a counter, a ring) becomes
one closed CutPath per contour, sharing the shape's label, so a hole stays a
hole, and Sort Interior Contours First cuts it before the outline around it.

What decides whether a shape is imported, in this order:

- a hidden shape is left out (StencilCraft never draws, selects or exports it);
- a shape whose layers are all hidden is left out; a shape on no layer is
  imported with no layer;
- a shape whose operations are all Guide operations or hidden operations is
  left out, since StencilCraft never sends those to a machine;
- a shape set to Ignore in StencilCraft's send preview is left out;
- a shape whose centre lies on one of the extra pages beside the board is
  left out: Cutline imports the main board only.

Locked shapes and layers are imported like any other: locking only stops
editing. The layer a shape is imported on is the first visible layer that
lists it, which is what Send by layer groups. Each shape's line and fill
colours (StencilCraft's cut-by-colour keys) become the path's stroke and
fill. Everything else in the document is reported in the warnings when it is
present and would change what gets cut.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .importer import CHORD_TOLERANCE_MM, ImportError_, Imported, _cubic, _quadratic
from .template import CutPath

FORMAT_NAME = "stencilcraft"
FORMAT_VERSION = 2

# Caps for untrusted input. The largest example StencilCraft ships is
# 138 KB; these leave room for real documents and stop a hostile one.
MAX_BYTES = 50 * 1024 * 1024
MAX_SHAPES = 100_000
MAX_LAYERS = 10_000
MAX_OPERATIONS = 10_000
MAX_PAGES = 100            # StencilCraft's own MAX_PAGES
MAX_PATH_ELEMENTS = 1_000_000
MAX_MEMBERS = 1_000_000
MAX_POINTS = 1_000_000     # flattened points across the whole import
MAX_NAME_CHARS = 1024      # StencilCraft's MAX_NAME_BYTES, counted generously
MAX_COORD_MM = 1_000_000.0  # a kilometre: anything larger is not a design

_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
_SEND = ("tool1", "tool1-outline", "tool2", "tool2-outline", "ignore")
_KINDS = ("cut", "kiss-cut", "die-cut", "draw", "score", "engrave", "perforate",
          "print-then-cut", "punch", "guide")
_DEFAULT_SETTINGS = {"power": 0, "speed_mm_per_min": 0, "passes": 1, "focus_mm": 0, "kerf_mm": 0,
                     "tabs": [], "tip": None, "deboss": False, "punch_diameter_mm": None}
_SHAPE_EXTRAS = (("material", "material names"), ("attach", "Attach groups"), ("mat", "manual mat choices"),
                 ("stroke_width_mm", "line widths"), ("fill_pattern", "pattern fills"),
                 ("fill_gradient", "gradient fills"), ("group", "Combine and Flatten source shapes"))


class Damaged(ImportError_):
    """The file is JSON with a StencilCraft header, but its content is not a valid document."""


def _damaged(message):
    return Damaged(f"This StencilCraft document cannot be read: {message}.")


def _reject_constant(name):
    raise ValueError(f"{name} is not a JSON number")


def _read(path) -> object:
    try:
        with open(path, "rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except OSError as error:
        raise ImportError_(f"Could not read {Path(path).name}: {error.strerror or error}") from None
    if len(raw) > MAX_BYTES:
        raise ImportError_(f"StencilCraft file exceeds the {MAX_BYTES // (1024 * 1024)} MiB size limit.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ImportError_("Not a StencilCraft document: the file is not UTF-8 text.") from None
    try:
        # JSON has no NaN or Infinity; Python's reader would accept them.
        return json.loads(text, parse_constant=_reject_constant)
    except RecursionError:
        raise ImportError_("Not a StencilCraft document: the JSON nests too deeply.") from None
    except ValueError as error:   # json.JSONDecodeError is a ValueError
        raise ImportError_(f"Not a StencilCraft document: the file is not complete, valid JSON ({error}).") from None


def _check_header(document):
    header = document.get(FORMAT_NAME) if isinstance(document, dict) else None
    if not isinstance(header, dict) or header.get("name") != FORMAT_NAME:
        raise ImportError_("Not a StencilCraft document: the file has no StencilCraft header.")
    version = header.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise ImportError_("Not a StencilCraft document: the header has no format version.")
    if version > FORMAT_VERSION:
        raise ImportError_(f"This StencilCraft document uses format version {version}, newer than the "
                           f"version {FORMAT_VERSION} Cutline reads. Export it from StencilCraft as SVG to cut it.")
    if version != FORMAT_VERSION:
        raise ImportError_(f"This StencilCraft document uses format version {version}, an early development "
                           f"format that StencilCraft itself no longer opens. Cutline reads version {FORMAT_VERSION}.")


# --------------------------------------------------------------------------
# typed field readers: each says where the fault is
# --------------------------------------------------------------------------

def _field(obj, key, where, kind, default=..., *, required=False):
    if key not in obj:
        if required or default is ...:
            raise _damaged(f"{where} has no {key}")
        return default
    value = obj[key]
    if kind is float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif kind is int:
        ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2 ** 64
    else:
        ok = isinstance(value, kind)
    if not ok:
        raise _damaged(f"{where}: {key} has the wrong type")
    return value


def _mm(obj, key, where, *, positive=False, minimum=None):
    value = float(_field(obj, key, where, float, required=True))
    if not math.isfinite(value) or abs(value) > MAX_COORD_MM:
        raise _damaged(f"{where}: {key} is not a usable length")
    if positive and value <= 0:
        raise _damaged(f"{where}: {key} must be positive")
    if minimum is not None and value < minimum:
        raise _damaged(f"{where}: {key} cannot be negative")
    return value


def _name(obj, key, where):
    value = _field(obj, key, where, str, required=True)
    if len(value) > MAX_NAME_CHARS or "\0" in value:
        raise _damaged(f"{where}: {key} is too long or contains a NUL")
    return value


def _ids(obj, where, budget):
    members = _field(obj, "members", where, list, [])
    if len(members) > budget[0]:
        raise ImportError_(f"StencilCraft document has more than {MAX_MEMBERS:,} layer and operation memberships.")
    budget[0] -= len(members)
    out = []
    for member in members:
        if isinstance(member, bool) or not isinstance(member, int) or not 0 <= member < 2 ** 64:
            raise _damaged(f"{where}: a member is not a shape id")
        out.append(member)
    return out


def _point(value, where):
    if isinstance(value, dict):
        if "x" not in value or "y" not in value:
            raise _damaged(f"{where}: a point needs x and y")
        x, y = value["x"], value["y"]
    elif isinstance(value, list) and len(value) == 2:
        x, y = value
    else:
        raise _damaged(f"{where}: a point is not {{x, y}}")
    for v in (x, y):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > MAX_COORD_MM:
            raise _damaged(f"{where}: a point is not a usable position")
    return (float(x), float(y))


def _elements(path, where):
    """The path as (verb, points) pairs, every element checked."""
    out = []
    for index, element in enumerate(path):
        here = f"{where}, element {index + 1}"
        if element == "ClosePath":
            out.append(("ClosePath", ()))
            continue
        if not isinstance(element, dict) or len(element) != 1:
            raise _damaged(f"{here} is not a path element")
        (verb, value), = element.items()
        if verb == "ClosePath" and value is None:
            out.append(("ClosePath", ()))
        elif verb in ("MoveTo", "LineTo"):
            out.append((verb, (_point(value, here),)))
        elif verb in ("QuadTo", "CurveTo"):
            count = 2 if verb == "QuadTo" else 3
            if not isinstance(value, list) or len(value) != count:
                raise _damaged(f"{here}: {verb} needs {count} points")
            out.append((verb, tuple(_point(p, here) for p in value)))
        else:
            raise _damaged(f"{here} is not MoveTo, LineTo, QuadTo, CurveTo or ClosePath")
    if out and out[0][0] != "MoveTo":
        raise _damaged(f"{where} does not start with MoveTo")
    return out


def _contours(elements, tolerance):
    """Flattened contours as (points, closed), one per MoveTo."""
    contours, points, start, closed = [], [], None, False

    def finish():
        if points:
            contours.append((points, closed))

    for verb, pts in elements:
        if verb == "MoveTo":
            finish()
            points, start, closed = [pts[0]], pts[0], False
            continue
        if verb == "ClosePath":
            if points:
                closed = True
            continue
        if closed:
            # Drawing on after a close starts a new contour at the closed one's start.
            finish()
            points, closed = [start], False
        current = points[-1]
        if verb == "LineTo":
            points.append(pts[0])
        elif verb == "QuadTo":
            points.extend(_quadratic(current, pts[0], pts[1], tolerance))
        else:
            points.extend(_cubic(current, pts[0], pts[1], pts[2], tolerance))
    finish()
    out = []
    for pts, is_closed in contours:
        if is_closed and len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-9:
            pts = pts[:-1]
        out.append((tuple(pts), is_closed))
    return out


def _colour(production, key, where):
    value = production.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or not _COLOUR.fullmatch(value):
        raise _damaged(f"{where}: {key} is not a #rrggbb colour")
    return value.lower()


def _plural(count, word):
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


# --------------------------------------------------------------------------
# the loader
# --------------------------------------------------------------------------

def load(path, tolerance: float = CHORD_TOLERANCE_MM) -> Imported:
    """Read a .stencilcraft document into cut paths in millimetres."""
    document = _read(path)
    _check_header(document)

    board = _field(document, "board", "the document", dict, required=True)
    width = _mm(board, "width_mm", "the board", positive=True)
    height = _mm(board, "height_mm", "the board", positive=True)
    kerf = _field(document, "kerf", "the document", dict, required=True)
    kerf_mm = _mm(kerf, "width_mm", "the kerf", minimum=0.0)
    _field(kerf, "apply_to_exports", "the kerf", bool, required=True)
    layers = _field(document, "layers", "the document", list, required=True)
    operations = _field(document, "operations", "the document", list, [])
    shapes = _field(document, "shapes", "the document", list, [])
    images = _field(document, "images", "the document", list, [])
    pages = _field(document, "pages", "the document", list, [])
    setup = _field(document, "board-setup", "the document", dict, {})
    if len(shapes) > MAX_SHAPES:
        raise ImportError_(f"StencilCraft document has more than {MAX_SHAPES:,} shapes.")
    if len(layers) > MAX_LAYERS or len(operations) > MAX_OPERATIONS:
        raise ImportError_(f"StencilCraft document has more than {MAX_LAYERS:,} layers or operations.")
    if len(pages) >= MAX_PAGES:
        raise ImportError_(f"StencilCraft document has more than {MAX_PAGES} pages.")

    # Shapes first: memberships naming no shape are dropped, as StencilCraft does on load.
    budget = [MAX_PATH_ELEMENTS]
    store = {}
    for index, shape in enumerate(shapes):
        where = f"shape {index + 1}"
        if not isinstance(shape, dict):
            raise _damaged(f"{where} is not an object")
        ident = _field(shape, "id", where, int, required=True)
        where = f"shape {ident}"
        if ident in store:
            raise _damaged(f"{where}: the id is used twice")
        path_value = _field(shape, "path", where, list, required=True)
        if len(path_value) > budget[0]:
            raise ImportError_(f"StencilCraft document has more than {MAX_PATH_ELEMENTS:,} path elements.")
        budget[0] -= len(path_value)
        production = _field(shape, "production", where, dict, {})
        hidden_contours = _field(production, "hidden_contours", where, list, [])
        if any(isinstance(i, bool) or not isinstance(i, int) or i < 0 for i in hidden_contours):
            raise _damaged(f"{where}: hidden_contours is not a list of contour numbers")
        send = production.get("send")
        if send is not None and send not in _SEND:
            raise _damaged(f"{where}: send is not one of {', '.join(_SEND)}")
        text = _field(shape, "text", where, dict, None)
        store[ident] = dict(
            index=index, elements=_elements(path_value, where),
            hidden=_field(shape, "hidden", where, bool, False),
            locked=_field(shape, "locked", where, bool, False),
            stroke=_colour(production, "line_color", where), fill=_colour(production, "fill_color", where),
            hidden_contours=set(hidden_contours), send=send, text=text is not None,
            extras={label for key, label in _SHAPE_EXTRAS if production.get(key) is not None})

    members_budget = [MAX_MEMBERS]
    layer_list = []
    for index, layer in enumerate(layers):
        where = f"layer {index + 1}"
        if not isinstance(layer, dict):
            raise _damaged(f"{where} is not an object")
        name = _name(layer, "name", where)
        layer_list.append((name, _field(layer, "visible", f"layer {name!r}", bool, required=True),
                           _field(layer, "locked", f"layer {name!r}", bool, False),
                           _ids(layer, f"layer {name!r}", members_budget)))

    op_list = []
    for index, op in enumerate(operations):
        where = f"operation {index + 1}"
        if not isinstance(op, dict):
            raise _damaged(f"{where} is not an object")
        _field(op, "id", where, int, required=True)
        name = _name(op, "name", where)
        kind = _field(op, "kind", f"operation {name!r}", str, required=True)
        if kind not in _KINDS:
            raise _damaged(f"operation {name!r}: kind {kind[:40]!r} is not a StencilCraft operation")
        settings = _field(op, "settings", f"operation {name!r}", dict, {})
        changed = sorted(key for key, default in _DEFAULT_SETTINGS.items()
                         if key in settings and settings[key] != default)
        op_list.append((name, kind, _field(op, "visible", f"operation {name!r}", bool, True),
                        _ids(op, f"operation {name!r}", members_budget), changed))

    page_rects = []
    for index, page in enumerate(pages):
        where = f"page {index + 2}"
        if not isinstance(page, dict):
            raise _damaged(f"{where} is not an object")
        x, y = _mm(page, "x_mm", where), _mm(page, "y_mm", where)
        page_rects.append((x, y, x + _mm(page, "width_mm", where, positive=True),
                           y + _mm(page, "height_mm", where, positive=True)))

    layers_of, ops_of = {}, {}
    for position, (_name_, _visible, _locked, members) in enumerate(layer_list):
        for ident in dict.fromkeys(members):
            if ident in store:
                layers_of.setdefault(ident, []).append(position)
    for position, (_name_, _kind, _visible, members, _changed) in enumerate(op_list):
        for ident in dict.fromkeys(members):
            if ident in store:
                ops_of.setdefault(ident, []).append(position)

    paths: list[CutPath] = []
    left_out = {"hidden": 0, "hidden layer": 0, "guide or hidden operation": 0, "send set to Ignore": 0,
                "extra page": 0}
    unassigned = no_layer = text_count = tool_count = degenerate = 0
    other_kinds: dict[str, int] = {}
    extras: set[str] = set()
    point_count = 0
    for ident, shape in sorted(store.items(), key=lambda item: item[1]["index"]):
        if shape["hidden"]:
            left_out["hidden"] += 1
            continue
        homes = layers_of.get(ident, [])
        visible_homes = [i for i in homes if layer_list[i][1]]
        if homes and not visible_homes:
            left_out["hidden layer"] += 1
            continue
        passes = ops_of.get(ident, [])
        output = [i for i in passes if op_list[i][2] and op_list[i][1] != "guide"]
        if passes and not output:
            left_out["guide or hidden operation"] += 1
            continue
        if shape["send"] == "ignore":
            left_out["send set to Ignore"] += 1
            continue
        contours = [c for n, c in enumerate(_contours(shape["elements"], tolerance))
                    if n not in shape["hidden_contours"]]
        if page_rects and contours:
            xs = [x for pts, _closed in contours for x, _y in pts]
            ys = [y for pts, _closed in contours for _x, y in pts]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            if any(x0 <= cx < x1 and y0 <= cy < y1 for x0, y0, x1, y1 in page_rects):
                left_out["extra page"] += 1
                continue
        kind = op_list[output[0]][1] if output else "shape"
        if not output:
            unassigned += 1
        elif kind != "cut":
            other_kinds[kind] = other_kinds.get(kind, 0) + 1
        layer = (layer_list[visible_homes[0]][0],) if visible_homes else ()
        if not layer:
            no_layer += 1
        text_count += shape["text"]
        tool_count += shape["send"] is not None
        extras |= shape["extras"]
        label = f"{kind} {ident}" + (f"|{shape['stroke']}" if shape["stroke"] else "")
        for points, closed in contours:
            if len(set(points)) < 2:
                degenerate += 1
                continue
            point_count += len(points)
            if point_count > MAX_POINTS:
                raise ImportError_(f"StencilCraft document flattens to more than {MAX_POINTS:,} points.")
            paths.append(CutPath(points, closed, label, shape["fill"], layer))
    if not paths:
        raise ImportError_("This StencilCraft document has no visible shapes to cut.")

    warnings = []
    skipped = [f"{n} ({reason})" for reason, n in left_out.items() if n]
    if skipped:
        warnings.append("StencilCraft shapes left out: " + ", ".join(skipped) + ".")
    if other_kinds:
        kinds = ", ".join(f"{kind} ({n})" for kind, n in sorted(other_kinds.items()))
        warnings.append(f"Shapes from StencilCraft operations other than cut are imported as cut lines: {kinds}. "
                        "Cutline cuts them with the blade like any other line; use Send by layer to give them "
                        "their own settings or leave them out.")
    if unassigned:
        warnings.append(f"{_plural(unassigned, 'shape')} belong to no StencilCraft operation; imported as cut lines.")
    if no_layer:
        warnings.append(f"{_plural(no_layer, 'shape')} belong to no StencilCraft layer; Send by layer lists them "
                        "as (no layer).")
    changed_ops = [f"{name} ({', '.join(changed)})" for name, _kind, _visible, _members, changed in op_list if changed]
    if changed_ops:
        warnings.append("StencilCraft operation settings are not imported; Cutline uses the material you choose: "
                        + "; ".join(changed_ops) + ".")
    if kerf_mm > 0:
        warnings.append(f"The StencilCraft kerf of {kerf_mm:g} mm is not applied; outlines are cut as drawn.")
    if setup.get("mirror") is True:
        warnings.append("The StencilCraft board is set to cut mirrored; Cutline imports it unmirrored. "
                        "Mirror the design before cutting heat-transfer material.")
    if setup.get("registration_marks") is True:
        warnings.append("StencilCraft's registration marks are not imported; set Cutline's own marks for Print & Cut.")
    if images:
        warnings.append(f"{_plural(len(images), 'placed image')} not imported; StencilCraft never cuts images.")
    if tool_count:
        warnings.append(f"Tool assignments from StencilCraft's send preview are not imported "
                        f"({_plural(tool_count, 'shape')}); every contour of them is imported.")
    if text_count:
        warnings.append(f"{_plural(text_count, 'text object')} imported as their outlines; the text is not editable.")
    if degenerate:
        warnings.append(f"{_plural(degenerate, 'zero-length contour')} skipped.")
    if extras:
        warnings.append("Not used for cutting, so not imported: " + ", ".join(sorted(extras)) + ".")
    note = f"StencilCraft board {width:g}x{height:g} mm; document millimetres used as-is"
    # The board is the sheet StencilCraft cuts on, so Send offers it as Document Size.
    return Imported(tuple(paths), width, height, str(path), note, warnings, page_size_mm=(width, height),
                    use_document_page=True)
