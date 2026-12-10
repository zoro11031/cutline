"""StencilCraft's native document (.stencilcraft): read into cut paths or a
Cutline design, and written back from a Cutline design.

StencilCraft (github.com/storytold/stencilcraft) saves plain JSON. The field
names, units and meaning used here come from the format's definition in
craft-libs (craft-stencilcraft-format and craft-stencilcraft-document), as
checked on 2026-12-09; docs/stencilcraft-format.md says what is read, what is
written, what is left out, and why, and records the oracle checks against
StencilCraft's own command-line tool.

The file is one JSON object. A header {"stencilcraft": {"name": "stencilcraft",
"version": 2}} shares it with the document fields. Only version 2 exists; any
other version is refused, as StencilCraft refuses it.

Every length is in millimetres on the board, origin top left, y down: the same
convention as Cutline's sheet, so nothing is scaled or flipped. Paths are
MoveTo / LineTo / QuadTo / CurveTo / ClosePath elements.

What StencilCraft sends to a cutter decides what Cutline cuts. StencilCraft's
own cutter output (its "cut" command, checked with the nightly build) holds the
visible members of its visible, non-Guide operations and nothing else: a shape
in no operation is not cut. Cutline follows that, and in addition leaves out
the operation kinds a blade should not cut (draw, engrave, perforate, punch),
saying so; score passes become Cutline's Score action.

What Cutline writes that StencilCraft has no field for (object names, a layer's
material and holder settings, the kerf's corner join) goes in one "cutline"
member, which StencilCraft ignores and drops if it saves the file again.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

from .importer import CHORD_TOLERANCE_MM, ImportError_, Imported, _cubic, _quadratic
from .template import CutPath

FORMAT_NAME = "stencilcraft"
FORMAT_VERSION = 2
EXTENSION_KEY = "cutline"      # Cutline's own member; StencilCraft ignores unknown members
EXTENSION_VERSION = 1

# Caps for untrusted input. The largest example StencilCraft ships is
# 138 KB; these leave room for real documents and stop a hostile one.
MAX_BYTES = 50 * 1024 * 1024
MAX_SHAPES = 100_000
MAX_LAYERS = 10_000
MAX_OPERATIONS = 10_000
MAX_PAGES = 100            # StencilCraft's own MAX_PAGES
MAX_GUIDES = 1000          # StencilCraft's own MAX_GUIDES
MAX_GROUPS = 100_000       # StencilCraft's own MAX_GROUPS
MAX_PATH_ELEMENTS = 1_000_000
MAX_MEMBERS = 1_000_000
MAX_POINTS = 1_000_000     # flattened points across the whole import
MAX_NAME_CHARS = 1024      # StencilCraft's MAX_NAME_BYTES, counted generously
MAX_COORD_MM = 1_000_000.0  # a kilometre: anything larger is not a design

_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
_SEND = ("tool1", "tool1-outline", "tool2", "tool2-outline", "ignore")
_KINDS = ("cut", "kiss-cut", "die-cut", "draw", "score", "engrave", "perforate",
          "print-then-cut", "punch", "guide")
# What each operation kind becomes in Cutline: a blade cut, a Score line, or not cut.
CUT_KINDS = ("cut", "kiss-cut", "die-cut", "print-then-cut")
NOT_CUT_KINDS = ("draw", "engrave", "perforate", "punch")
SHEET_KEY = "cutline-print-sheet"   # in a design's kept document: the print-and-cut margin it opened with
_DEFAULT_SETTINGS = {"power": 0, "speed_mm_per_min": 0, "passes": 1, "focus_mm": 0, "kerf_mm": 0,
                     "tabs": [], "tip": None, "deboss": False, "punch_diameter_mm": None}
_SHAPE_EXTRAS = (("material", "material names"), ("attach", "Attach groups"), ("mat", "manual mat choices"),
                 ("group", "Combine and Flatten source shapes"))
_KAPPA = 4 * (math.sqrt(2) - 1) / 3       # a quarter circle as one cubic Bézier

# StencilCraft's print-and-cut sheet, for a board whose page setup says
# "registration_marks": its print-cut command (docs/print-cut.md, and the
# nightly's own output, checked 2026-12-10) prints the board 12 mm in from
# every edge of a page 24 mm larger, a filled 6 mm square at the top-left page
# corner, and L marks with 6 mm arms and 1.5 mm lines whose outer corners are
# the top-right and bottom-left page corners. In Cutline's terms that is inset
# 0, a 6 mm square, 6 mm arms, 1.5 mm lines, Ls placed by their outer edge.
PRINT_CUT_MARGIN_MM = 12.0
PRINT_CUT_SQUARE_MM = 6.0
PRINT_CUT_ARM_MM = 6.0
PRINT_CUT_LINE_MM = 1.5
# What the nightly's print-cut actually draws for the two corner marks: its
# outlines double back, so they fill as blocks, not L's: a 4.5 mm square and a
# thin triangle at the top-right, a 4.5 x 6 mm block and a 1.5 mm square at
# the bottom-left (its SVG rendered and measured 2026-12-10). Cutline's own
# print draws the L's it describes.
PRINT_CUT_MARK_FAULT = (
    "StencilCraft's own print-cut sheet (nightly checked 2026-12-10) prints the top-right and "
    "bottom-left marks as filled blocks, not L's, so a cutter may not recognise them: print the sheet "
    "from Cutline's Export Print & Cut instead, or check the printed PDF's marks before cutting.")


def prints_marks(doc) -> bool:
    """Whether the document's page setup says it is printed with registration marks."""
    return doc.setup.get("registration_marks") is True


def print_cut_marks(board_w_mm, board_h_mm):
    """The registration marks on StencilCraft's print-and-cut sheet for this board, as
    regmarks.Marks on that sheet (the board plus the margin on every side)."""
    from . import regmarks
    margin = 2 * PRINT_CUT_MARGIN_MM
    return regmarks.marks(board_w_mm + margin, board_h_mm + margin, 0.0, PRINT_CUT_ARM_MM,
                          PRINT_CUT_LINE_MM, regmarks.THREE, square_mm=PRINT_CUT_SQUARE_MM,
                          anchor=regmarks.OUTER)


def print_cut_registration():
    """The same marks as Design's registration setting."""
    from . import editor_model, regmarks
    return editor_model.Registration(0.0, PRINT_CUT_ARM_MM, PRINT_CUT_LINE_MM, regmarks.THREE,
                                     square_mm=PRINT_CUT_SQUARE_MM, anchor=regmarks.OUTER)


def _sheet_note(doc):
    """What opening a print-and-cut document sets up, in words."""
    margin = PRINT_CUT_MARGIN_MM
    return (f"StencilCraft print-and-cut sheet: the page is the {doc.width:g} x {doc.height:g} mm board plus "
            f"{margin:g} mm on every side ({doc.width + 2 * margin:g} x {doc.height + 2 * margin:g} mm), the "
            f"artwork sits {margin:g} mm in, and registration uses StencilCraft's marks: a "
            f"{PRINT_CUT_SQUARE_MM:g} mm square at the top-left page corner and L marks with "
            f"{PRINT_CUT_ARM_MM:g} mm arms and {PRINT_CUT_LINE_MM:g} mm lines at the top-right and bottom-left "
            "page corners.")


class Damaged(ImportError_):
    """The file is JSON with a StencilCraft header, but its content is not a valid document."""


def _damaged(message):
    return Damaged(f"This StencilCraft document cannot be read: {message}.")


def _reject_constant(name):
    raise ValueError(f"{name} is not a JSON number")


def _read(path, data=None) -> object:
    if data is not None:
        raw = data[:MAX_BYTES + 1]
    else:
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


