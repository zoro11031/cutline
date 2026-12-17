"""Open an SVG or DXF and turn it into cut paths.

Until now this project could only cut grids it had generated itself, which
is the one thing Silhouette Studio does that mattered most and was missing:
open a file, cut what is in it. That covers Card Maker's own `.dxf`
templates, a sheet laid out by hand in Inkscape, a shape someone sent you,
and the templates this project writes.

Everything resolves to millimeters and then to flattened polylines, because
that is what the machine takes. Curves are subdivided to
`template.CHORD_TOLERANCE_MM`, which is half a Silhouette unit, so the
flattening error is below the smallest step the cutter can make.

**Units are the whole problem with SVG.** A file can declare `width="210mm"`
with `viewBox="0 0 744 1052"`, in which case one user unit is 210/744 mm;
or give no units at all, in which case the SVG spec says the user unit is a
CSS pixel at 96 dpi, and Illustrator's old files mean 72. Getting this
wrong does not fail - it cuts something the right shape and the wrong size,
which is the expensive kind of wrong. So the scale actually used is always
reported, and `cutline import` prints it.

What is deliberately not supported: text (convert to paths first), clipping
paths, masks, patterns, and complex CSS rules (@-rules, combinators, or
CSS transforms). Simple internal <style> rules for paint and visibility
(such as Illustrator's .cls-N classes) are applied; anything that would
be silently mis-cut is detected and reported instead.
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
from collections import defaultdict
import math
import re
import xml.etree.ElementTree as ET

from . import _native
from .geometry import MM_PER_INCH, Rect, cubic_point
from .template import CHORD_TOLERANCE_MM, CutPath

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
INKSCAPE_LABEL = f"{{{INKSCAPE_NS}}}label"
INKSCAPE_GROUPMODE = f"{{{INKSCAPE_NS}}}groupmode"

# IDs and geometry from inkscape-silhouette/render_silhouette_regmarks.py.
INKSCAPE_MARK_IDS = ("regmark-tl", "regmark-tr", "regmark-bl", "regmark-br")

MAX_SVG_BYTES = 50 * 1024 * 1024
MAX_SVG_NODES = 100_000
MAX_SVG_DEPTH = 200  # nested elements; deeper files would exhaust Python's recursion limit
_UNSAFE_XML_DTD = re.compile(r"<!ENTITY\b|<!DOCTYPE\b[^>]*\[", re.IGNORECASE)


@dataclasses.dataclass(frozen=True)
class InkscapeMarks:
    inset_mm: float
    pattern: str
    length_mm: float = 20.0
    thickness_mm: float = 0.3
    window_mm: tuple[float, float, float, float] | None = None
    # Studio's separate insets (left, top, right, bottom), from a .studio3 document's Print & Cut settings.
    insets_mm: tuple[float, float, float, float] | None = None

# CSS px per inch, which is what an SVG user unit means when nothing else
# says otherwise.
CSS_DPI = 96.0

_UNITS_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "in": MM_PER_INCH,
    "pt": MM_PER_INCH / 72.0,
    "pc": MM_PER_INCH / 6.0,
    "px": MM_PER_INCH / CSS_DPI,
    "": MM_PER_INCH / CSS_DPI,
}

_NUM = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


class ImportError_(ValueError):
    """Raised rather than cutting something we only half understand."""


class InkscapePageRequired(ImportError_):
    def __init__(self, count: int, kind: str = "Inkscape"):
        self.count, self.kind = count, kind
        super().__init__(f"Select an Inkscape page from 1 to {count} with --svg-page, "
                         "or export separate SVG files." if kind == "Inkscape" else
                         f"Select a page from 1 to {count} of this {kind}.")


@dataclasses.dataclass
class Imported:
    paths: tuple[CutPath, ...]
    width_mm: float
    height_mm: float
    source: str
    scale_note: str
    warnings: list[str] = dataclasses.field(default_factory=list)

    # Explicit SVG viewport; DXF extents are artwork bounds, not a page.
    page_size_mm: tuple[float, float] | None = None
    inkscape_marks: InkscapeMarks | None = None
    inkscape_mark_error: str | None = None
    studio3_page: bool = False
    use_document_page: bool = False
    # Raster images placed in a .studio3 document (studio3_paths.PlacedImage): never cut; Design shows them.
    images: tuple = ()
    # Registration marks the document itself prints (regmarks.Marks): a
    # StencilCraft print-and-cut sheet, or a Design page whose marks Send
    # has no setting for. Registration uses them in place of Send's.
    sheet_marks: object | None = None
    # The kerf the document asks its cuts to be compensated for, as (width mm, corner
    # join, corner limit): a StencilCraft document's, when it says the kerf applies to
    # output. The paths are as drawn; Send takes this as its tool holders' kerf override.
    kerf: tuple[float, str, float] | None = None

    def colors(self) -> dict[str, int]:
        """Stroke colors present, and how many paths each has."""
        out: dict[str, int] = {}
        for p in self.paths:
            c = p.stroke
            out[c or "(none)"] = out.get(c or "(none)", 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def only(self, color: str) -> "Imported":
        """The same drawing with only the paths of one stroke color.

        This is Studio's cut-by-color, and it is what makes a file that
        carries both cut lines and printed guides usable: cut the red,
        leave the black alone.
        """
        want = normalize_color(color)
        if want in ("(none)", "none", "transparent"):
            want = ""
        kept = tuple(p for p in self.paths if p.stroke == want)
        if not kept:
            raise ImportError_(
                f"no paths with stroke {color!r}; this file has "
                + ", ".join(f"{c} ({n})" for c, n in self.colors().items()))
        return dataclasses.replace(self, paths=kept)

    @property
    def bounds(self):
        xs = [x for p in self.paths for x, _ in p.points]
        ys = [y for p in self.paths for _, y in p.points]
        if not xs:
            return (0.0, 0.0, 0.0, 0.0)
        return (min(xs), min(ys), max(xs), max(ys))

    def describe(self) -> str:
        x0, y0, x1, y1 = self.bounds
        return (f"{len(self.paths)} path(s), "
                f"{x1 - x0:.1f} x {y1 - y0:.1f} mm "
                f"at ({x0:.1f}, {y0:.1f}); {self.scale_note}")


# --------------------------------------------------------------------------
# lengths and transforms
# --------------------------------------------------------------------------

def length_mm(value: str | None, default: float | None = None) -> float | None:
    """An SVG length to millimeters, or None if absent."""
    if value is None:
        return default
    value = value.strip()
    m = re.fullmatch(r"([-+0-9.eE]+)\s*([a-z%]*)", value, re.I)
    if not m:
        return default
    try:
        number = float(m.group(1))
    except ValueError:
        return default
    unit = m.group(2).lower()
    if unit == "%":
        return default
    if unit not in _UNITS_MM:
        return default
    return number * _UNITS_MM[unit]


def _matmul(a, b):
    """Compose two (a, b, c, d, e, f) affine transforms: a then b."""
    a0, a1, a2, a3, a4, a5 = a
    b0, b1, b2, b3, b4, b5 = b
    return (a0 * b0 + a2 * b1, a1 * b0 + a3 * b1,
            a0 * b2 + a2 * b3, a1 * b2 + a3 * b3,
            a0 * b4 + a2 * b5 + a4, a1 * b4 + a3 * b5 + a5)


IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def parse_transform(text: str | None):
    """An SVG `transform` attribute to an affine tuple."""
    if not text:
        return IDENTITY
    out = IDENTITY
    for name, args in _TRANSFORM_CALL.findall(text):
        nums = [float(n) for n in _NUM.findall(args)]
        if name == "translate":
            tx = nums[0] if nums else 0.0
            ty = nums[1] if len(nums) > 1 else 0.0
            m = (1, 0, 0, 1, tx, ty)
        elif name == "scale":
            sx = nums[0] if nums else 1.0
            sy = nums[1] if len(nums) > 1 else sx
            m = (sx, 0, 0, sy, 0, 0)
        elif name == "rotate":
            a = math.radians(nums[0] if nums else 0.0)
            cos, sin = math.cos(a), math.sin(a)
            m = (cos, sin, -sin, cos, 0, 0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                m = _matmul(_matmul((1, 0, 0, 1, cx, cy), m),
                            (1, 0, 0, 1, -cx, -cy))
        elif name == "matrix" and len(nums) >= 6:
            m = tuple(nums[:6])
        elif name == "skewX" and nums:
            m = (1, 0, math.tan(math.radians(nums[0])), 1, 0, 0)
        elif name == "skewY" and nums:
            m = (1, math.tan(math.radians(nums[0])), 0, 1, 0, 0)
        else:
            continue
        out = _matmul(out, m)
    return out


_TRANSFORM_CALL = re.compile(r"(\w+)\s*\(([^)]*)\)")
_TRANSFORM_ARGS = {"translate": (1, 2), "scale": (1, 2), "rotate": (1, 3),
                   "matrix": (6, 6), "skewX": (1, 1), "skewY": (1, 1)}


def transform_is_read(text: str | None) -> bool:
    """True when parse_transform reads all of *text*: known functions with
    plain numbers in the counts SVG allows, and nothing left over."""
    if not text:
        return True
    if _TRANSFORM_CALL.sub("", text).strip(" \t\r\n,"):
        return False
    for name, args in _TRANSFORM_CALL.findall(text):
        if name not in _TRANSFORM_ARGS or _NUM.sub("", args).strip(" \t\r\n,"):
            return False
        low, high = _TRANSFORM_ARGS[name]
        if not low <= len(_NUM.findall(args)) <= high:
            return False
    return True


def apply(mat, x, y):
    a, b, c, d, e, f = mat
    return (a * x + c * y + e, b * x + d * y + f)


# --------------------------------------------------------------------------
# curve flattening
# --------------------------------------------------------------------------

def _steps_for(points, tolerance):
    """Segment count for a curve, from its control polygon length."""
    span = sum(math.dist(points[i], points[i + 1])
               for i in range(len(points) - 1))
    if span <= 0:
        return 1
    return max(2, min(200, int(math.ceil(span / max(tolerance * 8, 1e-6)))))


def _cubic(p0, p1, p2, p3, tolerance):
    n = _steps_for([p0, p1, p2, p3], tolerance)
    return [cubic_point(p0, p1, p2, p3, i / n) for i in range(1, n + 1)]


def _quadratic(p0, p1, p2, tolerance):
    n = _steps_for([p0, p1, p2], tolerance)
    out = []
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        out.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                    u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
    return out


def _arc(p0, rx, ry, rotation, large, sweep, p1, tolerance):
    """SVG elliptical arc, by the implementation notes in the spec."""
    if rx == 0 or ry == 0 or p0 == p1:
        return [p1]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(rotation)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx2, dy2 = (p0[0] - p1[0]) / 2.0, (p0[1] - p1[1]) / 2.0
    x1 = cos_p * dx2 + sin_p * dy2
    y1 = -sin_p * dx2 + cos_p * dy2
    # Scale the radii up if they cannot span the chord.
    lam = (x1 * x1) / (rx * rx) + (y1 * y1) / (ry * ry)
    if lam > 1:
        s = math.sqrt(lam)
        rx, ry = rx * s, ry * s
    denom = rx * rx * y1 * y1 + ry * ry * x1 * x1
    num = max(0.0, rx * rx * ry * ry - denom)
    coef = (0 if denom == 0 else math.sqrt(num / denom))
    if large == sweep:
        coef = -coef
    cx1 = coef * rx * y1 / ry
    cy1 = -coef * ry * x1 / rx
    cx = cos_p * cx1 - sin_p * cy1 + (p0[0] + p1[0]) / 2.0
    cy = sin_p * cx1 + cos_p * cy1 + (p0[1] + p1[1]) / 2.0

    def angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        det = ux * vy - uy * vx
        return math.atan2(det, dot)

    theta0 = angle(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    delta = angle((x1 - cx1) / rx, (y1 - cy1) / ry,
                  (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi

    n = max(2, min(400, int(math.ceil(
        abs(delta) / (2 * math.acos(max(-1.0, min(1.0,
            1 - tolerance / max(rx, ry))))) if max(rx, ry) > tolerance
        else 8))))
    out = []
    for i in range(1, n + 1):
        th = theta0 + delta * (i / n)
        ex, ey = rx * math.cos(th), ry * math.sin(th)
        out.append((cos_p * ex - sin_p * ey + cx,
                    sin_p * ex + cos_p * ey + cy))
    return out


# --------------------------------------------------------------------------
# SVG path data
# --------------------------------------------------------------------------

_PATH_SEP = re.compile(r"[\s,]*")
_PATH_CMD = re.compile(r"[MmZzLlHhVvCcSsQqTtAa]")


def parse_path_d(d: str, tolerance: float = CHORD_TOLERANCE_MM):
    """SVG path data to a list of (points, closed) subpaths in user units."""
    native = _native_parse_path_d(d, tolerance)
    if native is not None:
        return native
    return _py_parse_path_d(d, tolerance)


def _py_parse_path_d(d: str, tolerance: float = CHORD_TOLERANCE_MM):
    """Pure-Python path-data parser and the reference for the native one."""
    text = d or ""
    length = len(text)
    pos = 0

    subpaths = []
    pts: list[tuple[float, float]] = []
    closed = False
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    prev_cubic = None
    prev_quad = None
    op = None

    def flush():
        nonlocal pts, closed
        if closed and len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-9:
            pts.pop()
        if len(pts) > 1 and any(math.dist(a, b) > 1e-9 for a, b in zip(pts, pts[1:])):
            subpaths.append((pts, closed))
        pts = []
        closed = False

    def skip_sep():
        nonlocal pos
        pos = _PATH_SEP.match(text, pos).end()

    def take(n):
        nonlocal pos
        vals = []
        for _ in range(n):
            skip_sep()
            m = _NUM.match(text, pos)
            if not m:
                raise ImportError_(f"malformed path data near offset {pos}")
            pos = m.end()
            vals.append(float(m.group(0)))
        return vals

    def take_flag():
        nonlocal pos
        skip_sep()
        if pos >= length or text[pos] not in "01":
            raise ImportError_(f"malformed arc flag in path data near offset {pos}")
        flag = text[pos] == "1"
        pos += 1
        return flag

    while True:
        skip_sep()
        if pos >= length:
            break
        if _PATH_CMD.match(text, pos):
            op = text[pos]
            pos += 1
            if op in "Zz":
                if pts:
                    closed = True
                    flush()
                cur = start
                prev_cubic = prev_quad = None
                continue
        elif op is None:
            raise ImportError_("path data does not start with a command")
        elif op in "Mm":
            op = "L" if op == "M" else "l"
        elif op in "Zz":
            raise ImportError_(f"malformed path data near offset {pos}")
        rel = op.islower()
        up = op.upper()
        if up != "M" and not pts:
            pts = [cur]

        if up == "M":
            x, y = take(2)
            cur = (cur[0] + x, cur[1] + y) if rel else (x, y)
            flush()
            pts = [cur]
            start = cur
            prev_cubic = prev_quad = None
        elif up == "L":
            x, y = take(2)
            cur = (cur[0] + x, cur[1] + y) if rel else (x, y)
            pts.append(cur)
            prev_cubic = prev_quad = None
        elif up == "H":
            (x,) = take(1)
            cur = (cur[0] + x, cur[1]) if rel else (x, cur[1])
            pts.append(cur)
            prev_cubic = prev_quad = None
        elif up == "V":
            (y,) = take(1)
            cur = (cur[0], cur[1] + y) if rel else (cur[0], y)
            pts.append(cur)
            prev_cubic = prev_quad = None
        elif up == "C":
            x1, y1, x2, y2, x, y = take(6)
            if rel:
                x1, y1 = cur[0] + x1, cur[1] + y1
                x2, y2 = cur[0] + x2, cur[1] + y2
                x, y = cur[0] + x, cur[1] + y
            pts += _cubic(cur, (x1, y1), (x2, y2), (x, y), tolerance)
            prev_cubic = (x2, y2)
            prev_quad = None
            cur = (x, y)
        elif up == "S":
            x2, y2, x, y = take(4)
            if rel:
                x2, y2 = cur[0] + x2, cur[1] + y2
                x, y = cur[0] + x, cur[1] + y
            c1 = (2 * cur[0] - prev_cubic[0], 2 * cur[1] - prev_cubic[1]) \
                if prev_cubic else cur
            pts += _cubic(cur, c1, (x2, y2), (x, y), tolerance)
            prev_cubic = (x2, y2)
            prev_quad = None
            cur = (x, y)
        elif up == "Q":
            x1, y1, x, y = take(4)
            if rel:
                x1, y1 = cur[0] + x1, cur[1] + y1
                x, y = cur[0] + x, cur[1] + y
            pts += _quadratic(cur, (x1, y1), (x, y), tolerance)
            prev_quad = (x1, y1)
            prev_cubic = None
            cur = (x, y)
        elif up == "T":
            x, y = take(2)
            if rel:
                x, y = cur[0] + x, cur[1] + y
            c = (2 * cur[0] - prev_quad[0], 2 * cur[1] - prev_quad[1]) \
                if prev_quad else cur
            pts += _quadratic(cur, c, (x, y), tolerance)
            prev_quad = c
            prev_cubic = None
            cur = (x, y)
        elif up == "A":
            rx, ry, rot = take(3)
            large = take_flag()
            sweep = take_flag()
            x, y = take(2)
            if rel:
                x, y = cur[0] + x, cur[1] + y
            pts += _arc(cur, rx, ry, rot, large, sweep, (x, y), tolerance)
            cur = (x, y)
            prev_cubic = prev_quad = None
        else:
            raise ImportError_(f"unsupported path command {op!r}")
        if not pts:
            pts = [cur]
    flush()
    return subpaths


# --------------------------------------------------------------------------
# optional Rust native core (cutline_core.svgpath)
# --------------------------------------------------------------------------

_svgpath_lib = None
_svgpath_ok = False


def _native_svgpath():
    """The bound native library, or None when it is missing or disabled."""
    lib = _native.load()
    if lib is None:
        return None
    global _svgpath_lib, _svgpath_ok
    if lib is not _svgpath_lib:
        _svgpath_lib = lib
        _svgpath_ok = False
        try:
            dptr = ctypes.POINTER(ctypes.c_double)
            out_ptr = ctypes.POINTER(dptr)
            out_len = ctypes.POINTER(ctypes.c_size_t)
            lib.cutline_svgpath_parse.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t, ctypes.c_double, out_ptr, out_len]
            lib.cutline_svgpath_parse.restype = ctypes.c_int32
            lib.cutline_svgpath_expand_bulges.argtypes = [
                dptr, ctypes.c_size_t, dptr, ctypes.c_size_t, ctypes.c_int32,
                ctypes.c_double, out_ptr, out_len]
            lib.cutline_svgpath_expand_bulges.restype = ctypes.c_int32
            lib.cutline_svgpath_free.argtypes = [dptr, ctypes.c_size_t]
            lib.cutline_svgpath_free.restype = None
            _svgpath_ok = True
        except AttributeError:
            _svgpath_ok = False
    return lib if _svgpath_ok else None


def _take_buffer(lib, ptr, n):
    """Copy a native result into a Python list and release it."""
    try:
        vals = array.array("d")
        vals.frombytes(ctypes.string_at(ptr, 8 * n))
        return vals.tolist()
    finally:
        lib.cutline_svgpath_free(ptr, n)


def _native_parse_path_d(d, tolerance):
    """Native parse_path_d, or None when Python must handle the input
    (library missing, malformed or unusual input, anything that raises)."""
    lib = _native_svgpath()
    if lib is None:
        return None
    try:
        data = (d or "").encode("ascii")
        tol = float(tolerance)
    except (UnicodeEncodeError, TypeError, ValueError, AttributeError):
        return None
    ptr = ctypes.POINTER(ctypes.c_double)()
    n = ctypes.c_size_t()
    if not lib.cutline_svgpath_parse(data, len(data), tol,
                                     ctypes.byref(ptr), ctypes.byref(n)):
        return None
    vals = _take_buffer(lib, ptr, n.value)
    subpaths = []
    pos = 1
    for _ in range(int(vals[0])):
        closed = vals[pos] != 0.0
        count = int(vals[pos + 1])
        pos += 2
        chunk = iter(vals[pos:pos + 2 * count])
        subpaths.append((list(zip(chunk, chunk)), closed))
        pos += 2 * count
    return subpaths


def _native_expand_bulges(pts, bulges, closed, tolerance):
    lib = _native_svgpath()
    if lib is None or not pts:
        return None
    try:
        flat = array.array("d", [c for p in pts for c in p])
        bul = array.array("d", bulges)
        tol = float(tolerance)
    except (TypeError, ValueError):
        return None
    if len(flat) != 2 * len(pts):
        return None
    dptr = ctypes.POINTER(ctypes.c_double)
    pbuf = (ctypes.c_double * len(flat)).from_buffer(flat)
    bbuf = (ctypes.c_double * max(len(bul), 1)).from_buffer(bul) if len(bul) else None
    ptr = dptr()
    n = ctypes.c_size_t()
    if not lib.cutline_svgpath_expand_bulges(
            pbuf, len(pts), bbuf, len(bul), 1 if closed else 0, tol,
            ctypes.byref(ptr), ctypes.byref(n)):
        return None
    vals = _take_buffer(lib, ptr, n.value)
    it = iter(vals)
    return list(zip(it, it))


# --------------------------------------------------------------------------
# SVG document
# --------------------------------------------------------------------------

def _tag(el) -> str:
    return el.tag.split("}")[-1] if "}" in el.tag else el.tag


# SVG 1.1 / CSS Color Module Level 3 named colors plus paint keywords.
_NAMED = {
    "aliceblue": "#f0f8ff", "antiquewhite": "#faebd7", "aqua": "#00ffff",
    "aquamarine": "#7fffd4", "azure": "#f0ffff", "beige": "#f5f5dc",
    "bisque": "#ffe4c4", "black": "#000000", "blanchedalmond": "#ffebcd",
    "blue": "#0000ff", "blueviolet": "#8a2be2", "brown": "#a52a2a",
    "burlywood": "#deb887", "cadetblue": "#5f9ea0", "chartreuse": "#7fff00",
    "chocolate": "#d2691e", "coral": "#ff7f50", "cornflowerblue": "#6495ed",
    "cornsilk": "#fff8dc", "crimson": "#dc143c", "cyan": "#00ffff",
    "darkblue": "#00008b", "darkcyan": "#008b8b", "darkgoldenrod": "#b8860b",
    "darkgray": "#a9a9a9", "darkgreen": "#006400", "darkgrey": "#a9a9a9",
    "darkkhaki": "#bdb76b", "darkmagenta": "#8b008b", "darkolivegreen": "#556b2f",
    "darkorange": "#ff8c00", "darkorchid": "#9932cc", "darkred": "#8b0000",
    "darksalmon": "#e9967a", "darkseagreen": "#8fbc8f", "darkslateblue": "#483d8b",
    "darkslategray": "#2f4f4f", "darkslategrey": "#2f4f4f", "darkturquoise": "#00ced1",
    "darkviolet": "#9400d3", "deeppink": "#ff1493", "deepskyblue": "#00bfff",
    "dimgray": "#696969", "dimgrey": "#696969", "dodgerblue": "#1e90ff",
    "firebrick": "#b22222", "floralwhite": "#fffaf0", "forestgreen": "#228b22",
    "fuchsia": "#ff00ff", "gainsboro": "#dcdcdc", "ghostwhite": "#f8f8ff",
    "gold": "#ffd700", "goldenrod": "#daa520", "gray": "#808080",
    "green": "#008000", "greenyellow": "#adff2f", "grey": "#808080",
    "honeydew": "#f0fff0", "hotpink": "#ff69b4", "indianred": "#cd5c5c",
    "indigo": "#4b0082", "ivory": "#fffff0", "khaki": "#f0e68c",
    "lavender": "#e6e6fa", "lavenderblush": "#fff0f5", "lawngreen": "#7cfc00",
    "lemonchiffon": "#fffacd", "lightblue": "#add8e6", "lightcoral": "#f08080",
    "lightcyan": "#e0ffff", "lightgoldenrodyellow": "#fafad2", "lightgray": "#d3d3d3",
    "lightgreen": "#90ee90", "lightgrey": "#d3d3d3", "lightpink": "#ffb6c1",
    "lightsalmon": "#ffa07a", "lightseagreen": "#20b2aa", "lightskyblue": "#87cefa",
    "lightslategray": "#778899", "lightslategrey": "#778899", "lightsteelblue": "#b0c4de",
    "lightyellow": "#ffffe0", "lime": "#00ff00", "limegreen": "#32cd32",
    "linen": "#faf0e6", "magenta": "#ff00ff", "maroon": "#800000",
    "mediumaquamarine": "#66cdaa", "mediumblue": "#0000cd", "mediumorchid": "#ba55d3",
    "mediumpurple": "#9370db", "mediumseagreen": "#3cb371", "mediumslateblue": "#7b68ee",
    "mediumspringgreen": "#00fa9a", "mediumturquoise": "#48d1cc", "mediumvioletred": "#c71585",
    "midnightblue": "#191970", "mintcream": "#f5fffa", "mistyrose": "#ffe4e1",
    "moccasin": "#ffe4b5", "navajowhite": "#ffdead", "navy": "#000080",
    "none": "none", "oldlace": "#fdf5e6", "olive": "#808000",
    "olivedrab": "#6b8e23", "orange": "#ffa500", "orangered": "#ff4500",
    "orchid": "#da70d6", "palegoldenrod": "#eee8aa", "palegreen": "#98fb98",
    "paleturquoise": "#afeeee", "palevioletred": "#db7093", "papayawhip": "#ffefd5",
    "peachpuff": "#ffdab9", "peru": "#cd853f", "pink": "#ffc0cb",
    "plum": "#dda0dd", "powderblue": "#b0e0e6", "purple": "#800080",
    "rebeccapurple": "#663399", "red": "#ff0000", "rosybrown": "#bc8f8f",
    "royalblue": "#4169e1", "saddlebrown": "#8b4513", "salmon": "#fa8072",
    "sandybrown": "#f4a460", "seagreen": "#2e8b57", "seashell": "#fff5ee",
    "sienna": "#a0522d", "silver": "#c0c0c0", "skyblue": "#87ceeb",
    "slateblue": "#6a5acd", "slategray": "#708090", "slategrey": "#708090",
    "snow": "#fffafa", "springgreen": "#00ff7f", "steelblue": "#4682b4",
    "tan": "#d2b48c", "teal": "#008080", "thistle": "#d8bfd8",
    "tomato": "#ff6347", "transparent": "transparent", "turquoise": "#40e0d0",
    "violet": "#ee82ee", "wheat": "#f5deb3", "white": "#ffffff",
    "whitesmoke": "#f5f5f5", "yellow": "#ffff00", "yellowgreen": "#9acd32",
}

_RGB_CHAN = r"([-+]?(?:\d*\.\d+|\d+\.?)(?:%)?)"
_RGB_RE = re.compile(
    rf"rgba?\(\s*{_RGB_CHAN}\s*[,\s]\s*{_RGB_CHAN}\s*[,\s]\s*{_RGB_CHAN}"
    rf"(?:\s*[,/]\s*{_RGB_CHAN})?\s*\)"
)


def _rgb_byte(token: str) -> int:
    if token.endswith("%"):
        val = round(float(token[:-1]) * 2.55)
    else:
        val = round(float(token))
    return max(0, min(255, val))


def normalize_color(value: str | None) -> str:
    """A stroke value to a comparable lower-case hex string.

    Silhouette Studio selects what to cut by line color, which is how a
    single file carries both cut lines and print-only guides. Matching it
    needs colors that compare equal regardless of spelling: `#F00`,
    `#ff0000` and `red` are one color.
    """
    if not value:
        return ""
    v = value.strip().lower()
    v = _NAMED.get(v, v)
    if v.startswith("#"):
        h = v[1:]
        if re.fullmatch(r"[0-9a-f]+", h):
            if len(h) == 3:
                return "#" + "".join(c * 2 for c in h)
            if len(h) == 4:
                return "transparent" if h[3] == "0" else "#" + "".join(c * 2 for c in h[:3])
            if len(h) == 6:
                return "#" + h
            if len(h) == 8:
                return "transparent" if h[6:] == "00" else "#" + h[:6]
    m = _RGB_RE.fullmatch(v)
    if m:
        r, g, b, alpha = m.groups()
        if alpha is not None:
            a = float(alpha[:-1]) / 100.0 if alpha.endswith("%") else float(alpha)
            if a <= 0:
                return "transparent"
        return "#%02x%02x%02x" % (_rgb_byte(r), _rgb_byte(g), _rgb_byte(b))
    return v


def _user_length(value: str | None, default: float = 0.0, *, ref: float | None = None) -> float:
    """An SVG shape length attribute to user units."""
    if value is None or not value.strip():
        return default
    raw = value.strip()
    m = re.fullmatch(r"(" + _NUM.pattern + r")\s*([a-z%]*)", raw, re.I)
    if not m:
        raise ImportError_(f"Unsupported SVG length {raw!r}.")
    number = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "%":
        if ref is None:
            raise ImportError_(f"SVG percentage length {raw!r} requires a viewBox or page size.")
        return number / 100.0 * ref
    if unit not in _UNITS_MM:
        raise ImportError_(f"Unsupported SVG length unit {raw!r}.")
    return number * (_UNITS_MM[unit] / _UNITS_MM["px"])


def _shape_subpaths(el, tolerance, viewport: tuple[float | None, float | None] = (None, None)):
    """A shape element to subpaths in user units."""
    name = _tag(el)
    vw, vh = viewport
    vdiag = math.hypot(vw, vh) / math.sqrt(2.0) if vw and vh else None
    gx = lambda k, d=0.0: _user_length(el.get(k), d, ref=vw)      # noqa: E731
    gy = lambda k, d=0.0: _user_length(el.get(k), d, ref=vh)      # noqa: E731
    if name == "path":
        return parse_path_d(el.get("d", ""), tolerance)
    if name == "rect":
        x, y, w, h = gx("x"), gy("y"), gx("width"), gy("height")
        if w <= 0 or h <= 0:
            return []
        rx_attr = el.get("rx")
        ry_attr = el.get("ry")
        has_rx = rx_attr is not None and bool(rx_attr.strip())
        has_ry = ry_attr is not None and bool(ry_attr.strip())
        raw_rx = _user_length(rx_attr, 0.0, ref=vw) if has_rx else (_user_length(ry_attr, 0.0, ref=vh) if has_ry else 0.0)
        raw_ry = _user_length(ry_attr, 0.0, ref=vh) if has_ry else raw_rx
        rx, ry = max(0.0, min(raw_rx, w / 2)), max(0.0, min(raw_ry, h / 2))
        if rx <= 0 or ry <= 0:
            return [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
        d = (f"M{x + rx},{y} H{x + w - rx} A{rx},{ry} 0 0 1 {x + w},{y + ry} "
             f"V{y + h - ry} A{rx},{ry} 0 0 1 {x + w - rx},{y + h} "
             f"H{x + rx} A{rx},{ry} 0 0 1 {x},{y + h - ry} "
             f"V{y + ry} A{rx},{ry} 0 0 1 {x + rx},{y} Z")
        return parse_path_d(d, tolerance)
    if name == "line":
        p0, p1 = (gx("x1"), gy("y1")), (gx("x2"), gy("y2"))
        if math.dist(p0, p1) <= 1e-9:
            return []
        return [([p0, p1], False)]
    if name in ("polyline", "polygon"):
        nums = [float(n) for n in _NUM.findall(el.get("points", ""))]
        pts = list(zip(nums[0::2], nums[1::2]))
        closed = name == "polygon"
        if closed and len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-9:
            pts.pop()
        if len(pts) < 2 or not any(math.dist(a, b) > 1e-9 for a, b in zip(pts, pts[1:])):
            return []
        return [(pts, closed)]
    if name in ("circle", "ellipse"):
        cx, cy = gx("cx"), gy("cy")
        if name == "circle":
            rx = ry = _user_length(el.get("r"), 0.0, ref=vdiag)
        else:
            rx, ry = gx("rx"), gy("ry")
        if rx <= 0 or ry <= 0:
            return []
        d = (f"M{cx - rx},{cy} A{rx},{ry} 0 1 0 {cx + rx},{cy} "
             f"A{rx},{ry} 0 1 0 {cx - rx},{cy} Z")
        return parse_path_d(d, tolerance)
    return []


UNSUPPORTED = {"text", "tspan", "image", "clipPath", "mask", "pattern",
               "foreignObject"}


def _inkscape_marks(mark_paths, page_size):
    """Measure the rendered corners used by render_silhouette_regmarks.py."""
    if page_size is None:
        raise ImportError_("Inkscape registration requires an explicit SVG page size.")
    width, height = page_size
    corners = len(INKSCAPE_MARK_IDS) if "regmark-br" in mark_paths else 3
    four = corners == 4
    length = 20
    marks = [mark_paths.get(marker, ((), False)) for marker in INKSCAPE_MARK_IDS[:corners]]
    for index, (points, closed) in enumerate(marks):
        square = index == 0 and not four
        if len(points) != (4 if square else 3) or closed != square:
            raise ImportError_("Inkscape registration requires a complete set of "
                               "standard square and L-shaped marks.")
    tl, tr, bl = (points for points, _ in marks[:3])
    x = tl[1][0] if four else min(p[0] for p in tl)
    y = tl[1][1] if four else min(p[1] for p in tl)
    right = tr[1][0]
    bottom = bl[1][1]
    if not (0 < x < right < width and 0 < y < bottom < height
            and min(right - x, bottom - y) >= 2 * length):
        raise ImportError_("Inkscape registration marks do not fit the page.")
    specs = [(x, y, 1, 1), (right, y, -1, 1), (x, bottom, 1, -1),
             (right, bottom, -1, -1)]
    for index, ((points, _), (cx, cy, dx, dy)) in enumerate(zip(marks, specs)):
        if index == 0 and not four:
            expected = [(x, y), (x + 5, y), (x + 5, y + 5), (x, y + 5)]
            matches = all(any(math.dist(p, q) <= 0.05 for q in points) for p in expected)
        else:
            expected = [(cx + dx * length, cy), (cx, cy), (cx, cy + dy * length)]
            matches = (all(math.dist(p, q) <= 0.05 for p, q in zip(points, expected))
                       or all(math.dist(p, q) <= 0.05 for p, q in zip(reversed(points), expected)))
        if not matches:
            raise ImportError_("Inkscape registration marks must match the plugin's "
                               "standard geometry and align in rows and columns.")
    window = tuple(round(v, 6) for v in (x, y, right, bottom))
    return InkscapeMarks(window[0], "four" if four else "three", window_mm=window)


def _layer_captions(root):
    """Disambiguate identically named layers under the same parent."""
    siblings = defaultdict(list)

    def collect(element, parent=None):
        label = element.get(INKSCAPE_LABEL)
        if _tag(element) == "g" and (label or element.get(INKSCAPE_GROUPMODE) == "layer"):
            name = label or element.get("id", "Layer")
            siblings[parent, name].append(element)
            parent = element
        for child in element:
            collect(child, parent)

    collect(root)
    captions = {}
    for (_parent, name), layers in siblings.items():
        for index, element in enumerate(layers, 1):
            distinct = len(layers) > 1 or name == "(no layer)"
            captions[element] = f"{name} [{element.get('id') or index}]" if distinct else name
    return captions


def _clone_translation(element):
    """SVG use x/y in local user units, before the instance transform."""
    values = []
    for attribute in ("x", "y"):
        raw = element.get(attribute, "0").strip()
        match = re.fullmatch(r"(" + _NUM.pattern + r")([a-z]*)", raw, re.I)
        if not match or match[2].lower() not in _UNITS_MM:
            raise ImportError_(f"Unsupported SVG clone translation {attribute}={raw!r}.")
        values.append(float(match[1]) * (_UNITS_MM[match[2].lower()] / _UNITS_MM["px"]))
    return (1, 0, 0, 1, *values)


_CSS_SUPPORTED_PROPS = frozenset({"stroke", "fill", "color", "display", "visibility", "opacity"})
_CSS_UNSUPPORTED_PROPS = frozenset({
    "transform", "transform-origin", "clip-path", "mask",
    "d", "x", "y", "width", "height", "cx", "cy", "r", "rx", "ry",
})
_SIMPLE_SELECTOR = re.compile(r"^(\*|[a-zA-Z_][\w-]*)?((?:[#.][a-zA-Z_][\w-]*)*)$")
_SELECTOR_PART = re.compile(r"([#.])([a-zA-Z_][\w-]*)")


def _parse_declarations(text: str):
    """Parse CSS declarations into (supported_decls, has_unsupported_prop)."""
    decls = []
    unsupported = False
    for field in (text or "").split(";"):
        if ":" not in field:
            continue
        raw_key, raw_val = field.split(":", 1)
        prop = raw_key.strip().lower()
        val = raw_val.strip()
        if not prop or not val:
            continue
        important = bool(re.search(r"!\s*important$", val, re.I))
        val = re.sub(r"\s*!\s*important$", "", val, flags=re.I).strip()
        if prop in _CSS_UNSUPPORTED_PROPS:
            unsupported = True
        elif prop in _CSS_SUPPORTED_PROPS:
            decls.append((prop, val, important))
    return decls, unsupported


def _parse_css_rules(root):
    """Parse internal <style> blocks for simple compound selectors.

    Returns (rules, unsupported_css). Any @-rule, combinator/pseudo/attribute
    selector, or geometry-changing CSS property flags unsupported_css so the
    caller warns (and Design refuses partial import).
    """
    rules = []
    unsupported = False
    order = 0
    for element in root.iter():
        if _tag(element) != "style":
            continue
        raw = re.sub(r"/\*.*?\*/", "", "".join(element.itertext()), flags=re.S).strip()
        if not raw:
            continue
        pos = 0
        length = len(raw)
        while pos < length:
            while pos < length and raw[pos].isspace():
                pos += 1
            if pos >= length:
                break
            if raw[pos] == "@":
                unsupported = True
                # Skip to the end of the @-rule (either ';' or matching '}').
                depth = 0
                while pos < length:
                    ch = raw[pos]
                    pos += 1
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth <= 0:
                            break
                    elif ch == ";" and depth == 0:
                        break
                continue
            brace = raw.find("{", pos)
            if brace == -1:
                unsupported = True
                break
            end = raw.find("}", brace + 1)
            if end == -1:
                unsupported = True
                break
            selectors = raw[pos:brace].strip()
            body = raw[brace + 1:end]
            pos = end + 1
            if "{" in body:
                unsupported = True
                continue
            decls, bad_prop = _parse_declarations(body)
            if bad_prop:
                unsupported = True
            for sel in selectors.split(","):
                sel = sel.strip()
                if not sel:
                    continue
                m = _SIMPLE_SELECTOR.fullmatch(sel)
                if not m or not (m.group(1) or m.group(2)):
                    unsupported = True
                    continue
                tag = None if not m.group(1) or m.group(1) == "*" else m.group(1).lower()
                ids = []
                classes = []
                for kind, ident in _SELECTOR_PART.findall(m.group(2)):
                    (ids if kind == "#" else classes).append(ident)
                if decls:
                    specificity = (len(ids), len(classes), 1 if tag else 0)
                    rules.append((specificity, order, tag, frozenset(ids), frozenset(classes), decls))
                    order += 1
    rules.sort(key=lambda r: (r[0], r[1]))
    return rules, unsupported


def _read_svg_bytes(path) -> bytes:
    if hasattr(path, "read"):
        raw = path.read(MAX_SVG_BYTES + 1)
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
    else:
        with open(path, "rb") as stream:
            raw = stream.read(MAX_SVG_BYTES + 1)
    if len(raw) > MAX_SVG_BYTES:
        raise ImportError_(f"SVG file exceeds the {MAX_SVG_BYTES // (1024 * 1024)} MiB size limit.")
    probe = raw.decode("utf-16", "ignore") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("latin-1")
    if _UNSAFE_XML_DTD.search(probe):
        raise ImportError_("SVG files with XML entity declarations are not supported.")
    return raw


def load_svg(path, tolerance: float = CHORD_TOLERANCE_MM, *,
             page: int | None = None) -> Imported:
    """Read an SVG into cut paths in millimeters."""
    raw = _read_svg_bytes(path)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ImportError_(f"not a readable SVG: {exc}") from None
    if _tag(root) != "svg":
        raise ImportError_("the root element is not <svg>")

    pages = root.findall(f".//{{{INKSCAPE_NS}}}page")
    if len(pages) > 1 and page is None:
        raise InkscapePageRequired(len(pages))
    if page is not None and not 1 <= page <= max(len(pages), 1):
        raise ImportError_(f"Inkscape page {page} does not exist in this SVG.")

    vb = root.get("viewBox")
    vb_nums = [float(n) for n in _NUM.findall(vb)] if vb else None
    w_mm = length_mm(root.get("width"))
    h_mm = length_mm(root.get("height"))

    page_size = (w_mm, h_mm) if w_mm and h_mm else None

    # Decide what one user unit is worth, and be able to say why.
    has_vb = bool(vb_nums and len(vb_nums) == 4 and vb_nums[2] > 0 and vb_nums[3] > 0)
    if has_vb:
        vx, vy, vw, vh = vb_nums
        if w_mm and h_mm:
            sx, sy = w_mm / vw, h_mm / vh
            note = (f"viewBox {vw:g}x{vh:g} mapped to {w_mm:g}x{h_mm:g} mm "
                    f"({sx:.4f} mm per unit)")
        elif w_mm:
            sx = sy = w_mm / vw
            h_mm = vh * sy
            page_size = (w_mm, h_mm)
            note = (f"viewBox {vw:g}x{vh:g} mapped to {w_mm:g}x{h_mm:g} mm "
                    f"({sx:.4f} mm per unit)")
        elif h_mm:
            sx = sy = h_mm / vh
            w_mm = vw * sx
            page_size = (w_mm, h_mm)
            note = (f"viewBox {vw:g}x{vh:g} mapped to {w_mm:g}x{h_mm:g} mm "
                    f"({sx:.4f} mm per unit)")
        else:
            sx = sy = _UNITS_MM["px"]
            w_mm, h_mm = vw * sx, vh * sy
            note = (f"no width/height: viewBox units taken as CSS px at "
                    f"{CSS_DPI:g} dpi")
        pre = (1, 0, 0, 1, -vx, -vy)
        viewport = (vw, vh)
    else:
        sx = sy = _UNITS_MM["px"]
        # Physical viewport dimensions do not redefine user units.
        # https://www.w3.org/TR/SVG11/coords.html#InitialCoordinateSystem
        w_mm = w_mm or 0.0
        h_mm = h_mm or 0.0
        note = f"no viewBox: units taken as CSS px at {CSS_DPI:g} dpi"
        pre = IDENTITY
        viewport = (w_mm / _UNITS_MM["px"] if w_mm else None,
                    h_mm / _UNITS_MM["px"] if h_mm else None)

    tx = ty = 0.0
    if has_vb:
        # SVG 2 section 8.2: default xMidYMid meet, not a stretched viewBox.
        # https://www.w3.org/TR/SVG/coords.html#ComputingAViewportsTransform
        aspect = (root.get("preserveAspectRatio") or "xMidYMid meet").split()
        if aspect and aspect[0] == "defer":
            aspect = aspect[1:]
        if aspect and aspect[0] == "none":
            if len(aspect) > 1 and aspect[1:] not in (["meet"], ["slice"]):
                raise ImportError_("invalid preserveAspectRatio")
        else:
            if (not aspect or not re.fullmatch(r"x(Min|Mid|Max)Y(Min|Mid|Max)", aspect[0])
                    or len(aspect) > 2 or (len(aspect) == 2 and aspect[1] != "meet")):
                raise ImportError_("unsupported preserveAspectRatio; use meet or none, and flatten clipped geometry")
            align = re.fullmatch(r"x(Min|Mid|Max)Y(Min|Mid|Max)", aspect[0])
            scale = min(sx, sy)
            fraction = {"Min": 0.0, "Mid": 0.5, "Max": 1.0}
            tx = (w_mm - vw * scale) * fraction[align[1]]
            ty = (h_mm - vh * scale) * fraction[align[2]]
            sx = sy = scale
        note += f"; preserveAspectRatio {' '.join(aspect)}"
    base = _matmul((sx, 0, 0, sy, tx, ty), pre)
    selected_bounds = None
    if len(pages) > 1:
        selected = pages[page - 1]
        try:
            x, y, width, height = (float(selected.get(key, "0"))
                                   for key in ("x", "y", "width", "height"))
        except ValueError:
            raise ImportError_(f"Inkscape page {page} has invalid coordinates.") from None
        if not all(math.isfinite(v) for v in (x, y, width, height)) or min(width, height) <= 0:
            raise ImportError_(f"Inkscape page {page} has invalid bounds.")
        left, top = apply(base, x, y)
        w_mm, h_mm = width * sx, height * sy
        page_size = (w_mm, h_mm)
        selected_bounds = Rect(0, 0, w_mm, h_mm)
        base = _matmul((1, 0, 0, 1, -left, -top), base)
        note += f"; Inkscape page {page} of {len(pages)}"

    paths: list[CutPath] = []
    warnings: list[str] = []
    seen_unsupported: set[str] = set()
    css_rules, unsupported_css = _parse_css_rules(root)
    elements_by_id = {}
    duplicate_ids = set()
    for element in root.iter():
        identifier = element.get("id")
        if identifier:
            if identifier in elements_by_id:
                duplicate_ids.add(identifier)
            else:
                elements_by_id[identifier] = element

    mark_paths = {}
    has_inkscape_marks = False
    ignored_layers = []
    captions = _layer_captions(root)

    def resolved_style(el, name):
        nonlocal unsupported_css
        props = {}
        for prop in _CSS_SUPPORTED_PROPS:
            raw = el.get(prop)
            if raw is not None:
                props[prop] = raw.strip()
        css_important = {}
        if css_rules:
            el_tag = name.lower()
            el_id = el.get("id")
            el_ids = frozenset((el_id,)) if el_id else frozenset()
            el_classes = frozenset((el.get("class") or "").split())
            for _spec, _ord, r_tag, r_ids, r_classes, decls in css_rules:
                if (r_tag is not None and r_tag != el_tag):
                    continue
                if r_ids and not r_ids <= el_ids:
                    continue
                if r_classes and not r_classes <= el_classes:
                    continue
                for prop, val, imp in decls:
                    if imp:
                        css_important[prop] = val
                    else:
                        props[prop] = val
        inline_decls, bad_inline = _parse_declarations(el.get("style"))
        if bad_inline:
            unsupported_css = True
        inline_important = {}
        for prop, val, imp in inline_decls:
            if imp:
                inline_important[prop] = val
            else:
                props[prop] = val
        props.update(css_important)
        props.update(inline_important)
        return props

    visited = 0
    depth = 0
    unread_transforms: set[str] = set()
    clipped = False

    def walk(*args, **kwargs):
        nonlocal depth
        depth += 1
        try:
            if depth > MAX_SVG_DEPTH:
                raise ImportError_(f"SVG elements are nested more than {MAX_SVG_DEPTH} deep.")
            walk_element(*args, **kwargs)
        finally:
            depth -= 1

    def walk_element(el, mat, stroke, fill="#000000", layer=(), visibility="visible",
                     in_marks=False, instance=(), color="#000000"):
        nonlocal has_inkscape_marks, visited, clipped
        visited += 1
        if visited > MAX_SVG_NODES:
            raise ImportError_("SVG exceeds the maximum element expansion limit.")
        name = _tag(el)
        if name in {"defs", "metadata", "namedview", "symbol", "style"}:
            return
        label = el.get(INKSCAPE_LABEL, "") if name == "g" else ""
        marker_group = name == "g" and (el.get("id") == "regmark"
                                        or "regmark" in label.lower())
        if not in_marks and (marker_group or any(
                word in label.lower() for word in ("print", "cuttingmat"))):
            ignored_layers.append(label or el.get("id"))
            if not marker_group:
                return
            has_inkscape_marks = in_marks = True

        # The reference sender skips display:none and zero-opacity subtrees,
        # then handles inherited visibility when collecting geometry.
        style = resolved_style(el, name)
        if (style.get("display") or "").lower() == "none":
            return
        opacity = (style.get("opacity", "1") or "1").removesuffix("%")
        if _NUM.fullmatch(opacity) and float(opacity) <= 0:
            return
        own_visibility = (style.get("visibility") or "").lower()
        if own_visibility in ("visible", "hidden", "collapse"):
            visibility = own_visibility

        if name == "svg" and el is not root:
            raise ImportError_("nested SVG viewports are unsupported; flatten the drawing before cutting")
        transform = el.get("transform")
        if not transform_is_read(transform):
            unread_transforms.add(transform.strip())
        mat = _matmul(mat, parse_transform(transform))
        if (el.get("clip-path") or el.get("mask")) and visibility == "visible":
            clipped = True
        own_stroke = style.get("stroke")
        if own_stroke and own_stroke.lower() != "inherit":
            stroke = normalize_color(own_stroke)
        own_fill = style.get("fill")
        if own_fill and own_fill.lower() != "inherit":
            fill = normalize_color(own_fill)
        own_color = normalize_color(style.get("color"))
        if own_color and own_color not in ("inherit", "currentcolor"):
            color = own_color
        if not instance and el in captions:
            layer += (captions[el],)
        if in_marks:
            marker = el.get("id", "")
            stem, suffix, index = marker.partition("-page-")
            if suffix and index.isdigit() and (selected_bounds is None or int(index) == page):
                marker = stem
            elif selected_bounds is not None:
                marker = ""
            if marker in INKSCAPE_MARK_IDS and visibility == "visible":
                parts = _shape_subpaths(el, tolerance, viewport)
                if len(parts) == 1 and marker not in mark_paths:
                    points, closed = parts[0]
                    mark_paths[marker] = tuple(apply(mat, x, y) for x, y in points), closed
                else:
                    mark_paths[marker] = (), False
            for child in el:
                walk(child, mat, stroke, fill, layer, visibility, in_marks=True, color=color)
            return
        if name == "use":
            # inkscape-silhouette recursively walks the referenced object
            # in the clone's frame. External resources and nested viewports
            # require a renderer and are rejected here.
            href = el.get("href") or el.get(XLINK_HREF, "")
            if not href.startswith("#") or len(href) < 2:
                raise ImportError_("An SVG clone requires a local #id reference.")
            ref = href[1:]
            target = elements_by_id.get(ref)
            if target is None or ref in duplicate_ids:
                raise ImportError_(f"SVG clone target {href} is missing or ambiguous.")
            if ref in instance:
                raise ImportError_(f"SVG clone target {href} forms a recursive reference.")
            if _tag(target) in ("symbol", "svg", "defs"):
                raise ImportError_(f"SVG clone target {href} contains a viewport or definition. Unlink it in Inkscape.")
            walk(target, _matmul(mat, _clone_translation(el)), stroke, fill, layer, visibility,
                 instance=(*instance, ref), color=color)
            return
        if name in UNSUPPORTED:
            if visibility == "visible":
                seen_unsupported.add(name)
            return
        # Largest singular value bounds error after every parent transform,
        # including unequal scales and shear. Flatten in final millimeters.
        a, b, c, d = mat[:4]
        norm2 = a*a + b*b + c*c + d*d
        stretch = math.sqrt((norm2 + math.sqrt(max(0.0, norm2*norm2 - 4*(a*d-b*c)**2))) / 2)
        subpaths = (_shape_subpaths(el, tolerance / max(stretch, 1e-9), viewport)
                    if visibility == "visible" else ())
        element = len(paths)        # one element's subpaths are one object: an inner one is its hole
        for sub, closed in subpaths:
            pts = tuple(apply(mat, x, y) for x, y in sub)
            if len(pts) > 1:
                if selected_bounds is not None:
                    x_min, y_min = map(min, zip(*pts))
                    x_max, y_max = map(max, zip(*pts))
                    fuzz = 1e-6
                    if (x_max < -fuzz or y_max < -fuzz
                            or x_min > selected_bounds.x2 + fuzz
                            or y_min > selected_bounds.y2 + fuzz):
                        continue
                    if (x_min < -fuzz or y_min < -fuzz
                            or x_max > selected_bounds.x2 + fuzz
                            or y_max > selected_bounds.y2 + fuzz):
                        raise ImportError_(f"A cut path crosses the edge of Inkscape page {page}. "
                                           "Split it at the page edge before importing.")
                    pts = tuple((min(w_mm, max(0, x)), min(h_mm, max(0, y))) for x, y in pts)
                # The color rides in the label so the whole pipeline can
                # carry it without a second channel.
                line_color = color if stroke == "currentcolor" else stroke
                if line_color in ("none", "transparent"):
                    line_color = ""
                fill_color = color if fill == "currentcolor" else fill
                tag = f"{name}|{line_color}" if line_color else name
                paths.append(CutPath(pts, closed=closed, label=tag, fill=fill_color, layer=layer, shape=element))
        for child in el:
            walk(child, mat, stroke, fill, layer, visibility, instance=instance, color=color)

    walk(root, base, "")
    inkscape_marks = None
    mark_error = None
    if ignored_layers:
        warnings.append("Excluded Inkscape layers: " + ", ".join(ignored_layers))
    if has_inkscape_marks:
        try:
            inkscape_marks = _inkscape_marks(mark_paths, page_size)
        except ImportError_ as exc:
            mark_error = str(exc)
            warnings.append(mark_error)
        else:
            warnings.append(
                f"Inkscape registration: {inkscape_marks.pattern} marks, "
                f"origin ({inkscape_marks.window_mm[0]:g}, "
                f"{inkscape_marks.window_mm[1]:g}) mm, 20 mm arms.")

    if seen_unsupported:
        warnings.append(
            f"ignored unsupported element(s): "
            f"{', '.join(sorted(seen_unsupported))}. Convert text to paths "
            f"and flatten clips before cutting.")
    if clipped:
        warnings.append(
            "ignored clip-path or mask attribute(s); the full shapes will cut. "
            "Flatten clips before cutting.")
    if unread_transforms:
        warnings.append(
            "transform(s) not read, so those shapes may be the wrong size or "
            "in the wrong place: " + "; ".join(sorted(unread_transforms)))
    if unsupported_css:
        warnings.append(
            "the file uses CSS that is not interpreted here; geometry is read "
            "from attributes and simple style rules only")
    if not paths:
        raise ImportError_("no cuttable geometry found in this SVG")
    if not all(math.isfinite(v) for path in paths for point in path.points for v in point):
        raise ImportError_("the SVG has coordinates that are not finite numbers")

    return Imported(tuple(paths), w_mm or 0.0, h_mm or 0.0, str(path), note,
                    warnings, page_size_mm=page_size, inkscape_marks=inkscape_marks,
                    inkscape_mark_error=mark_error)


# --------------------------------------------------------------------------
# DXF
# --------------------------------------------------------------------------

def _dxf_pairs(text: str):
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        code = lines[i].strip()
        if not code.lstrip("-").isdigit():
            continue
        yield int(code), lines[i + 1].strip()


def _bulge_arc(p0, p1, bulge, tolerance):
    """A DXF bulge segment to points, excluding the start."""
    if not bulge:
        return [p1]
    chord = math.dist(p0, p1)
    if chord == 0:
        return [p1]
    theta = 4 * math.atan(bulge)
    radius = chord / (2 * math.sin(abs(theta) / 2))
    n = max(2, min(200, int(math.ceil(
        abs(theta) / (2 * math.acos(max(-1.0, min(1.0,
            1 - tolerance / radius))))))))
    # Center: perpendicular offset from the chord midpoint.
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    h = radius * math.cos(theta / 2)
    cx = mx - h * dy / chord
    cy = my + h * dx / chord
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    out = []
    for i in range(1, n + 1):
        a = a0 + theta * (i / n)
        out.append((cx + radius * math.cos(a), cy + radius * math.sin(a)))
    return out


# $INSUNITS length codes from the DXF header reference, in millimeters.
_DXF_UNITS = {
    1: ("inches", MM_PER_INCH), 2: ("feet", 304.8), 4: ("millimeters", 1.0),
    5: ("centimeters", 10.0), 6: ("meters", 1000.0), 8: ("microinches", MM_PER_INCH / 1e6),
    9: ("mils", MM_PER_INCH / 1000), 10: ("yards", 914.4), 13: ("microns", 0.001),
    14: ("decimeters", 100.0),
}


def _dxf_number(code, value) -> float:
    try:
        return float(value)
    except ValueError:
        raise ImportError_(f"group {code} holds {value!r}, which is not a number") from None


def load_dxf(path, tolerance: float = CHORD_TOLERANCE_MM) -> Imported:
    """Read a DXF into cut paths.

    Handles LINE, POLYLINE/VERTEX (with bulges), LWPOLYLINE, ARC and CIRCLE
    — which is what Silhouette Card Maker's templates and this project's own
    exports contain. DXF has no reliable units, so `$INSUNITS` is honored
    when present and millimeters assumed otherwise; the assumption is
    reported rather than hidden.
    """
    text = _read_text(path)
    pairs = list(_dxf_pairs(text))
    if not any(v == "ENTITIES" for _c, v in pairs):
        raise ImportError_("no ENTITIES section; not a DXF we can read")

    units = None
    for i, (code, value) in enumerate(pairs):
        if code == 9 and value == "$INSUNITS" and i + 1 < len(pairs):
            try:
                units = int(pairs[i + 1][1])
            except ValueError:
                units = None
            break
    if units is None:
        scale, note = 1.0, "no $INSUNITS; millimeters assumed"
    elif units in _DXF_UNITS:
        name, scale = _DXF_UNITS[units]
        note = f"$INSUNITS says {name}"
    elif units == 0:
        scale, note = 1.0, "$INSUNITS says unitless; millimeters assumed"
    else:
        scale, note = 1.0, f"unknown $INSUNITS {units}; millimeters assumed"

    # Walk the ENTITIES section.
    start = next(i for i, (c, v) in enumerate(pairs)
                 if c == 2 and v == "ENTITIES")
    paths: list[CutPath] = []
    warnings: list[str] = []
    entity = None
    data: dict[int, list[str]] = {}
    ordered: list[tuple[int, str]] = []
    verts: list[tuple[float, float, float]] = []
    poly_closed = False
    in_polyline = False
    seen_other: set[str] = set()

    def num(code, default=0.0, which=0):
        vals = data.get(code)
        if not vals or which >= len(vals):
            return default
        return _dxf_number(code, vals[which])

    def color_num(code, default):
        try:
            return num(code, default)
        except ImportError_:
            return default

    def finish():
        nonlocal entity, data, ordered, verts, poly_closed, in_polyline
        first = len(paths)
        if entity == "LINE":
            paths.append(CutPath(
                ((num(10), num(20)), (num(11), num(21))), False, "LINE"))
        elif entity == "CIRCLE":
            cx, cy, r = num(10), num(20), num(40)
            if r > 0:
                n = max(8, min(400, int(math.ceil(
                    math.pi / math.acos(max(-1.0, min(1.0,
                        1 - tolerance / r)))))))
                paths.append(CutPath(tuple(
                    (cx + r * math.cos(2 * math.pi * i / n),
                     cy + r * math.sin(2 * math.pi * i / n))
                    for i in range(n)), True, "CIRCLE"))
        elif entity == "ARC":
            cx, cy, r = num(10), num(20), num(40)
            a0, a1 = math.radians(num(50)), math.radians(num(51))
            if a1 <= a0:
                a1 += 2 * math.pi
            if r > 0:
                n = max(2, min(400, int(math.ceil(
                    (a1 - a0) / (2 * math.acos(max(-1.0, min(1.0,
                        1 - tolerance / r))))))))
                paths.append(CutPath(tuple(
                    (cx + r * math.cos(a0 + (a1 - a0) * i / n),
                     cy + r * math.sin(a0 + (a1 - a0) * i / n))
                    for i in range(n + 1)), False, "ARC"))
        elif entity == "LWPOLYLINE":
            # Group 42 follows only the vertices that have a bulge, so
            # pair each one with the vertex before it.
            pts, bulges = [], []
            for code, value in ordered:
                if code == 10:
                    pts.append([_dxf_number(code, value), 0.0])
                    bulges.append(0.0)
                elif code == 20 and pts:
                    pts[-1][1] = _dxf_number(code, value)
                elif code == 42 and pts:
                    bulges[-1] = _dxf_number(code, value)
            pts = [tuple(p) for p in pts]
            closed = int(num(70)) & 1 == 1
            if len(pts) > 1:
                paths.append(CutPath(
                    tuple(_expand_bulges(pts, bulges, closed, tolerance)),
                    closed, "LWPOLYLINE"))
        elif entity == "POLYLINE" and verts:
            pts = [(x, y) for x, y, _b in verts]
            bulges = [b for _x, _y, b in verts]
            if len(pts) > 1:
                paths.append(CutPath(
                    tuple(_expand_bulges(pts, bulges, poly_closed,
                                         tolerance)),
                    poly_closed, "POLYLINE"))
        elif entity in ("SPLINE", "ELLIPSE", "TEXT", "MTEXT", "INSERT"):
            seen_other.add(entity)
        if len(paths) > first:
            layer = data.get(8, ["0"])[0]
            true_color = color_num(420, -1)
            aci_value = color_num(62, 256)
            aci = int(aci_value) if math.isfinite(aci_value) else 256
            primary = {1: "#ff0000", 2: "#ffff00", 3: "#00ff00", 4: "#00ffff",
                       5: "#0000ff", 6: "#ff00ff"}
            color = (f"#{int(true_color):06x}" if 0 <= true_color <= 0xffffff
                      else primary.get(aci, f"aci {aci}" if 0 < aci < 256 else ""))
            paths[first:] = [dataclasses.replace(
                path, layer=(layer,), label=f"{path.label}|{color}" if color else path.label)
                for path in paths[first:]]
        entity, data, ordered, verts, poly_closed, in_polyline = None, {}, [], [], False, False

    i = start
    while i < len(pairs):
        code, value = pairs[i]
        if code == 0:
            if value == "VERTEX" and in_polyline:
                # Collect the vertex that follows.
                vx = vy = vb = 0.0
                j = i + 1
                while j < len(pairs) and pairs[j][0] != 0:
                    c, v = pairs[j]
                    if c == 10: vx = _dxf_number(c, v)
                    elif c == 20: vy = _dxf_number(c, v)
                    elif c == 42: vb = _dxf_number(c, v)
                    j += 1
                verts.append((vx, vy, vb))
                i = j
                continue
            if value == "SEQEND":
                finish()
                i += 1
                continue
            if entity is not None:
                finish()
            if value == "ENDSEC":
                break
            entity = value
            data, ordered = {}, []
            if value == "POLYLINE":
                in_polyline = True
        elif entity is not None:
            data.setdefault(code, []).append(value)
            ordered.append((code, value))
            if code == 70 and entity == "POLYLINE":
                try:
                    poly_closed = int(float(value)) & 1 == 1
                except ValueError:
                    pass
        i += 1
    if entity is not None:
        finish()

    if seen_other:
        warnings.append(
            f"ignored entity type(s): {', '.join(sorted(seen_other))}. "
            f"Explode splines and blocks before exporting.")
    if not paths:
        raise ImportError_("no cuttable entities found in this DXF")

    # DXF counts y upward; everything here counts downward from the top.
    #
    # Flip about the PAGE, not about the geometry's own bounding box.
    # Flipping about the bounds moves the drawing to y=0 and silently
    # discards where it sat on the sheet - which for a registered cut is
    # the whole point. $EXTMAX carries the page top when the writer set it
    # (ours does); without it there is nothing better than the geometry,
    # and the caller is told.
    ys = [y for p in paths for _x, y in p.points]
    top = max(ys)
    for i, (code, value) in enumerate(pairs):
        if code == 9 and value == "$EXTMAX":
            for c2, v2 in pairs[i + 1:i + 6]:
                if c2 == 20:
                    try:
                        top = max(top, float(v2))
                    except ValueError:
                        pass
                    break
            break
    else:
        warnings.append(
            "no $EXTMAX in this DXF, so the page height is unknown and the "
            "drawing is positioned from its own extent; check the placement "
            "against the marks before cutting")
    flipped = tuple(
        dataclasses.replace(p, points=tuple((x * scale, (top - y) * scale) for x, y in p.points))
        for p in paths)
    xs = [x for p in flipped for x, _y in p.points]
    ys2 = [y for p in flipped for _x, y in p.points]
    return Imported(flipped, max(xs) - min(xs), max(ys2) - min(ys2),
                    str(path), note + "; y flipped to top-left origin",
                    warnings)


def _expand_bulges(pts, bulges, closed, tolerance):
    native = _native_expand_bulges(pts, bulges, closed, tolerance)
    if native is not None:
        return native
    return _py_expand_bulges(pts, bulges, closed, tolerance)


def _py_expand_bulges(pts, bulges, closed, tolerance):
    out = [pts[0]]
    pairs = list(zip(pts, pts[1:]))
    if closed:
        pairs.append((pts[-1], pts[0]))
    for idx, (a, b) in enumerate(pairs):
        bulge = bulges[idx] if idx < len(bulges) else 0.0
        out.extend(_bulge_arc(a, b, bulge, tolerance))
    if closed and len(out) > 1 and math.dist(out[0], out[-1]) < 1e-9:
        out.pop()
    return out


def _read_text(path) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def load_studio3(path, tolerance: float = CHORD_TOLERANCE_MM, data: bytes | None = None) -> Imported:
    """Import the stored vectors, including closed paths and cubic curves.
    `data` is the document when it comes from inside another file (a .2mf)."""
    from pathlib import Path
    from . import studio3, studio3_paths

    data = Path(path).read_bytes() if data is None else data
    try:
        page, outlines = studio3_paths.load_vectors(data)
    except studio3.Studio3Error as exc:
        raise ImportError_(str(exc)) from exc
    marks = mark_error = None
    try:
        registration = studio3_paths.load_registration(data)
    except studio3.Studio3Error as exc:
        registration, mark_error = None, str(exc)
    if registration is not None and registration.inverted:
        mark_error = ("This file's registration marks are set to Inverted. Set them to Default in "
                      "Silhouette Studio's Print & Cut panel and save the file again.")
    elif registration is not None:
        marks = InkscapeMarks(max(registration.insets_mm), "three", registration.length_mm,
                              registration.thickness_mm, insets_mm=registration.insets_mm)

    def control(vertex, handle):
        x, y = vertex.point
        return (x + handle[0], y + handle[1]) if handle else vertex.point

    paths = []
    for outline in outlines:
        vertices = outline.vertices
        points = [vertices[0].point]
        destinations = vertices[1:] + vertices[:1] if outline.closed else vertices[1:]
        for start, end in zip(vertices, destinations):
            if start.outgoing or end.incoming:
                points.extend(_cubic(start.point, control(start, start.outgoing),
                                     control(end, end.incoming), end.point, tolerance))
            else:
                points.append(end.point)
        if outline.closed:
            points.pop()
        if len(set(points)) >= 2:
            name = outline.name.replace("|", "/") or f"Path {len(paths) + 1}"
            paths.append(CutPath(tuple(points), outline.closed,
                                 f"{name}|{outline.stroke}" if outline.stroke else name, fill=outline.fill))
    images = studio3_paths.load_images(data)
    if not paths and not images:
        raise ImportError_("The Studio3 document has no usable vector paths.")
    warnings = ["Studio3 imports stored outlines. Verify which lines should cut. "
                "Line and fill colors, registration marks and placed images are read. Layer visibility "
                "and effects are not imported."]
    return Imported(tuple(paths), *page, str(path), "Studio3 page coordinates in mm", warnings,
                    page_size_mm=page, studio3_page=True, use_document_page=True,
                    inkscape_marks=marks, inkscape_mark_error=mark_error, images=images)


def load(path, tolerance: float = CHORD_TOLERANCE_MM, *,
         page: int | None = None) -> Imported:
    """Read an SVG, DXF, Studio3, StencilCraft, or PDF file, chosen by extension.
    The paths are as drawn: a kerf is applied when the job is built (job.build)."""
    name = str(path).lower()
    if name.endswith(".svg"):
        return load_svg(path, tolerance, page=page)
    if name.endswith(".pdf"):
        return load_pdf(path, tolerance, page=page)
    if name.endswith(".ai"):
        return load_ai(path, tolerance, page=page)
    if name.endswith(".eps"):
        return load_eps(path, tolerance)
    if page is not None:
        raise ImportError_("Page selection requires an Inkscape SVG.")
    if name.endswith(".dxf"):
        return load_dxf(path, tolerance)
    if name.endswith(".studio3"):
        return load_studio3(path, tolerance)
    if name.endswith(".stencilcraft"):
        from . import stencilcraft
        return stencilcraft.load(path, tolerance)
    if name.endswith(".2mf"):
        from . import twomf
        try:
            package = twomf.read(path)
        except twomf.TwoMFError as exc:
            raise ImportError_(str(exc)) from exc
        return package_artwork(path, package, tolerance)
    raise ImportError_(f"Unsupported cut file {path}. Expected SVG, DXF, Studio3, StencilCraft, 2MF, PDF, Ai, or EPS.")


def package_artwork(path, package, tolerance=CHORD_TOLERANCE_MM):
    if package.stencilcraft is not None:
        from . import stencilcraft
        return stencilcraft.load(path, tolerance, data=package.stencilcraft)
    if package.project is not None:
        # The Cutline project keeps the layers a Studio3 document cannot.
        from . import editor_model
        project = package.project
        action = editor_model.send_action(editor_model.live_shapes(project.shapes, project.layers))
        if action is None:
            from pathlib import Path
            raise ImportError_(f"{Path(path).name} has no objects to cut.")
        return project.artwork(action)
    return load_studio3(path, tolerance, package.studio3)


def load_ai(path, tolerance: float = CHORD_TOLERANCE_MM, *, page: int | None = None) -> Imported:
    """Studio's Ai import (Business edition). Illustrator saves a PDF inside
    the file when PDF compatibility is on, which is its default."""
    from pathlib import Path
    with open(path, "rb") as source:
        if not source.read(5) == b"%PDF-":
            raise ImportError_(f"Save {Path(path).name} from Illustrator with Create PDF Compatible File on, "
                               "or export it as PDF or SVG.")
    drawing = load_pdf(path, tolerance, page=page)
    return dataclasses.replace(drawing, scale_note=drawing.scale_note.replace("PDF page", "Illustrator page", 1))


def load_eps(path, tolerance: float = CHORD_TOLERANCE_MM) -> Imported:
    """Studio's EPS import (Business edition): Ghostscript turns the file into
    a PDF cropped to its bounding box, read as any PDF page."""
    import subprocess
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as folder:
        pdf = Path(folder) / "page.pdf"
        source = str(Path(path).resolve())
        try:
            done = subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dEPSCrop", "-sDEVICE=pdfwrite",
                                   f"-sOutputFile={pdf}", "--", source], capture_output=True, text=True, timeout=120)
        except FileNotFoundError:
            raise ImportError_("Install Ghostscript (gs) to import EPS files.") from None
        except subprocess.TimeoutExpired:
            raise ImportError_(f"Ghostscript timed out while reading {Path(path).name} as EPS.") from None
        if done.returncode or not pdf.is_file():
            raise ImportError_(f"Could not read {Path(path).name} as EPS: {done.stderr.strip()[:200]}")
        drawing = load_pdf(pdf, tolerance, page=1)
    return dataclasses.replace(drawing, scale_note=drawing.scale_note.replace("PDF page", "EPS", 1))


def _poppler_document(path):
    try:
        import gi
        gi.require_version("Poppler", "0.18")
        from gi.repository import GLib, Poppler
    except (ImportError, ValueError):
        raise ImportError_("Install Poppler's GLib bindings (poppler-glib) to import PDF vectors.") from None
    from pathlib import Path
    try:
        return Poppler.Document.new_from_file(Path(path).resolve().as_uri(), None)
    except GLib.Error as error:
        raise ImportError_(f"Could not read {Path(path).name} as a PDF: {error.message}") from None


def load_pdf(path, tolerance: float = CHORD_TOLERANCE_MM, *, page: int | None = None) -> Imported:
    """Studio's PDF import (Designer edition): one page's vectors, text as
    outlines, at true size. Poppler draws the page into an SVG of exactly
    the page's size, which the SVG reader then measures like any other file.
    (pdftocairo's SVG output is not used: it lays pages on whole-point paper
    and moves or shrinks them by up to 0.2 mm.)"""
    import tempfile
    from pathlib import Path

    try:
        import cairo
    except ImportError:
        raise ImportError_("Install pycairo to import PDF vectors.") from None
    document = _poppler_document(path)
    count = document.get_n_pages()
    if page is None and count > 1:
        raise InkscapePageRequired(count, "PDF")
    page = page or 1
    if not 1 <= page <= count:
        raise ImportError_(f"Choose a page from 1 to {count}.")
    source = document.get_page(page - 1)
    width, height = source.get_size()
    with tempfile.TemporaryDirectory() as folder:
        svg = Path(folder) / "page.svg"
        surface = cairo.SVGSurface(str(svg), width, height)
        surface.set_document_unit(cairo.SVGUnit.PT)
        source.render_for_printing(cairo.Context(surface))
        surface.finish()
        drawing = load_svg(svg, tolerance)
    note = f"PDF page {page} of {count}" if count > 1 else "PDF page"
    return dataclasses.replace(drawing, scale_note=f"{note}; {drawing.scale_note}")