def _finite(value):
    """Whether a JSON number is a finite float. JSON allows an integer of any length,
    and one too large for a float would overflow converting it, so it is not one."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) <= sys.float_info.max


def _mm(obj, key, where, *, positive=False, minimum=None):
    value = _field(obj, key, where, float, required=True)
    if not _finite(value) or abs(value) > MAX_COORD_MM:
        raise _damaged(f"{where}: {key} is not a usable length")
    value = float(value)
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
        if not _finite(v) or abs(v) > MAX_COORD_MM:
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


def _spend(budget, count):
    """Take `count` points from what the import may still flatten (`budget`, a one-item
    list). Called as each element is flattened, so a path of curves is refused before
    it fills memory, not after."""
    budget[0] -= count
    if budget[0] < 0:
        raise ImportError_(f"StencilCraft document flattens to more than {MAX_POINTS:,} points.")


def _contours(elements, tolerance, budget=None):
    """Flattened contours as (points, closed), one per MoveTo. `budget` is what the
    import may still flatten (see _spend); MAX_POINTS when not given."""
    budget = [MAX_POINTS] if budget is None else budget
    contours, points, start, closed = [], [], None, False

    def finish():
        if points:
            contours.append((points, closed))

    for verb, pts in elements:
        if verb == "MoveTo":
            _spend(budget, 1)
            finish()
            points, start, closed = [pts[0]], pts[0], False
            continue
        if verb == "ClosePath":
            if points:
                closed = True
            continue
        if closed:
            # Drawing on after a close starts a new contour at the closed one's start.
            _spend(budget, 1)
            finish()
            points, closed = [start], False
        current = points[-1]
        if verb == "LineTo":
            added = [pts[0]]
        elif verb == "QuadTo":
            added = _quadratic(current, pts[0], pts[1], tolerance)
        else:
            added = _cubic(current, pts[0], pts[1], pts[2], tolerance)
        _spend(budget, len(added))
        points.extend(added)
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
# the document, checked
# --------------------------------------------------------------------------

@dataclasses.dataclass
class SCShape:
    id: int
    index: int
    path: list              # the raw path elements, kept for writing back
    elements: list          # the same, checked: (verb, points)
    hidden: bool
    locked: bool
    stroke: str
    fill: str
    hidden_contours: set
    send: str | None
    text: dict | None
    production: dict


@dataclasses.dataclass
class SCLayer:
    name: str
    visible: bool
    locked: bool
    members: list


@dataclasses.dataclass
class SCOperation:
    raw: dict
    id: int
    name: str
    kind: str
    visible: bool
    members: list
    settings: dict
    changed: list           # the settings that differ from StencilCraft's defaults


@dataclasses.dataclass
class Document:
    raw: dict
    width: float
    height: float
    kerf_mm: float
    kerf_apply: bool
    layers: list
    operations: list
    shapes: list            # in document order
    page_rects: list
    setup: dict
    images: list
    guides: list            # (axis "h" or "v", position mm)
    groups: list            # each a list of shape ids, nested groups flattened
    extension: dict
    notes: list             # what reading the Cutline extension found wrong
    group_ids: list = dataclasses.field(default_factory=list)   # the StencilCraft id of each of `groups`

    def layers_of(self, ident):
        return [i for i, layer in enumerate(self.layers) if ident in layer.members]

    def operations_of(self, ident):
        return [i for i, op in enumerate(self.operations) if ident in op.members]


def read(path, data=None) -> Document:
    """The document at `path` (or in `data`), every field Cutline uses checked.
    Raises ImportError_ with a calm message for anything malformed."""
    document = _read(path, data)
    _check_header(document)

    board = _field(document, "board", "the document", dict, required=True)
    width = _mm(board, "width_mm", "the board", positive=True)
    height = _mm(board, "height_mm", "the board", positive=True)
    kerf = _field(document, "kerf", "the document", dict, required=True)
    kerf_mm = _mm(kerf, "width_mm", "the kerf", minimum=0.0)
    kerf_apply = _field(kerf, "apply_to_exports", "the kerf", bool, required=True)
    layers = _field(document, "layers", "the document", list, required=True)
    operations = _field(document, "operations", "the document", list, [])
    shapes = _field(document, "shapes", "the document", list, [])
    images = _field(document, "images", "the document", list, [])
    pages = _field(document, "pages", "the document", list, [])
    setup = _field(document, "board-setup", "the document", dict, {})
    guides = _field(document, "guides", "the document", list, [])
    groups = _field(document, "groups", "the document", list, [])
    if len(shapes) > MAX_SHAPES:
        raise ImportError_(f"StencilCraft document has more than {MAX_SHAPES:,} shapes.")
    if len(layers) > MAX_LAYERS or len(operations) > MAX_OPERATIONS:
        raise ImportError_(f"StencilCraft document has more than {MAX_LAYERS:,} layers or operations.")
    if len(pages) >= MAX_PAGES or len(guides) > MAX_GUIDES or len(groups) > MAX_GROUPS:
        raise ImportError_(f"StencilCraft document has more than {MAX_PAGES} pages, {MAX_GUIDES:,} guides "
                           f"or {MAX_GROUPS:,} groups.")
    for key in ("mirror", "registration_marks"):
        _field(setup, key, "the board setup", bool, False)

    budget = [MAX_PATH_ELEMENTS]
    store, order = {}, []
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
        width_mm = production.get("stroke_width_mm")
        if width_mm is not None and (not _finite(width_mm) or not 0 <= width_mm <= 100):
            raise _damaged(f"{where}: stroke_width_mm is not a line width from 0 to 100 mm")
        store[ident] = SCShape(
            ident, index, path_value, _elements(path_value, where),
            _field(shape, "hidden", where, bool, False), _field(shape, "locked", where, bool, False),
            _colour(production, "line_color", where), _colour(production, "fill_color", where),
            set(hidden_contours), send, _field(shape, "text", where, dict, None), production)
        order.append(store[ident])

    members_budget = [MAX_MEMBERS]
    layer_list = []
    for index, layer in enumerate(layers):
        where = f"layer {index + 1}"
        if not isinstance(layer, dict):
            raise _damaged(f"{where} is not an object")
        name = _name(layer, "name", where)
        members = [m for m in dict.fromkeys(_ids(layer, f"layer {name!r}", members_budget)) if m in store]
        layer_list.append(SCLayer(name, _field(layer, "visible", f"layer {name!r}", bool, required=True),
                                  _field(layer, "locked", f"layer {name!r}", bool, False), members))

    op_list = []
    for index, op in enumerate(operations):
        where = f"operation {index + 1}"
        if not isinstance(op, dict):
            raise _damaged(f"{where} is not an object")
        ident = _field(op, "id", where, int, required=True)
        name = _name(op, "name", where)
        kind = _field(op, "kind", f"operation {name!r}", str, required=True)
        if kind not in _KINDS:
            raise _damaged(f"operation {name!r}: kind {kind[:40]!r} is not a StencilCraft operation")
        settings = _field(op, "settings", f"operation {name!r}", dict, {})
        passes = settings.get("passes", 1)
        if isinstance(passes, bool) or not isinstance(passes, int) or not 1 <= passes <= 1_000_000:
            raise _damaged(f"operation {name!r}: passes is not a whole number of at least 1")
        changed = sorted(key for key, default in _DEFAULT_SETTINGS.items()
                         if key in settings and settings[key] != default)
        members = [m for m in dict.fromkeys(_ids(op, f"operation {name!r}", members_budget)) if m in store]
        op_list.append(SCOperation(op, ident, name, kind, _field(op, "visible", f"operation {name!r}", bool, True),
                                   members, settings, changed))

    page_rects = []
    for index, page in enumerate(pages):
        where = f"page {index + 2}"
        if not isinstance(page, dict):
            raise _damaged(f"{where} is not an object")
        x, y = _mm(page, "x_mm", where), _mm(page, "y_mm", where)
        page_rects.append((x, y, x + _mm(page, "width_mm", where, positive=True),
                           y + _mm(page, "height_mm", where, positive=True)))

    guide_list = []
    for index, guide in enumerate(guides):
        where = f"guide {index + 1}"
        if not isinstance(guide, dict) or guide.get("axis") not in ("horizontal", "vertical"):
            raise _damaged(f"{where} is not a horizontal or vertical guide")
        guide_list.append(("h" if guide["axis"] == "horizontal" else "v", _mm(guide, "position_mm", where)))

    group_pairs = _groups(groups, store)
    group_list = [members for _ident, members in group_pairs]
    for index, image in enumerate(images):
        if not isinstance(image, dict):
            raise _damaged(f"image {index + 1} is not an object")
    extension, notes = _extension(document.get(EXTENSION_KEY), store)
    doc = Document(document, width, height, kerf_mm, kerf_apply, layer_list, op_list, order, page_rects,
                   setup, images, guide_list, group_list, extension, notes)
    doc.group_ids = [ident for ident, _members in group_pairs]
    return doc


def _groups(groups, store):
    """Top-level groups as lists of shape ids: StencilCraft nests groups, Cutline does not."""
    by_id, children = {}, {}
    for index, group in enumerate(groups):
        where = f"group {index + 1}"
        if not isinstance(group, dict):
            raise _damaged(f"{where} is not an object")
        ident = _field(group, "id", where, int, required=True)
        kids = _field(group, "children", where, list, required=True)
        if len(kids) > MAX_MEMBERS:
            raise ImportError_(f"StencilCraft document has a group with more than {MAX_MEMBERS:,} members.")
        parsed = []
        for child in kids:
            if not isinstance(child, dict) or len(child) != 1 or next(iter(child)) not in ("shape", "group"):
                raise _damaged(f"{where}: a member is not a shape or a group")
            (kind, value), = child.items()
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise _damaged(f"{where}: a member is not an id")
            parsed.append((kind, value))
        by_id[ident] = parsed
    for ident, parsed in by_id.items():
        for kind, value in parsed:
            if kind == "group":
                children[value] = ident
    out = []
    for ident in by_id:
        if ident in children:
            continue        # a nested group joins its outermost group
        shapes, stack, seen = [], [ident], set()
        while stack:
            current = stack.pop()
            if current in seen or len(seen) > MAX_GROUPS:
                continue
            seen.add(current)
            for kind, value in by_id.get(current, ()):
                if kind == "shape" and value in store:
                    shapes.append(value)
                elif kind == "group":
                    stack.append(value)
        if shapes:
            out.append((ident, sorted(dict.fromkeys(shapes), key=lambda i: store[i].index)))
    return out


def _extension(value, store):
    """Cutline's own member, written by Cutline: kept only where it checks out."""
    notes = []
    out = {"names": {}, "layers": {}, "kerf": {}, "cut-off": set()}
    if value is None:
        return out, notes
    if not isinstance(value, dict) or value.get("version") != EXTENSION_VERSION:
        return out, ["The file's Cutline settings are from another Cutline version and were not used."]
    names = value.get("names", {})
    if isinstance(names, dict):
        for key, name in names.items():
            if key.isdigit() and int(key) in store and isinstance(name, str) and 0 < len(name) <= 100 \
                    and "\0" not in name:
                out["names"][int(key)] = name
    layers = value.get("layers", {})
    if isinstance(layers, dict):
        out["layers"] = {name: settings for name, settings in layers.items()
                         if isinstance(name, str) and isinstance(settings, dict)}
    cut_off = value.get("cut-off-operations", [])
    if isinstance(cut_off, list):
        out["cut-off"] = {ident for ident in cut_off if _whole(ident)}
    kerf = value.get("kerf", {})
    if isinstance(kerf, dict):
        from . import kerf as kerf_mod
        try:
            _width, join, limit = kerf_mod.check(0.0, kerf.get("join", kerf_mod.DEFAULT_JOIN),
                                                 kerf.get("limit", kerf_mod.DEFAULT_LIMIT))
            out["kerf"] = {"join": join, "limit": limit}
        except ValueError as error:
            notes.append(f"The file's Cutline kerf settings were not used: {error}")
    return out, notes


# --------------------------------------------------------------------------
# what each shape becomes
# --------------------------------------------------------------------------

@dataclasses.dataclass
class Decision:
    shape: SCShape
    layer: str              # the first layer listing it ("" for none)
    send_layer: str         # the first visible layer listing it, which Send groups by
    action: str             # "Cut", "Score" or "None"
    kind: str | None        # the kind of its first operation StencilCraft sends
    holder: int | None
    out: str | None         # why Send leaves it out, or None
    contours: list          # flattened, without the contours StencilCraft hides: (points, closed)


def decide(doc: Document, tolerance=CHORD_TOLERANCE_MM):
    layers_of, ops_of = {}, {}
    for position, layer in enumerate(doc.layers):
        for ident in layer.members:
            layers_of.setdefault(ident, []).append(position)
    for position, op in enumerate(doc.operations):
        for ident in op.members:
            ops_of.setdefault(ident, []).append(position)
    out = []
    budget = [MAX_POINTS]       # every flattened point, hidden contours too: they take memory as well
    for shape in doc.shapes:
        homes = layers_of.get(shape.id, [])
        visible_homes = [i for i in homes if doc.layers[i].visible]
        output = [i for i in ops_of.get(shape.id, []) if doc.operations[i].visible
                  and doc.operations[i].kind != "guide"]
        kind = doc.operations[output[0]].kind if output else None
        action = "Cut" if kind in CUT_KINDS else "Score" if kind == "score" else "None"
        contours = [c for n, c in enumerate(_contours(shape.elements, tolerance, budget))
                    if n not in shape.hidden_contours]
        reason = None
        if shape.hidden:
            reason = "hidden"
        elif homes and not visible_homes:
            reason = "hidden layer"
        elif shape.send == "ignore":
            reason = "send set to Ignore"
        elif not ops_of.get(shape.id):
            reason = "in no operation"
        elif not output:
            reason = "only in Guide or hidden operations"
        elif kind in NOT_CUT_KINDS:
            reason = f"{kind} pass"
        elif doc.page_rects and contours:
            xs = [x for pts, _closed in contours for x, _y in pts]
            ys = [y for pts, _closed in contours for _x, y in pts]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            if any(x0 <= cx < x1 and y0 <= cy < y1 for x0, y0, x1, y1 in doc.page_rects):
                reason = "on an extra page"
        holder = {"tool1": 1, "tool1-outline": 1, "tool2": 2, "tool2-outline": 2}.get(shape.send)
        out.append(Decision(shape, doc.layers[homes[0]].name if homes else "",
                            doc.layers[visible_homes[0]].name if visible_homes else "",
                            action, kind, holder, reason, contours))
    return out


def _mirror(contours, width):
    return [(tuple((width - x, y) for x, y in pts), closed) for pts, closed in contours]


# --------------------------------------------------------------------------
# Send: the paths to cut
# --------------------------------------------------------------------------

def load(path, tolerance: float = CHORD_TOLERANCE_MM, *, kerf=None, data=None) -> Imported:
    """The document's cut paths in millimetres. `kerf` is (width mm, join, limit) to
    compensate whatever the document says; otherwise the document's kerf is applied
    only when the document says it applies to output."""
    from . import actions, kerf as kerf_mod
    doc = read(path, data)
    decisions = decide(doc, tolerance)
    join = doc.extension["kerf"].get("join", kerf_mod.DEFAULT_JOIN)
    limit = doc.extension["kerf"].get("limit", kerf_mod.DEFAULT_LIMIT)
    if kerf is not None:
        kerf_width, join, limit = kerf_mod.check(*kerf)
        kerf_reason = "as asked"
    elif doc.kerf_apply and doc.kerf_mm > 0:
        kerf_width, join, limit = kerf_mod.check(doc.kerf_mm, join, limit)
        kerf_reason = "the document says its kerf applies to output"
    else:
        kerf_width = 0.0
    mirrored = doc.setup.get("mirror") is True
    cutting = {d.send_layer for d in decisions if not d.out and d.action == "Cut"}
    paths: list[CutPath] = []
    left_out: dict[str, int] = {}
    degenerate = compensated = 0
    for d in decisions:
        if d.out:
            left_out[d.out] = left_out.get(d.out, 0) + 1
            continue
        contours = d.contours
        if d.shape.send in ("tool1-outline", "tool2-outline") and len(contours) > 1:
            # StencilCraft's outline-only tool assignment: the contours inside are not cut.
            depths = _depths([pts for pts, _closed in contours])
            contours = [c for c, depth in zip(contours, depths) if depth % 2 == 0 or not c[1]]
        if kerf_width and d.kind == "cut":
            contours = kerf_mod.compensate(contours, kerf_width, join, limit)
            compensated += 1
        if mirrored:
            contours = _mirror(contours, doc.width)
        base = d.send_layer or d.action
        scored = ("Score",) if d.action == "Score" and d.send_layer and d.send_layer in cutting else ()
        layer = (base, *scored, actions.HOLDER_SETTINGS[d.holder]) if d.holder else (base, *scored)
        label = f"{d.kind} {d.shape.id}" + (f"|{d.shape.stroke}" if d.shape.stroke else "")
        for points, closed in contours:
            if len(set(points)) < 2:
                degenerate += 1
                continue
            paths.append(CutPath(tuple(points), closed, label, d.shape.fill, layer))
    if not paths:
        raise ImportError_("This StencilCraft document has nothing StencilCraft would send to a cutter.")
    sheet = prints_marks(doc)
    if sheet:
        # The cut lands where StencilCraft prints the board: 12 mm into its sheet.
        shift = PRINT_CUT_MARGIN_MM
        paths = [dataclasses.replace(p, points=tuple((x + shift, y + shift) for x, y in p.points)) for p in paths]
    warnings = list(doc.notes)
    if sheet:
        warnings.append(_sheet_note(doc))
        warnings.append(PRINT_CUT_MARK_FAULT)
        if mirrored:
            warnings.append("The board is also set to cut mirrored; StencilCraft refuses to cut mirrored with "
                            "registration marks. Check this is what you want.")
    if left_out:
        warnings.append("StencilCraft shapes left out: " + ", ".join(f"{n} ({reason})"
                                                                     for reason, n in left_out.items()) + ".")
    passes = sorted({reason for reason in left_out if reason.endswith(" pass")})
    if passes:
        warnings.append("Draw, engrave, perforate and punch passes are not cut: StencilCraft's own cutter output "
                        "includes them, but a blade would cut them through. Open the file in Design and set "
                        "them to Cut to include them.")
    if "in no operation" in left_out:
        warnings.append("Shapes in no StencilCraft operation are not cut, as StencilCraft does not send them.")
    scores = sum(1 for d in decisions if not d.out and d.action == "Score")
    if scores:
        warnings.append(f"{_plural(scores, 'score line')} from StencilCraft score passes send in their layer's "
                        "Score group; give that group a scoring tool or leave it out.")
    other = sorted({d.kind for d in decisions if not d.out and d.kind in CUT_KINDS and d.kind != "cut"})
    if other:
        warnings.append(f"StencilCraft {', '.join(other)} passes are cut like cut passes; set the depth for them.")
    if compensated:
        warnings.append(f"Kerf compensation applied ({kerf_reason}): {kerf_width:g} mm, {join} joins"
                        + (f", corner limit {limit:g}" if join == "miter" else "")
                        + f"; {_plural(compensated, 'cut shape')} moved {kerf_width / 2:g} mm.")
    elif doc.kerf_mm > 0 and kerf is not None and not kerf_width:
        warnings.append(f"The StencilCraft kerf of {doc.kerf_mm:g} mm is not applied: a kerf of 0 was asked for.")
    elif doc.kerf_mm > 0 and kerf is None:
        warnings.append(f"The StencilCraft kerf of {doc.kerf_mm:g} mm is not applied: the document does not "
                        "say it applies to output. Use --apply-kerf to apply it.")
    if mirrored:
        warnings.append("Mirrored left to right, as the StencilCraft board is set to cut mirrored.")
    warnings.extend(_unused(doc, decisions))
    hidden = sum(_hidden_count(d.shape) for d in decisions if not d.out)
    if hidden:
        warnings.append(f"{_plural(hidden, 'contour')} StencilCraft hides (hidden_contours) left out.")
    if degenerate:
        warnings.append(f"{_plural(degenerate, 'zero-length contour')} skipped.")
    note = f"StencilCraft board {doc.width:g}x{doc.height:g} mm; document millimetres used as-is"
    if sheet:
        # The printed sheet is what goes on the mat, so it is the page; its marks are
        # the ones the cutter must find.
        marks = print_cut_marks(doc.width, doc.height)
        note += f", {PRINT_CUT_MARGIN_MM:g} mm in on the {marks.sheet_w_mm:g}x{marks.sheet_h_mm:g} mm print-and-cut sheet"
        return Imported(tuple(paths), marks.sheet_w_mm, marks.sheet_h_mm, str(path), note, warnings,
                        page_size_mm=(marks.sheet_w_mm, marks.sheet_h_mm), use_document_page=True,
                        sheet_marks=marks)
    # The board is the sheet StencilCraft cuts on, so Send offers it as Document Size.
    return Imported(tuple(paths), doc.width, doc.height, str(path), note, warnings,
                    page_size_mm=(doc.width, doc.height), use_document_page=True)


def _unused(doc, decisions):
    """What the document holds that changes a cut but Send does not carry."""
    out = []
    changed = [f"{op.name} ({', '.join(op.changed)})" for op in doc.operations if op.changed]
    if changed:
        out.append("StencilCraft operation settings are not used for cutting; Cutline uses the material you "
                   "choose (power, speed and focus are laser numbers): " + "; ".join(changed) + ".")
    if doc.images:
        out.append(f"{_plural(len(doc.images), 'placed image')} not imported; StencilCraft never cuts images.")
    outline = sum(1 for d in decisions if not d.out and d.shape.send in ("tool1-outline", "tool2-outline"))
    if outline:
        out.append(f"{_plural(outline, 'shape')} set to cut only their outer outline in StencilCraft: "
                   "the contours inside them are not cut, as StencilCraft does.")
    texts = sum(1 for d in decisions if not d.out and d.shape.text is not None)
    if texts:
        out.append(f"{_plural(texts, 'text object')} imported as their outlines.")
    extras = sorted({label for d in decisions if not d.out for key, label in _SHAPE_EXTRAS
                     if d.shape.production.get(key) is not None})
    if extras:
        out.append("Not used for cutting, so not imported: " + ", ".join(extras) + ".")
    return out


def _hidden_count(shape):
    """How many of the shape's contours its hidden_contours removes: the contours are
    numbered as _contours splits them (a MoveTo, or drawing on after a ClosePath,
    starts one), without flattening any curve."""
    if not shape.hidden_contours:
        return 0
    count, closed = 0, False
    for verb, _pts in shape.elements:
        if verb == "MoveTo":
            count, closed = count + 1, False
        elif verb == "ClosePath":
            closed = True
        elif closed:
            count, closed = count + 1, False
    return sum(1 for n in shape.hidden_contours if n < count)


# --------------------------------------------------------------------------
# Design: a Cutline project from a document
# --------------------------------------------------------------------------

def _subpaths(elements):
    """The path split where _contours splits it, each a list of (verb, points): at each
    MoveTo, and where drawing goes on after a ClosePath, which starts a new subpath at
    the closed one's start. So the n-th subpath is the n-th contour."""
    out, start, closed = [], None, False
    for verb, pts in elements:
        if verb == "MoveTo" or not out:
            out.append([])
            start, closed = (pts[0] if pts else None), False
        elif verb == "ClosePath":
            closed = True
        elif closed:
            out.append([("MoveTo", (start,))])
            closed = False
        out[-1].append((verb, pts))
    return out


def _fingerprint(shape):
    """What a Cutline object's geometry is, as a short digest: an object whose digest
    still matches what was imported has not been reshaped, so the document's own path
    for it (its exact curves, hidden contours and text) can be written back."""
    data = json.dumps([shape.kind, shape.x, shape.y, shape.width, shape.height, shape.radius, shape.rotation,
                       shape.flip_x, shape.flip_y, shape.points, shape.handles, shape.contours, shape.closed])
    return hashlib.sha256(data.encode()).hexdigest()[:24]


def _path_shape(sub, editor_model):
    """One subpath as an editable Path: lines stay corners, curves keep their handles
    (a quadratic becomes the identical cubic)."""
    anchors, handles = [sub[0][1][0]], [[None, None]]
    closed = False
    for verb, pts in sub[1:]:
        if verb == "ClosePath":
            closed = True
            break
        start = anchors[-1]
        if verb == "LineTo":
            anchors.append(pts[0])
            handles.append([None, None])
        elif verb == "QuadTo":
            control, end = pts
            handles[-1][1] = (start[0] + 2 / 3 * (control[0] - start[0]), start[1] + 2 / 3 * (control[1] - start[1]))
            anchors.append(end)
            handles.append([(end[0] + 2 / 3 * (control[0] - end[0]), end[1] + 2 / 3 * (control[1] - end[1])), None])
        else:
            first, second, end = pts
            handles[-1][1] = first
            anchors.append(end)
            handles.append([second, None])
    if closed and len(anchors) > 1 and math.dist(anchors[0], anchors[-1]) < 1e-9:
        # Drawn back to its start: the closing segment is the last one drawn.
        handles[0][0] = handles[-1][0]
        anchors.pop()
        handles.pop()
    if len(set(anchors)) < 2:
        return None
    xs, ys = [p[0] for p in anchors], [p[1] for p in anchors]
    x, y = min(xs), min(ys)
    w, h = max(xs) - x, max(ys) - y
    if not all(editor_model._number(v) for v in (x, y, w, h)):
        raise ValueError("A StencilCraft shape lies outside Design's 1,000 mm workspace.")
    curved = any(a or b for a, b in handles)
    if curved and not (w and h):
        # Anchors on one horizontal or vertical line: a box of no height (or width) scales
        # every handle onto that line, so Design would cut the line. Kept flattened.
        return "flatten"
    frame = lambda p: ((p[0] - x) / (w or 1), (p[1] - y) / (h or 1))  # noqa: E731
    points = tuple(frame(p) for p in anchors)
    normalized = ()
    if curved:
        normalized = tuple(() if not (a or b) else (frame(a or anchor), frame(b or anchor), False)
                           for anchor, (a, b) in zip(anchors, handles))
        if any(not all(editor_model._number(v, -10, 11) for p in entry[:2] for v in p) for entry in normalized if entry):
            # Handles far outside the anchors' box: Design cannot store them, so the curve is kept flattened.
            return "flatten"
    return editor_model.Shape("Path", x, y, w, h, points=points, closed=closed, handles=normalized)


def _one_path(sub, contour, editor_model):
    """One subpath as an object: its curves where Design can keep them, else its flattened contour."""
    made = _path_shape(sub, editor_model)
    return editor_model.shape_from_path(CutPath(tuple(contour[0]), contour[1])) if made == "flatten" else made


TEXT_TOLERANCE_MM = 0.1    # Cutline's own outline of a text must land this close to StencilCraft's
_STYLES = {"regular": (False, False), "book": (False, False), "normal": (False, False), "roman": (False, False),
           "medium": (False, False), "bold": (True, False), "italic": (False, True), "oblique": (False, True),
           "bold italic": (True, True), "bold oblique": (True, True)}


def _depths(rings):
    """How many of the other rings each ring lies inside: odd is a hole."""
    from .kerf import _box, _could_hold, _inside, _reach
    boxes = [_box(ring) if ring else None for ring in rings]
    reaches = [_reach(ring) if len(ring) >= 3 else None for ring in rings]
    return [sum(1 for j, other in enumerate(rings) if j != i and len(other) >= 3
                and (boxes[i] is None or _could_hold(reaches[j], boxes[i])) and all(_inside(p, other) for p in ring))
            for i, ring in enumerate(rings)]


def _gap(a, b):
    """Largest distance from a vertex of either set of rings to the other's outline."""
    def segment(p, s, e):
        dx, dy = e[0] - s[0], e[1] - s[1]
        length = dx * dx + dy * dy
        t = 0 if length == 0 else max(0, min(1, ((p[0] - s[0]) * dx + (p[1] - s[1]) * dy) / length))
        return math.hypot(p[0] - s[0] - t * dx, p[1] - s[1] - t * dy)

    def directed(points, rings):
        segments = [(r[i], r[(i + 1) % len(r)]) for r in rings for i in range(len(r))]
        cell = 2.0
        grid = {}
        for k, (s, e) in enumerate(segments):
            for gx in range(int(min(s[0], e[0]) // cell) - 1, int(max(s[0], e[0]) // cell) + 2):
                for gy in range(int(min(s[1], e[1]) // cell) - 1, int(max(s[1], e[1]) // cell) + 2):
                    grid.setdefault((gx, gy), []).append(k)
        worst = 0.0
        for p in points:
            near = grid.get((int(p[0] // cell), int(p[1] // cell)))
            worst = max(worst, min(segment(p, *segments[k]) for k in near) if near
                        else min(segment(p, s, e) for s, e in segments))
        return worst
    return max(directed([p for r in a for p in r], b), directed([p for r in b for p in r], a))


def _text_spec(text):
    """StencilCraft's live text as Cutline's TextSpec, or (None, why not)."""
    from . import editor_model
    unsupported = [name for name, bad in (
        ("text on a curve or path", text.get("flow") not in (None, {"kind": "straight"})),
        ("letter nudges", bool(text.get("letters"))), ("vertical text", text.get("vertical") is True),
        ("underline", text.get("underline") is True), ("weld", text.get("weld") is True),
        ("kerning off", text.get("kerning") is False),
        ("a turn or scale since layout", text.get("transform") not in (None, [1, 0, 0, 1, 0, 0])),
        ("justified lines", text.get("alignment", "left") not in ("left", "centre", "center", "right"))) if bad]
    if unsupported:
        return None, "it uses " + ", ".join(unsupported) + ", which Cutline's text does not do"
    if not isinstance(text.get("text"), str):
        return None, "its text is not a string"
    font = text.get("font") if isinstance(text.get("font"), dict) else {}
    style = str(font.get("style", "Regular")).strip().lower()
    if style not in _STYLES or not isinstance(font.get("family"), str):
        return None, f"its font style {font.get('style')!r} has no Cutline equivalent"
    size, spacing, lines = text.get("size"), text.get("letter_spacing", 0), text.get("line_spacing", 100)
    wrap = text.get("wrap_width_mm") or 0
    if not all(_finite(v) for v in (size, spacing, lines, wrap)):
        return None, "its size or spacing is not a number"
    bold, italic = _STYLES[style]
    spec = editor_model.TextSpec(text["text"], font["family"], size * 25.4 / 72, bold, italic,
                                 {"centre": "center"}.get(text.get("alignment", "left"), text.get("alignment", "left")),
                                 char_spacing=100 + spacing, line_spacing=lines, wrap_mm=wrap)
    if not editor_model.valid_text(spec):
        return None, "its size or spacing is outside what Cutline's text allows"
    return spec, ""


def _text_shape(shape, rings):
    """An editable Cutline text in the outline's place, or (None, why not): only when
    Cutline's own outline of the same text lands on StencilCraft's within TEXT_TOLERANCE_MM."""
    from . import design_text
    spec, why = _text_spec(shape.text)
    if spec is None:
        return None, why
    stored = [tuple(r) for r in rings if len(set(r)) >= 3]
    if not stored:
        return None, "it has no outline"
    try:
        rendered = design_text._flattened(spec)
        made = design_text.shape(spec, 0, 0)
    except ValueError as error:
        return None, str(error)
    sx, sy = min(x for r in stored for x, _ in r), min(y for r in stored for _, y in r)
    rx, ry = min(x for r in rendered for x, _ in r), min(y for r in rendered for _, y in r)
    moved = [tuple((x - rx + sx, y - ry + sy) for x, y in r) for r in rendered]
    off = _gap(stored, moved)
    if off > TEXT_TOLERANCE_MM:
        return None, f"Cutline's outline of it is {off:.2f} mm off StencilCraft's (more than {TEXT_TOLERANCE_MM:g} mm)"
    return dataclasses.replace(made, x=sx, y=sy), ""


def _image_shapes(doc, notes, offset=0.0):
    """Placed images as Cutline placed images (never cut), and the ones Cutline cannot show."""
    from . import editor_model, sticker_assets
    shapes, failed = [], []
    for image in doc.images:
        label = image.get("name") if isinstance(image.get("name"), str) and image.get("name").strip() else "an image"
        try:
            frame = [image.get(k) for k in ("x_mm", "y_mm", "width_mm", "height_mm")]
            if not all(_finite(v) for v in frame) or frame[2] <= 0 or frame[3] <= 0:
                raise ValueError("its place or size is not usable")
            if not all(editor_model._number(v) for v in frame):
                raise ValueError("it lies outside Design's 1,000 mm workspace")
            if not isinstance(image.get("png_base64"), str):
                raise ValueError("it has no pixels")
            sticker = sticker_assets.Sticker(image["png_base64"], label[:255])
            # Decoded within sticker_assets' bounds: one PNG frame, at most 3,200 px a side.
            sticker.validate()
        except ValueError as error:
            failed.append(image)
            notes.append(f"Image {label[:60]!r} is not shown: {error}. It is kept for saving back to StencilCraft.")
            continue
        shape = editor_model.Shape("Sticker", *map(float, frame), sticker=sticker, action="None")
        if offset:
            shape = dataclasses.replace(shape, x=shape.x + offset, y=shape.y + offset)
        kept = {"image": {k: v for k, v in image.items() if k != "png_base64"}, "fp": [_fingerprint(shape)]}
        shapes.append(dataclasses.replace(shape, extra=json.dumps(kept, separators=(",", ":"))))
    return shapes, failed


def _layers_cut_off(doc, decisions):
    """The decisions, with the shapes of a layer Cutline wrote with its Cut off given back
    the action they had. document() writes such a layer's operations hidden, which
    StencilCraft does not send; Cutline's own member says the layer's Cut is off and
    which operations it hid for that, and the shape's first such operation says what it
    was. A hidden operation Cutline did not hide (StencilCraft's own) restores nothing."""
    off = {name for name, settings in doc.extension["layers"].items() if settings.get("cut") is False}
    hid = doc.extension["cut-off"]
    if not off or not hid:
        return decisions
    out = []
    for d in decisions:
        if d.kind is None and d.layer in off:
            kind = next((doc.operations[i].kind for i in doc.operations_of(d.shape.id)
                         if doc.operations[i].id in hid and not doc.operations[i].visible
                         and doc.operations[i].kind != "guide"), None)
            if kind is not None:
                action = "Cut" if kind in CUT_KINDS else "Score" if kind == "score" else "None"
                d = dataclasses.replace(d, kind=kind, action=action)
        out.append(d)
    return out


def to_project(path, data=None, *, print_sheet=True, board_at=0.0):
    """The document as a Cutline design, and a note of what was mapped or kept aside.

    Every shape comes in, so nothing is lost when the design is saved back:
    curves stay curves where an object has one contour; objects with several
    contours become compound paths (their exact curves are kept aside and
    written back if they are not reshaped); passes StencilCraft would not send,
    or that a blade should not cut, come in as None (not cut). Placed images
    become placed images, and live text editable text where Cutline draws it the
    same.

    A document set up for print and cut opens on StencilCraft's printed sheet: the
    page is the board plus PRINT_CUT_MARGIN_MM on every side, every object sits that
    far in, and the registration is StencilCraft's marks. `print_sheet=False` (Import
    into an open design) keeps board coordinates and leaves page and marks alone;
    `board_at` is where the open design's board starts on its page (the margin of a
    design itself opened on a print-and-cut sheet), and the objects move that far in."""
    from . import editor_model, kerf as kerf_mod, regmarks
    doc = read(path, data)
    offset = PRINT_CUT_MARGIN_MM if print_sheet and prints_marks(doc) else 0.0
    move = offset or board_at      # where the board's origin is on the page
    if not all(1 <= v + 2 * offset <= editor_model.SHAPE_LIMIT for v in (doc.width, doc.height)):
        raise ValueError("Design supports page dimensions from 1 to 1,000 mm.")
    decisions = _layers_cut_off(doc, decide(doc))
    notes = list(doc.notes)
    if offset:
        marks = print_cut_marks(doc.width, doc.height)
        notes += [_sheet_note(doc), regmarks.untested_warning(marks), PRINT_CUT_MARK_FAULT]
    elif prints_marks(doc):
        notes.append("This document is set up for print and cut. Import keeps this design's page and registration "
                     "marks, and the objects keep their board positions; open the document instead to register "
                     "against StencilCraft's marks.")
    group_of = {ident: number for number, members in enumerate(doc.groups, 1) for ident in members}
    next_group = len(doc.groups) + 1
    layer_names = _layer_names(doc, notes)
    shapes, failed_images = _image_shapes(doc, notes, move)
    flattened = skipped = open_split = apart = outline = wide = texts = 0
    text_notes = []
    for d in decisions:
        s = d.shape
        visible_subs = [sub for n, sub in enumerate(_subpaths(s.elements)) if n not in s.hidden_contours]
        usable = [n for n, (pts, closed) in enumerate(d.contours) if len(set(pts)) >= (3 if closed else 2)]
        subs, contours = [visible_subs[n] for n in usable], [d.contours[n] for n in usable]
        made, roles = [], []
        if s.text is not None and contours and all(closed for _pts, closed in contours):
            text_shape, why = _text_shape(s, [pts for pts, _closed in contours])
            if text_shape is not None:
                made, roles = [text_shape], ["all"]
                texts += 1
            else:
                value = s.text.get("text") if isinstance(s.text.get("text"), str) else ""
                text_notes.append(f"text {value[:30]!r} stays an outline: {why}")
        if made:
            pass
        elif s.send in ("tool1-outline", "tool2-outline") and len(contours) > 1:
            # Outline only: the holder cuts the outer outline; the closed contours inside are not
            # cut, and open contours are, as Send (load) decides it: depths over every contour.
            every = _depths([pts for pts, _closed in d.contours])
            depths = [every[n] for n in usable]
            for role, keep in (("outer", lambda depth: depth % 2 == 0), ("inner", lambda depth: depth % 2 == 1)):
                rings = [pts for (pts, closed), depth in zip(contours, depths) if closed and keep(depth)]
                if rings:
                    made.append(editor_model.compound_shape(tuple(rings)))
                    roles.append(role)
            for n, (sub, contour) in enumerate(zip(subs, contours)):
                if not contour[1]:
                    made.append(_one_path(sub, contour, editor_model))
                    roles.append(f"contour {n}")
            outline += 1
            flattened += 1
        elif len(subs) == 1:
            made = [_path_shape(subs[0], editor_model)]
            if made[0] == "flatten":
                pts, closed = contours[0]
                made = [editor_model.shape_from_path(CutPath(tuple(pts), closed))]
                flattened += 1
            roles = ["all"]
        elif subs:
            if all(closed for _pts, closed in contours):
                try:
                    made = [editor_model.compound_shape(tuple(pts for pts, _closed in contours))]
                except ValueError:
                    made = []
                flattened += 1
                roles = ["all"]
            else:
                # Mixed: the closed contours stay one object, so a hole stays a hole when Send
                # moves it by the kerf (it compensates each object on its own); each open
                # contour is a path of its own.
                rings = tuple(pts for pts, closed in contours if closed)
                try:
                    compound = editor_model.compound_shape(rings) if len(rings) > 1 else None
                except ValueError:
                    compound = None
                    apart += 1
                for n, (sub, contour) in enumerate(zip(subs, contours)):
                    if contour[1] and compound is not None:
                        if "closed" not in roles:
                            made.append(compound)
                            roles.append("closed")
                            flattened += 1
                        continue
                    made.append(_one_path(sub, contour, editor_model))
                    roles.append(f"contour {n}")
                open_split += 1
        kept_made = [(m, r) for m, r in zip(made, roles) if m is not None]
        if not kept_made:
            skipped += 1
            continue
        made, roles = [m for m, _r in kept_made], [r for _m, r in kept_made]
        production = s.production
        stroke_width = production.get("stroke_width_mm") or 0.0
        if stroke_width > 5:
            wide += 1
        group = group_of.get(s.id)
        if group is None and len(made) > 1:
            group, next_group = next_group, next_group + 1
        gradient, fill, pattern = (), s.fill, ()
        if isinstance(production.get("fill_gradient"), dict):
            g = production["fill_gradient"]
            if all(isinstance(g.get(k), str) and _COLOUR.fullmatch(g[k]) for k in ("from", "to")) \
                    and _finite(g.get("angle_deg", 0)):
                fill = g["from"].lower()
                # StencilCraft's 90° runs bottom to top; Cutline's runs top to bottom.
                angle = (-float(g.get("angle_deg", 0)) + 180) % 360 - 180
                gradient = (g["to"].lower(), angle)
        if isinstance(production.get("fill_pattern"), dict):
            p = production["fill_pattern"]
            candidate = (p.get("png_base64"), p.get("tile_mm"))
            if not p.get("angle_deg") and editor_model.valid_pattern(candidate):
                pattern = (candidate[0], float(candidate[1]))
        built = []
        for m, role in zip(made, roles):
            inner = role == "inner"
            m = dataclasses.replace(
                m, visible=not s.hidden, locked=s.locked, stroke=s.stroke, fill=fill,
                line_width_mm=min(float(stroke_width), 5.0), action="None" if inner else d.action,
                holder=None if inner else d.holder, layer=layer_names.get(d.layer, ""), group=group,
                gradient=gradient, pattern=pattern, name=doc.extension["names"].get(s.id, ""))
            if move:
                m = dataclasses.replace(m, x=m.x + move, y=m.y + move)
            built.append(m)
        kept = {"id": s.id, "fp": [_fingerprint(m) for m in built], "path": s.path}
        if d.kind:
            kept["kind"] = d.kind
        if s.text is not None:
            kept["text"] = s.text
        leftover = {k: v for k, v in production.items()
                    if k not in ("line_color", "fill_color") or (k == "fill_color" and v != fill)}
        if leftover:
            kept["production"] = leftover
        others = [doc.layers[i].name for i in doc.layers_of(s.id)][1:]
        if others:
            kept["layers"] = others
        shapes.extend(dataclasses.replace(m, extra=json.dumps(dict(kept, part=n), separators=(",", ":")))
                      for n, m in enumerate(built))
    kept_doc = {key: doc.raw[key] for key in ("operations", "board-setup", "pages", "meta", "grid", "snap", "groups")
                if key in doc.raw}
    if failed_images:
        kept_doc["images"] = failed_images
    if doc.groups:
        kept_doc["group-ids"] = doc.group_ids
    if offset:
        # Read back by document(): the board is the page less this margin on every side.
        kept_doc[SHEET_KEY] = offset
    kerf = editor_model.Kerf(doc.kerf_mm, doc.kerf_apply, doc.extension["kerf"].get("join", kerf_mod.DEFAULT_JOIN),
                             doc.extension["kerf"].get("limit", kerf_mod.DEFAULT_LIMIT)) \
        if doc.kerf_mm > 0 or doc.kerf_apply or doc.extension["kerf"] else None
    if kerf is not None and (problem := kerf.problem()):
        # A design must hold only a kerf Cutline can use, or it could not be saved and opened
        # again; the document's own is kept and written back unless the design sets one.
        notes.append(f"The StencilCraft kerf of {doc.kerf_mm:g} mm is not used: {problem} It is kept for saving "
                     "back to StencilCraft.")
        kept_doc["kerf"] = doc.raw["kerf"]
        kerf = None
    project = editor_model.Project(
        doc.width + 2 * offset, doc.height + 2 * offset, tuple(shapes),
        print_cut_registration() if offset else None,
        guides=tuple((axis, position + move) for axis, position in doc.guides),
        layers=_project_layers(doc, layer_names, decisions, notes),
        kerf=kerf,
        extra=json.dumps(kept_doc, separators=(",", ":")))
    if any(len(text) > editor_model.MAX_EXTRA_CHARS for text in (project.extra, *(s.extra for s in shapes))):
        notes.append(f"The StencilCraft data this design keeps is larger than the "
                     f"{editor_model.MAX_EXTRA_CHARS // (1024 * 1024)} MiB a Cutline project holds: it can be "
                     "saved as a .stencilcraft document, not as a Cutline project.")
    actions = {}
    for d in decisions:
        if d.kind and d.action == "None":
            actions[d.kind] = actions.get(d.kind, 0) + 1
    if actions:
        notes.append("Not cut (action None): " + ", ".join(f"{_plural(n, kind + ' shape')}" for kind, n in
                                                           sorted(actions.items()))
                     + ". Set them to Cut to include them.")
    unassigned = sum(1 for d in decisions if not d.kind)
    if unassigned:
        notes.append(f"{_plural(unassigned, 'shape')} StencilCraft would not send (no visible operation, or "
                     "Guide only) came in as None (not cut); their Guide and hidden operations are kept for "
                     "saving back to StencilCraft.")
    hidden = sum(_hidden_count(d.shape) for d in decisions)
    if hidden:
        notes.append(f"{_plural(hidden, 'contour')} StencilCraft hides (hidden_contours) left out of Design; "
                     "written back to StencilCraft unless reshaped.")
    if sum(1 for d in decisions if d.action == "Score"):
        notes.append("Score passes came in as Score lines.")
    if flattened:
        notes.append(f"{_plural(flattened, 'shape')} with several contours became compound paths with flattened "
                     "curves; their exact curves are written back to StencilCraft unless they are reshaped.")
    if open_split:
        notes.append(f"{_plural(open_split, 'shape')} with several contours, some of them open, became grouped paths.")
    if apart:
        notes.append(f"{_plural(apart, 'shape')} with open contours and closed ones under 0.1 mm across, too small "
                     "for one compound path, came in with each closed contour a path of its own: a kerf moves a "
                     "hole among them out, as if it were solid, where cutline cut --from moves it in.")
    if skipped:
        notes.append(f"{_plural(skipped, 'shape')} with no length or area left out.")
    if outline:
        notes.append(f"{_plural(outline, 'shape')} set to cut only their outer outline in StencilCraft came in as "
                     "the outline, cut with its tool holder, grouped with the contours inside it, set not to cut.")
    if wide:
        notes.append(f"{_plural(wide, 'line width')} over 5 mm shown at 5 mm; the width is kept for StencilCraft.")
    if project.kerf is not None:
        notes.append(f"StencilCraft {project.kerf.describe()}, "
                     + ("applied to cut geometry when sent." if project.kerf.apply and project.kerf.width_mm
                        else "not applied (the document does not say it applies to output)."))
    if doc.setup.get("mirror") is True:
        notes.append("The StencilCraft board is set to cut mirrored; Design shows it unmirrored and the setting "
                     "is kept for StencilCraft.")
    if texts:
        notes.append(f"{_plural(texts, 'text object')} came in as editable text: Cutline's own outline of each "
                     f"lands within {TEXT_TOLERANCE_MM:g} mm of StencilCraft's.")
    for line in text_notes:
        notes.append(line[0].upper() + line[1:] + "; the text is kept for StencilCraft.")
    images = len(doc.images) - len(failed_images)
    if images:
        notes.append(f"{_plural(images, 'placed image')} came in as placed (printed, never cut) images.")
    kept = [label for key, label in (("pages", "extra pages"), ("meta", "title and notes"),
                                     ("board-setup", "board setup")) if doc.raw.get(key)]
    if kept:
        notes.append("Kept for saving back to StencilCraft, not shown in Design: " + ", ".join(kept) + ".")
    changed = [op.name for op in doc.operations if set(op.changed) - {"passes"}]
    if changed:
        notes.append("Laser settings (power, speed, focus and the rest) are kept for StencilCraft and never used "
                     "for cutting: " + ", ".join(changed) + ".")
    return project, "\n".join(notes)


def layer_project(path, data=None):
    """The document's board and layers as a Cutline project with no objects: what a
    .2mf needs to send a StencilCraft design by layer with each layer's settings."""
    from . import editor_model
    doc = read(path, data)
    notes = []
    names = _layer_names(doc, notes)
    return editor_model.Project(doc.width, doc.height, (), layers=_project_layers(doc, names, decide(doc), notes))


def view_settings(project):
    """The grid and snap settings a design opened from StencilCraft carries, in Cutline's
    terms: spacing (0.5 to 100 mm), divisions (1 to 10), style, shown; snap to grid,
    smart snapping. Empty for a design that carries none."""
    try:
        kept = json.loads(project.extra) if project.extra else {}
    except ValueError:
        return {}
    out = {}
    grid = kept.get("grid") if isinstance(kept, dict) else None
    if isinstance(grid, dict):
        spacing = grid.get("spacing_mm")
        divisions = grid.get("subdivisions")
        if _finite(spacing):
            out["spacing"] = min(100.0, max(0.5, float(spacing)))
        if isinstance(divisions, int) and not isinstance(divisions, bool):
            out["divisions"] = min(10, max(1, divisions))
        out["style"] = "isometric" if grid.get("isometric") is True else "square"
        out["shown"] = grid.get("visible") is True
    snap = kept.get("snap") if isinstance(kept, dict) else None
    if isinstance(snap, dict):
        out["snap"] = snap.get("grid") is True
        out["smart"] = snap.get("objects", True) is not False
    return out


def with_view(project, *, spacing, divisions, style, shown, snap, smart):
    """The design with Design's grid and snap settings in what it writes to StencilCraft.
    StencilCraft's own snap settings Cutline has no control for stay as they were."""
    try:
        kept = json.loads(project.extra) if project.extra else {}
    except ValueError:
        kept = {}
    if not isinstance(kept, dict):
        kept = {}
    grid = dict(kept.get("grid") or {}) if isinstance(kept.get("grid"), dict) else {}
    grid.update(spacing_mm=float(spacing), subdivisions=int(divisions), visible=bool(shown))
    if style == "isometric":
        grid["isometric"] = True
    else:
        grid.pop("isometric", None)
    snap_settings = dict(kept.get("snap") or {}) if isinstance(kept.get("snap"), dict) else {}
    snap_settings.update(grid=bool(snap), objects=bool(smart))
    kept.update(grid=grid, snap=snap_settings)
    return dataclasses.replace(project, extra=json.dumps(kept, separators=(",", ":")))


def _layer_names(doc, notes):
    """Each StencilCraft layer name as a valid, unique Cutline layer name."""
    out, used = {}, set()
    for layer in doc.layers:
        if layer.name in out:
            continue
        name = layer.name.replace("\0", "").strip()[:100] or "Layer"
        base, number = name, 2
        while name in used:
            name = f"{base[:90]} ({number})"
            number += 1
        if name != layer.name:
            notes.append(f"Layer {layer.name[:40]!r} is called {name!r} here.")
        used.add(name)
        out[layer.name] = name
    return out


def _override_pairs(value):
    """A layer's overrides from Cutline's member as (setting name, value) pairs, or None
    when they are not a list of such pairs (a hostile file can hold anything there).
    Entries that are not lists are skipped, as before."""
    if not isinstance(value, (list, tuple)):
        return None
    pairs = tuple(tuple(pair) for pair in value if isinstance(pair, (list, tuple)))
    return pairs if all(len(pair) == 2 and isinstance(pair[0], str) for pair in pairs) else None


def _project_layers(doc, names, decisions, notes):
    from . import editor_model, graphtec
    out = []
    by_layer = {}
    for d in decisions:
        if d.kind and d.layer:
            by_layer.setdefault(d.layer, set()).update(op.settings.get("passes", 1) for op in doc.operations
                                                       if d.shape.id in op.members and op.visible
                                                       and op.kind != "guide")
    seen = set()
    for layer in doc.layers:
        if layer.name in seen:
            continue
        seen.add(layer.name)
        settings = doc.extension["layers"].get(layer.name, {})
        overrides = ()
        passes = by_layer.get(layer.name, set())
        if len(passes) == 1 and (p := next(iter(passes))) != 1:
            if 1 <= p <= graphtec.MAX_PASSES:
                overrides = (("passes", p),)
                notes.append(f"Layer {names[layer.name]!r} cuts {p} passes, from its StencilCraft operation.")
            else:
                notes.append(f"Layer {names[layer.name]!r}: StencilCraft's {p} passes is beyond Cutline's "
                             f"{graphtec.MAX_PASSES}; not used.")
        pairs = _override_pairs(settings.get("overrides", overrides))
        candidate = None if pairs is None else editor_model.Layer(
            names[layer.name], visible=layer.visible, locked=layer.locked,
            cut=settings.get("cut", True), material=settings.get("material", ""), holder=settings.get("holder"),
            overrides=pairs, color=settings.get("color", ""))
        if candidate is None or editor_model.layer_problem(candidate):
            notes.append(f"The file's Cutline settings for layer {names[layer.name]!r} were not valid and not used.")
            candidate = editor_model.Layer(names[layer.name], visible=layer.visible, locked=layer.locked,
                                           overrides=overrides)
        out.append(candidate)
    return tuple(out)


# --------------------------------------------------------------------------
# writing a document
# --------------------------------------------------------------------------

def _placer(shape):
    """A point in the object's own frame to the page, with its rotation and flips:
    an affine map, so it carries Bézier control points exactly."""
    if not (shape.rotation or shape.flip_x or shape.flip_y):
        return lambda p: (float(p[0]), float(p[1]))
    cx, cy = shape.x + shape.width / 2, shape.y + shape.height / 2
    r = math.radians(shape.rotation)
    c, s = math.cos(r), math.sin(r)
    fx, fy = (-1 if shape.flip_x else 1), (-1 if shape.flip_y else 1)
    return lambda p: (cx + c * fx * (p[0] - cx) - s * fy * (p[1] - cy), cy + s * fx * (p[0] - cx) + c * fy * (p[1] - cy))


def _pt(p):
    return {"x": round(p[0], 9) + 0.0, "y": round(p[1], 9) + 0.0}


def _polyline(points, closed, place):
    out = [{"MoveTo": _pt(place(points[0]))}] + [{"LineTo": _pt(place(p))} for p in points[1:]]
    return out + (["ClosePath"] if closed else [])


def _arc_corners(x, y, w, h, r):
    """A rounded rectangle as lines and quarter-circle cubics, clockwise from the top edge."""
    k = r * _KAPPA
    x2, y2 = x + w, y + h
    return [("M", (x + r, y)), ("L", (x2 - r, y)), ("C", (x2 - r + k, y), (x2, y + r - k), (x2, y + r)),
            ("L", (x2, y2 - r)), ("C", (x2, y2 - r + k), (x2 - r + k, y2), (x2 - r, y2)),
            ("L", (x + r, y2)), ("C", (x + r - k, y2), (x, y2 - r + k), (x, y2 - r)),
            ("L", (x, y + r)), ("C", (x, y + r - k), (x + r - k, y), (x + r, y))]


def _segments(steps, place):
    out = []
    for step in steps:
        if step[0] == "M":
            out.append({"MoveTo": _pt(place(step[1]))})
        elif step[0] == "L":
            out.append({"LineTo": _pt(place(step[1]))})
        else:
            out.append({"CurveTo": [_pt(place(p)) for p in step[1:]]})
    return out + ["ClosePath"]


def shape_path(shape):
    """A Cutline object's outline as StencilCraft path elements: curves stay curves.
    Ellipses become four cubic arcs (within 0.03 % of the radius)."""
    place = _placer(shape)
    x, y, w, h = shape.x, shape.y, shape.width, shape.height
    if shape.kind == "Rectangle":
        return _polyline(((x, y), (x + w, y), (x + w, y + h), (x, y + h)), True, place)
    if shape.kind == "Rounded rectangle":
        r = max(0.0, min(shape.radius, w / 2, h / 2))
        if r == 0:
            return _polyline(((x, y), (x + w, y), (x + w, y + h), (x, y + h)), True, place)
        return _segments(_arc_corners(x, y, w, h, r), place)
    if shape.kind == "Ellipse":
        rx, ry, cx, cy = w / 2, h / 2, x + w / 2, y + h / 2
        kx, ky = rx * _KAPPA, ry * _KAPPA
        return _segments([("M", (cx + rx, cy)), ("C", (cx + rx, cy + ky), (cx + kx, cy + ry), (cx, cy + ry)),
                          ("C", (cx - kx, cy + ry), (cx - rx, cy + ky), (cx - rx, cy)),
                          ("C", (cx - rx, cy - ky), (cx - kx, cy - ry), (cx, cy - ry)),
                          ("C", (cx + kx, cy - ry), (cx + rx, cy - ky), (cx + rx, cy))], place)
    if shape.kind == "Line":
        return _polyline(((x, y), (x + w, y + h)), False, place)
    if shape.kind == "Path":
        frame = lambda p: (x + p[0] * w, y + p[1] * h)  # noqa: E731
        anchors = [frame(p) for p in shape.points]
        handles = shape.handles or ((),) * len(anchors)
        out = [{"MoveTo": _pt(place(anchors[0]))}]
        count = len(anchors)
        for i in range(count if shape.closed else count - 1):
            j = (i + 1) % count
            first, second = handles[i], handles[j]
            c1 = frame(first[1]) if first else anchors[i]
            c2 = frame(second[0]) if second else anchors[j]
            if c1 == anchors[i] and c2 == anchors[j]:
                if j != 0:
                    out.append({"LineTo": _pt(place(anchors[j]))})
            else:
                out.append({"CurveTo": [_pt(place(c1)), _pt(place(c2)), _pt(place(anchors[j]))]})
        return out + (["ClosePath"] if shape.closed else [])
    out = []
    for path in shape.paths():          # compound paths, text outlines, traced stickers: page polylines
        out += _polyline(path.points, path.closed, lambda p: (float(p[0]), float(p[1])))
    return out


def _live_text(shape, extra, notes):
    """A Cutline text as StencilCraft live text, anchored as StencilCraft anchors it (the first
    line's baseline at its alignment point), or None, saying why, when it cannot be."""
    from . import design_text
    spec = shape.text
    if spec.path or shape.rotation or shape.flip_x or shape.flip_y:
        notes.append(f"Text {spec.value[:30]!r} is written as its outline: StencilCraft's text cannot be set on a "
                     "path, turned or flipped the way Cutline's is.")
        return None
    try:
        dx, dy, width, height = design_text.anchor(spec)
    except ValueError as error:
        notes.append(f"Text {spec.value[:30]!r} is written as its outline: {error}")
        return None
    if abs(width - shape.width) > TEXT_TOLERANCE_MM or abs(height - shape.height) > TEXT_TOLERANCE_MM:
        notes.append(f"Text {spec.value[:30]!r} is written as its outline: it was resized after it was typed.")
        return None
    original = extra.get("text") if isinstance(extra.get("text"), dict) else {}
    font = original.get("font") if isinstance(original.get("font"), dict) else {}
    style = font.get("style") if font.get("family") == spec.family and \
        _STYLES.get(str(font.get("style", "")).strip().lower()) == (spec.bold, spec.italic) else \
        {(False, False): "Regular", (True, False): "Bold", (False, True): "Italic", (True, True): "Bold Italic"}[
            (spec.bold, spec.italic)]
    out = {"text": spec.value, "font": {"family": spec.family, "style": style},
           "size": round(spec.size_mm * 72 / 25.4, 9), "x": round(shape.x + dx, 9), "y": round(shape.y + dy, 9),
           "alignment": {"center": "centre"}.get(spec.align, spec.align),
           "letter_spacing": spec.char_spacing - 100, "line_spacing": spec.line_spacing, "kerning": True}
    if spec.wrap_mm:
        out["wrap_width_mm"] = spec.wrap_mm
    return out


def _image_entry(shape, extra, unchanged, notes):
    """A placed image as StencilCraft's placed image, at its place and size."""
    import base64
    sticker = shape.sticker
    image = sticker.image()
    entry = dict(extra.get("image")) if unchanged and isinstance(extra.get("image"), dict) else {}
    entry.pop("original_png_base64", None) if not unchanged else None
    if shape.rotation or shape.flip_x or shape.flip_y:
        notes.append(f"Image {sticker.name[:40]!r} is written upright at its box: StencilCraft's placed images "
                     "do not turn or flip.")
    if any(sticker.effects):
        notes.append(f"Image {sticker.name[:40]!r} is written with its image effects applied.")
    png = sticker.png if not any(sticker.effects) else base64.b64encode(sticker.png_bytes()).decode("ascii")
    entry.update(name=sticker.name, x_mm=float(shape.x), y_mm=float(shape.y), width_mm=float(shape.width),
                 height_mm=float(shape.height), width_px=image.width, height_px=image.height, png_base64=png)
    return entry


def document(project):
    """The StencilCraft document for a Cutline design, and what could not be carried."""
    from . import editor_model
    notes = []
    kept = json.loads(project.extra) if project.extra else {}
    if not isinstance(kept, dict):
        kept = {}
    # A design opened on StencilCraft's print-and-cut sheet is written back as the
    # board inside it: everything moves back by the margin it was opened with.
    margin = kept.get(SHEET_KEY, 0.0)
    if not _finite(margin) or margin < 0:       # _finite: not NaN, inf, a bool, or an integer past a float's range
        margin = 0.0
    if margin and min(project.width, project.height) - 2 * margin < 1:
        raise ValueError(f"The page is too small for StencilCraft's {margin:g} mm print-and-cut margin.")

    def on_board(shape):
        return dataclasses.replace(shape, x=shape.x - margin, y=shape.y - margin) if margin else shape

    layers = editor_model.layer_list(project)
    home = {layer.name: [] for layer in layers}
    shapes, names, images = [], {}, []
    groups = {}
    ops = {}            # (layer, kind) -> [ids]
    extras = []
    for shape in project.shapes:
        try:
            extra = json.loads(shape.extra) if shape.extra else {}
        except ValueError:
            extra = {}
        extras.append(extra if isinstance(extra, dict) else {})
    # An object split into several (an outline-only shape, mixed contours) is written back
    # whole when every part is there and none was reshaped.
    parts = {}
    for index, (shape, extra) in enumerate(zip(project.shapes, extras)):
        if isinstance(extra.get("id"), int) and isinstance(extra.get("part"), int) and isinstance(extra.get("fp"), list):
            parts.setdefault(extra["id"], []).append(index)
    whole = set()
    for ident, indices in parts.items():
        fps = extras[indices[0]]["fp"]
        if len(indices) == len(fps) and sorted(extras[i]["part"] for i in indices) == list(range(len(fps))) \
                and all(extras[i]["fp"][extras[i]["part"]] == _fingerprint(project.shapes[i]) for i in indices):
            whole.add(ident)
    original_to_new = {}
    for index, (shape, extra) in enumerate(zip(project.shapes, extras)):
        ident = extra.get("id")
        unchanged = ident in whole and isinstance(extra.get("path"), list)
        if shape.sticker is not None:
            image_unchanged = isinstance(extra.get("fp"), list) and extra["fp"][:1] == [_fingerprint(shape)]
            images.append(_image_entry(on_board(shape), extra, image_unchanged, notes))
            if not shape.contours:
                continue
            # A traced sticker: its image above, and its cut outline as a shape of its own.
        if unchanged and ident in original_to_new:
            continue        # the other parts of an object already written whole
        number = len(shapes) + 1
        if ident is not None:
            original_to_new.setdefault(ident, number)
        item = {"id": number, "path": extra["path"] if unchanged else shape_path(on_board(shape))}
        if not shape.visible:
            item["hidden"] = True
        if shape.locked:
            item["locked"] = True
        production = {}
        leftover = extra.get("production") if isinstance(extra.get("production"), dict) else {}
        for key in ("material", "attach", "mat"):
            if key in leftover:
                production[key] = leftover[key]
        if unchanged:
            for key in ("hidden_contours", "group"):
                if key in leftover:
                    production[key] = leftover[key]
            if isinstance(extra.get("text"), dict):
                item["text"] = extra["text"]
        elif shape.text is not None and shape.kind == "Text":
            live = _live_text(on_board(shape), extra, notes)
            if live is not None:
                item["text"] = live
        if shape.stroke:
            production["line_color"] = shape.stroke
        if shape.fill:
            production["fill_color"] = shape.fill
        if shape.line_width_mm:
            wide = leftover.get("stroke_width_mm")
            production["stroke_width_mm"] = wide if shape.line_width_mm == 5.0 and isinstance(wide, (int, float)) \
                and wide > 5 else shape.line_width_mm
        if shape.gradient:
            colour, angle = shape.gradient
            production["fill_gradient"] = {"from": shape.fill or "#000000", "to": colour,
                                           "angle_deg": (-float(angle) + 180) % 360 - 180}
        if shape.pattern:
            production["fill_pattern"] = {"png_base64": shape.pattern[0], "tile_mm": shape.pattern[1],
                                          "angle_deg": 0.0}
        elif isinstance(leftover.get("fill_pattern"), dict):
            production["fill_pattern"] = leftover["fill_pattern"]
        if shape.holder:
            outline = leftover.get("send") in ("tool1-outline", "tool2-outline") and \
                leftover["send"].startswith(f"tool{shape.holder}") and unchanged
            production["send"] = f"tool{shape.holder}" + ("-outline" if outline else "")
        elif leftover.get("send") == "ignore":
            production["send"] = "ignore"
        if production:
            item["production"] = production
        shapes.append(item)
        if shape.name:
            names[str(number)] = shape.name
        layer_name = editor_model._home(shape, layers)
        home.setdefault(layer_name, []).append(number)
        kind = extra.get("kind") if isinstance(extra.get("kind"), str) else None
        if shape.action == "Cut":
            kind = kind if kind in CUT_KINDS else "cut"
        elif shape.action == "Score":
            kind = "score"
        else:
            kind = kind if kind in NOT_CUT_KINDS + ("guide",) else None
        if kind:
            ops.setdefault((layer_name, kind), []).append(number)
        if shape.group is not None:
            groups.setdefault(shape.group, []).append(number)
    new_to_original = {}
    for ident, number in original_to_new.items():
        new_to_original.setdefault(number, ident)
    by_layer = {layer.name: layer for layer in layers}
    preserved_ops = [op for op in kept.get("operations", []) if isinstance(op, dict)]
    operations, cut_off = [], []
    for layer in layers:
        for kind in ("cut", "kiss-cut", "die-cut", "print-then-cut", "score", *NOT_CUT_KINDS, "guide"):
            members = ops.get((layer.name, kind))
            if not members:
                continue
            name = layer.name if kind == "cut" else f"{layer.name} {kind}"
            op = {"id": len(operations) + 1, "name": name, "kind": kind, "members": members}
            match = next((p for p in preserved_ops if p.get("kind") == kind and isinstance(p.get("settings"), dict)
                          and set(members) & {original_to_new[m] for m in p.get("members", [])
                                              if isinstance(m, int) and m in original_to_new}), None)
            settings = dict(match["settings"]) if match else {}
            passes = dict(layer.overrides).get("passes")
            if passes:
                settings["passes"] = passes
            elif kind in CUT_KINDS and match is None:
                settings.pop("passes", None)
            if settings:
                op["settings"] = settings
            if match:
                for key in ("color", "icon", "locked"):
                    if key in match:
                        op[key] = match[key]
            if not by_layer[layer.name].cut:
                op["visible"] = False
                cut_off.append(op["id"])        # so to_project restores these, and only these
            operations.append(op)
    # Guide and hidden operations hold shapes StencilCraft does not send (Design shows them
    # as None): each goes back as it was, with those of its members still here that are
    # not already in a written operation of its kind.
    written = {}
    for op in operations:
        written.setdefault(op["kind"], set()).update(op["members"])
    for p in preserved_ops:
        if p.get("kind") != "guide" and p.get("visible", True) is not False:
            continue
        listed = p.get("members") if isinstance(p.get("members"), list) else []
        members = [n for n in dict.fromkeys(original_to_new[m] for m in listed if isinstance(m, int)
                                            and not isinstance(m, bool) and m in original_to_new)
                   if n not in written.get(p.get("kind"), ())]
        if members:
            operations.append({"id": len(operations) + 1, **{k: v for k, v in p.items() if k not in ("id", "members")},
                               "members": members})
            written.setdefault(p.get("kind"), set()).update(members)
    kerf = {"width_mm": float(project.kerf.width_mm) if project.kerf else 0.0,
            "apply_to_exports": bool(project.kerf.apply) if project.kerf else False}
    if project.kerf is None and isinstance(kept.get("kerf"), dict):
        kerf = kept["kerf"]         # the document's own, wider than Cutline can use (to_project)
    doc = {"stencilcraft": {"name": FORMAT_NAME, "version": FORMAT_VERSION},
           "board": {"width_mm": float(project.width - 2 * margin), "height_mm": float(project.height - 2 * margin)},
           "kerf": kerf,
           "layers": [dict({"name": layer.name, "visible": layer.visible, "members": home.get(layer.name, [])},
                           **({"locked": True} if layer.locked else {})) for layer in layers],
           "operations": operations, "shapes": shapes}
    written_groups = _write_groups(groups, kept, original_to_new, new_to_original)
    if written_groups:
        doc["groups"] = written_groups
    if project.guides:
        doc["guides"] = [{"axis": "horizontal" if axis == "h" else "vertical", "position_mm": float(pos - margin)}
                         for axis, pos in project.guides]
    for key in ("board-setup", "pages", "meta", "grid", "snap"):
        if key in kept:
            doc[key] = kept[key]
    if margin:
        setup = dict(doc.get("board-setup") or {}) if isinstance(doc.get("board-setup"), dict) else {}
        if project.registration is None:
            setup.pop("registration_marks", None)
            notes.append("Registration marks are off in this design, so the StencilCraft board is no longer set up "
                         "for print and cut.")
        else:
            setup["registration_marks"] = True
            if project.registration != print_cut_registration():
                notes.append("StencilCraft prints its own marks (6 mm at the page corners); the marks set in "
                             "Page Setup are not written.")
        if setup:
            doc["board-setup"] = setup
        else:
            doc.pop("board-setup", None)
    notes.extend(_not_written(project, margin))
    next_id = len(shapes) + 1
    for image in [*images, *(i for i in kept.get("images", []) if isinstance(i, dict))]:
        images_out = doc.setdefault("images", [])
        images_out.append(dict(image, id=next_id))
        next_id += 1
    doc["next-shape-id"] = next_id
    extension = {}
    if names:
        extension["names"] = names
    settings = {layer.name: {k: v for k, v in (("cut", layer.cut), ("material", layer.material),
                                               ("holder", layer.holder), ("overrides", [list(p) for p in layer.overrides]),
                                               ("color", layer.color))
                             if v not in (True, "", None, [])}
                for layer in layers}
    settings = {name: value for name, value in settings.items() if value}
    if settings:
        extension["layers"] = settings
    if cut_off:
        extension["cut-off-operations"] = cut_off
    if project.kerf is not None and (project.kerf.join, float(project.kerf.limit)) != ("miter", 4.0):
        extension["kerf"] = {"join": project.kerf.join, "limit": float(project.kerf.limit)}
    if extension:
        doc[EXTENSION_KEY] = dict(extension, version=EXTENSION_VERSION)
    return doc, notes


def _write_groups(groups, kept, original_to_new, new_to_original):
    """Cutline's flat groups as StencilCraft groups. A group whose members are exactly those
    of a group it came from is written as that group was: its name and nested groups.
    "group-ids" is positional: Cutline group N came from StencilCraft group group-ids[N - 1]
    (None where it came from none), so a gap must stay a gap."""
    raw = {g["id"]: g for g in kept.get("groups", []) if isinstance(g, dict) and isinstance(g.get("id"), int)
           and not isinstance(g.get("id"), bool)}
    listed = kept.get("group-ids") if isinstance(kept.get("group-ids"), list) else []
    outer = [i if isinstance(i, int) and not isinstance(i, bool) and i in raw else None for i in listed]

    def subtree(gid, seen):
        if gid in seen or gid not in raw:
            return [], []
        seen.add(gid)
        shapes, groups_ = [], [gid]
        for child in raw[gid].get("children", []):
            if isinstance(child, dict) and isinstance(child.get("shape"), int):
                shapes.append(child["shape"])
            elif isinstance(child, dict) and isinstance(child.get("group"), int):
                more_shapes, more_groups = subtree(child["group"], seen)
                shapes += more_shapes
                groups_ += more_groups
        return shapes, groups_

    out, used = [], set(raw)
    next_id = max(used, default=0) + 1
    for number, members in groups.items():
        gid = outer[number - 1] if isinstance(number, int) and 0 < number <= len(outer) else None
        shared = False
        if gid is not None:
            shapes, ids = subtree(gid, set())
            # A changed group keeps its name only while it still holds some of its own shapes.
            shared = bool({original_to_new[s] for s in shapes if s in original_to_new} & set(members))
            if shapes and all(s in original_to_new for s in shapes) and \
                    {original_to_new[s] for s in shapes} == set(members):
                for group_id in ids:
                    entry = {k: v for k, v in raw[group_id].items() if k != "children"}
                    entry["children"] = [{"shape": original_to_new[c["shape"]]} if "shape" in c else {"group": c["group"]}
                                         for c in raw[group_id].get("children", [])
                                         if isinstance(c, dict) and (c.get("shape") in original_to_new
                                                                     or c.get("group") in ids)]
                    out.append(entry)
                continue
        entry = {"id": next_id, "children": [{"shape": m} for m in members]}
        if shared and isinstance(raw[gid].get("name"), str) and raw[gid]["name"]:
            entry["name"] = raw[gid]["name"]
        out.append(entry)
        next_id += 1
    return out


def _not_written(project, margin):
    """What a Cutline design has that a StencilCraft document has no field for, in words:
    document() leaves it out, and the save says so."""
    notes = []
    if project.registration is not None and not margin:
        notes.append("Page Setup's registration marks are not written: StencilCraft's only registration setting "
                     f"prints its own sheet, {PRINT_CUT_MARGIN_MM:g} mm larger than the board on every side, with "
                     "its own marks.")
    styled = sum(1 for shape in project.shapes if shape.line_style != "solid")
    if styled:
        notes.append(f"The dashed or dotted line style of {_plural(styled, 'object')} is not written: StencilCraft "
                     "has no line style, so the line is written solid.")
    shadows = sum(1 for shape in project.shapes if shape.shadow)
    if shadows:
        notes.append(f"The shadow of {_plural(shadows, 'object')} is not written: StencilCraft has no shadow.")
    if project.mat != "auto":
        notes.append(f"The cutting mat ({project.mat}) is not written: StencilCraft has no field for it.")
    return notes


def _kept(text):
    try:
        value = json.loads(text) if text else {}
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def merge_kept(own_text, own_shapes, other_text, other_shapes, group_offset):
    """The StencilCraft data a design keeps (`own_text`, with its objects `own_shapes`)
    once another document's design is imported into it (`other_text`, `other_shapes`,
    whose groups editor_model.merge_design has numbered after `group_offset`).

    Returns the merged data, the imported objects, and the names of the imported
    document's settings this design kept its own of. The imported operations, groups
    and unreadable images are added, so they are written back; the imported objects'
    StencilCraft ids, and its group ids, move past this design's so the two documents'
    ids cannot be taken for each other. Document settings (board setup, pages, title,
    grid, snap) are the import's only when this design has none of its own."""
    own, other = _kept(own_text), _kept(other_text)
    if not other:
        return own_text, tuple(other_shapes), []

    def listed(data, key):
        return data.get(key) if isinstance(data.get(key), list) else []

    used = [e["id"] for e in map(_kept, (s.extra for s in own_shapes)) if _whole(e.get("id"))]
    used += [m for op in listed(own, "operations") if isinstance(op, dict) for m in listed(op, "members") if _whole(m)]
    used += [c["shape"] for g in listed(own, "groups") if isinstance(g, dict) for c in listed(g, "children")
             if isinstance(c, dict) and _whole(c.get("shape"))]
    shift = max(used) + 1 if used else 0
    group_ids = [g["id"] for g in listed(own, "groups") if isinstance(g, dict) and _whole(g.get("id"))]
    group_shift = max(group_ids) + 1 if group_ids else 0
    shapes = []
    for shape in other_shapes:
        extra = _kept(shape.extra)
        if shift and _whole(extra.get("id")):
            shape = dataclasses.replace(shape, extra=json.dumps(dict(extra, id=extra["id"] + shift),
                                                                separators=(",", ":")))
        shapes.append(shape)

    def child(c):
        return {"shape": c["shape"] + shift} if _whole(c.get("shape")) else {"group": c["group"] + group_shift}

    merged = dict(own) if own else {k: v for k, v in other.items() if k != SHEET_KEY}
    merged["operations"] = listed(own, "operations") + [
        dict(op, members=[m + shift for m in listed(op, "members") if _whole(m)])
        for op in listed(other, "operations") if isinstance(op, dict)]
    merged["groups"] = listed(own, "groups") + [
        dict(g, id=g["id"] + group_shift, children=[child(c) for c in listed(g, "children") if isinstance(c, dict)
                                                    and (_whole(c.get("shape")) or _whole(c.get("group")))])
        for g in listed(other, "groups") if isinstance(g, dict) and _whole(g.get("id"))]
    # Positional: this design's groups 1..group_offset, then the import's.
    merged["group-ids"] = (listed(own, "group-ids") + [None] * group_offset)[:group_offset] + [
        i + group_shift if _whole(i) else None for i in listed(other, "group-ids")]
    merged["images"] = listed(own, "images") + listed(other, "images")
    for key in ("operations", "groups", "images"):
        if not merged[key]:
            del merged[key]
    if not any(_whole(i) for i in merged["group-ids"]):
        del merged["group-ids"]
    labels = (("board-setup", "board setup"), ("pages", "extra pages"), ("meta", "title and notes"),
              ("grid", "grid"), ("snap", "snap"), ("kerf", "kerf"))
    skipped = [label for key, label in labels if own and key in other and other[key] != own.get(key)]
    return json.dumps(merged, separators=(",", ":")), tuple(shapes), skipped


def save(path, project):
    """Write the design as a StencilCraft document: all or nothing. The text is read back
    by this module's own reader before it replaces anything, and goes in through a
    temporary file renamed over the target. Returns notes on what was not carried."""
    doc, notes = document(project)
    text = json.dumps(doc, indent=2, allow_nan=False) + "\n"
    read(path, text.encode("utf-8"))
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8",
                                         prefix=f".{path.name}.", suffix=".tmp") as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return notes

