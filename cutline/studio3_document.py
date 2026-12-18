"""Write Silhouette Studio 5 `.studio3` documents: any number of shapes, closed and open
paths, cubic Beziers, compound paths, a page size and the 12x12 or 12x24 mat.

A shape is a sequence of `studio3_paths.Outline` subpaths (several make a compound path) in
page millimeters, y down, with handles as offsets from their vertex, the same form
`studio3_paths.load_vectors` reads. The writer reshapes one document Silhouette Studio saved
(assets/studio3/one-polygon.studio3) and rewrites only decoded parts; docs/file-formats.md
describes them. Sections Studio derives from geometry come from studio3_derived.
"""
from __future__ import annotations

import base64
import dataclasses
import math
import numbers
import re
import secrets
import struct
from pathlib import Path

from . import studio3_derived as derived
from .studio3 import MAGIC, Studio3Error
from .studio3_paths import Outline, Vertex, encode_path

TEMPLATE = Path(__file__).parent / "assets" / "studio3" / "one-polygon.studio3"

# Offsets inside the bundled template, each checked against the bytes in _Template().
ROOT = 0x40D            # root block: 01 [u32 len]
PAGE_BLOCK = 0x44F      # page-setup block: 01 [u32 len]
PAGE_WH = 0x47D         # f32 page width, height (mm)
PAGE_ON_MAT = 0x499     # f32 x, y of the page's top-left on the mat (mm)
MEDIA_ID = 0x51B        # u32 len + ASCII media id ("auto:auto"; "" for a custom size)
LAYERS = 0x7C5          # record container: 01 [u32 len] [i32 records - 1]
RECORD = 0xA6C          # the template's Polygon record: 01 [u32 len]
MAT_MM = 304.8          # the template's mat (CAMEO 12x12in)
MATS = {"12x12": (304.8, 304.8), "12x24": (304.8, 609.6)}   # CAMEO mats, as Studio names them
ROOT_OBJ = 0x1DD4       # root object block (tag 0x1AE25): cached content bounding box
SECTIONS = 0x10         # 14 x u64 section lengths; sections follow 0x400 end to end
# Style fields in the record's properties block (it starts at RECORD + 6), measured by setting each in Studio
# 5.0.414 and diffing its save against a plain re-save (cutline#6):
LINE_RGBA = 0x12        # 4 x f32 line color, 0..1 (the template's: black)
LINE_WIDTH = 0x26       # f32 line width in mm / 100 (2 pt is 0.0070556; the template's: 0, a hairline)
FILL = 0x6C             # after the 2nd "rounded": 00 no fill, or 01 then 4 x f32 RGBA (16 more bytes)
FILL_BLOCKS = (0x5, 0xB)  # the two blocks inside the properties block that enclose FILL, each [tag][u32 len]
# Cut on/off is per line color, in the table Send's "Cut by Line Color" adds to the cut-settings map (cutline#6):
CUT_MAP = 0x1023        # cut-settings map: 01 [u32 len] [u32 mode] 00 [u32 entries - 1], entries, current key
CUT_MODE_BY_LINE = 2    # the map's mode after "Cut by Line Color" (the template's 4 is Standard)
LINE_ENTRY = TEMPLATE.parent / "line-cut-entry.bin"   # one color's entry as Studio writes it, for 000000
LINE_ENTRY_CUT = 77     # its cut byte: 01 cut, 00 don't
# Per shape, the first of the 5 bytes after the record's transform: 02 as Design saves it, 01 once cut by line color.

# IDs Studio makes fresh on every save (02 vs 03 differ only in these), with copies:
# document id x4, layer-group id x3 (one as "@surf:<id>"), Layer 1, Layer 0, root object.
TEMPLATE_IDS = (b"fe5cffb5ef24fe3207bc1c6542edf29a", b"4f3add644fbad49dc12b848045d46b59",
                b"c1ced5008a8a5eab2aa9bec043396f0e", b"2811f5184af4f9cb26c0f465289cf37e",
                b"ffeec35df565673fcc920d47a375d2b3")
TEMPLATE_ROOT_UUID = b"52e02cd0a5829d0d5971b28e78331d6b"   # in the CSV and 3 base64 sections


def _u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def _block_end(d, o):
    if d[o] != 1:
        raise Studio3Error(f"expected a block marker at {o:#x}")
    return o + 1 + _u32(d, o + 1)


def _f(v):
    try:
        v = float(v)
        if math.isfinite(v):
            return struct.pack("<f", v)
    except (TypeError, ValueError, OverflowError):
        pass
    raise Studio3Error(f"coordinate {v!r} is not a finite f32 number")


def _handle(h, flip):
    if h is None:
        return b"\x00"
    return b"\x01" + _f(h[0]) + _f(-h[1] if flip else h[1])


@dataclasses.dataclass(frozen=True)
class Style:
    """How Studio draws a shape: line color and fill as (r, g, b, a) in 0..1, line width in mm, and whether
    the cutter cuts it. Studio keeps cut per line color, so shapes sharing a line color must agree on it."""
    line_rgba: tuple = (0.0, 0.0, 0.0, 1.0)
    line_width_mm: float = 0.0
    fill_rgba: tuple | None = None
    cut: bool = True


def _real(x):
    return isinstance(x, numbers.Real) and not isinstance(x, bool)


def _rgba(c, what):
    if isinstance(c, (tuple, list)) and len(c) == 4 and all(_real(x) and 0.0 <= float(x) <= 1.0 for x in c):
        return struct.pack("<4f", *map(float, c))
    raise Studio3Error(f"{what} must be (r, g, b, a) with each value in 0..1, got {c!r}")


MAX_LINE_WIDTH_MM = 1000.0   # shortcut: Studio's own limit is unmeasured; this only keeps the f32 sane


def _style_bytes(style):
    """(line rgba, line width, fill bytes) for a Style; every value is checked here."""
    if not isinstance(style, Style):
        raise Studio3Error(f"styles must hold Style values, got {style!r}")
    w = style.line_width_mm
    if not (_real(w) and 0.0 <= float(w) <= MAX_LINE_WIDTH_MM):
        raise Studio3Error(f"line_width_mm must be a number in 0..{MAX_LINE_WIDTH_MM:g}, got {w!r}")
    w = float(w)
    if not isinstance(style.cut, bool):
        raise Studio3Error(f"cut must be True or False, got {style.cut!r}")
    fill = b"\x00" if style.fill_rgba is None else b"\x01" + _rgba(style.fill_rgba, "fill_rgba")
    return _rgba(style.line_rgba, "line_rgba"), struct.pack("<f", w / 100), fill


def _all_valid(shape):
    """True when every subpath has two vertices and every point and handle is two finite f32 values."""
    values = []
    for sp in shape:
        if len(sp.vertices) < 2:
            return False
        for v in sp.vertices:
            for xy in (v.point, v.incoming, v.outgoing):
                if xy is not None:
                    if len(xy) != 2:
                        return False
                    values += (xy[0], xy[1])
    return _packed(values) is not None


def _check_values(shape):
    """Raise for the first invalid value of the shape, in the order the shape lists them."""
    if not shape:
        raise Studio3Error("a shape needs at least one subpath")
    if _all_valid(shape):
        return
    for sp in shape:
        if len(sp.vertices) < 2:
            raise Studio3Error("a subpath needs at least two vertices")
        for v in sp.vertices:
            for xy in (v.point, v.incoming, v.outgoing):
                if xy is not None:
                    if len(xy) != 2:
                        raise Studio3Error(f"a point or handle needs two values, got {xy!r}")
                    _f(xy[0]), _f(xy[1])


def _check_shape(shape, box=None):
    """Every value is checked here, before derived code reads any of it. A caller that has already
    validated the shape passes its `box`."""
    if box is None:
        _check_values(shape)
        box = _bounds(shape)
    # The box at section 0x30 is u32 cutter units: content may run off the page's right or bottom
    # (sample 18) but not above or left of it. shortcut: Studio's handling of negative coordinates
    # is unsampled, so they are refused rather than guessed.
    x0, y0, x1, y1 = box
    if x0 < 0 or y0 < 0 or max(x1, y1) * derived.UNITS >= 2 ** 32:
        raise Studio3Error(f"shape box {x0, y0, x1, y1} mm lies outside 0 .. 2**32/{derived.UNITS} mm")


def _packed(values):
    """The values as little-endian f32 bytes, or None when any is not a finite f32 number (callers then take the
    per-value path, which raises the error)."""
    try:
        if all(map(math.isfinite, values)):
            return struct.pack(f"<{len(values)}f", *values)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _local_geometry(shape) -> bytes:
    fast = _local_geometry_fast(shape)
    return _local_geometry_slow(shape) if fast is None else fast


_VERTEX_HEAD = {(a, b): b"\x01" + struct.pack("<I", 4 + 8 + 2 + 8 * (a + b) + 3)
                for a in (0, 1) for b in (0, 1)}


def _local_geometry_fast(shape):
    values = []
    for sp in shape:
        for v in sp.vertices:
            values += (v.point[0], -v.point[1])
            for h in (v.incoming, v.outgoing):
                if h is not None:
                    values += (h[0], -h[1])
    raw = _packed(values)
    if raw is None:
        return None
    at, subs = 0, []
    for sp in shape:
        parts = []
        for v in sp.vertices:
            a, b = v.incoming is not None, v.outgoing is not None
            size = 8 + 8 * (a + b)
            parts.append(_VERTEX_HEAD[a, b])
            parts.append(raw[at:at + 8])
            parts.append(b"\x01" if a else b"\x00")
            if a:
                parts.append(raw[at + 8:at + 16])
            parts.append(b"\x01" if b else b"\x00")
            if b:
                parts.append(raw[at + 8 + 8 * a:at + 16 + 8 * a])
            parts.append(b"\x00\x00\x00")
            at += size
        body = struct.pack("<Bi", 1 if sp.closed else 0, len(sp.vertices) - 1) + b"".join(parts)
        subs.append(b"\x01" + struct.pack("<I", 4 + len(body)) + body)
    body = struct.pack("<i", len(shape) - 1) + b"".join(subs)
    return b"\x01" + struct.pack("<I", 4 + len(body)) + body


def _local_geometry_slow(shape) -> bytes:
    """The object's own geometry. Local coordinates are (x, -y) and the transform
    written next to it flips y back, which is the convention Studio itself uses."""
    subs = b""
    for sp in shape:
        verts = b"".join(
            b"\x01" + struct.pack("<I", 4 + 8 + len(hi) + len(ho) + 3) + _f(v.point[0]) + _f(-v.point[1]) + hi + ho + b"\x00" * 3
            for v in sp.vertices
            for hi, ho in [(_handle(v.incoming, True), _handle(v.outgoing, True))])
        body = struct.pack("<Bi", 1 if sp.closed else 0, len(sp.vertices) - 1) + verts
        subs += b"\x01" + struct.pack("<I", 4 + len(body)) + body
    body = struct.pack("<i", len(shape) - 1) + subs
    return b"\x01" + struct.pack("<I", 4 + len(body)) + body


def _plain(shapes):
    """Shapes in derived.py's plain form."""
    return [[(sp.closed, [(v.point[0], v.point[1], v.incoming, v.outgoing) for v in sp.vertices]) for sp in s]
            for s in shapes]


def _bounds(shape):
    """Tight box of the drawn outline (curve extremes, not handle tips), as Studio computes it."""
    return derived.bounds(_plain([shape]))


def _transform(shape, box=None) -> bytes:
    x0, y0, x1, y1 = _bounds(shape) if box is None else box
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    # 3x3 matrix mapping local (x, -y) back to page (x, y), then the box as center and
    # the two transformed half-axes, then Studio's 5 trailing bytes.
    return (struct.pack("<9f", 1, 0, 0, 0, -1, 0, 0, 0, 1)
            + struct.pack("<6f", cx, cy, hx, 0, 0, -hy))


def _require(condition, what: str) -> None:
    """A layout fact the template writer depends on. Raised as Studio3Error
    so it still runs under python -O and reaches callers as a format error."""
    if not condition:
        raise Studio3Error(f"unexpected Studio template layout: {what}")


class _Template:
    def __init__(self, path=TEMPLATE):
        with open(path, "rb") as fh:
            d = fh.read()
        if not d.startswith(MAGIC) or d[0x400:0x40D] != MAGIC:
            raise Studio3Error("template is not a silhouette05 document")
        self.d = d
        self.doc_end = 0x400 + struct.unpack_from("<Q", d, 0x10)[0]
        _require(_block_end(d, ROOT) <= self.doc_end, "root block runs past the document")
        _require(_block_end(d, PAGE_BLOCK) <= _block_end(d, ROOT), "page block runs past the root block")
        _require(d[MEDIA_ID + 4:MEDIA_ID + 4 + _u32(d, MEDIA_ID)] == b"auto:auto", "media id is not auto:auto")
        _require(struct.unpack_from("<i", d, LAYERS + 5)[0] == 2, "template must hold exactly one shape")
        self.rec_end = _block_end(d, RECORD)
        self.props = RECORD + 6                    # 00 then the properties block
        _require(d[RECORD + 5] == 0, "record header")
        self.props_end = _block_end(d, self.props)
        # the local geometry block is the properties block's last child
        self.geom = next(o for o in range(self.props + 6, self.props_end)
                         if d[o] == 1 and o + 1 + _u32(d, o + 1) == self.props_end)
        self.xform = self.props_end                # 60 bytes of floats + 5 trailing bytes
        p = self.props
        _require(struct.unpack_from("<4f", d, p + LINE_RGBA) == (0.0, 0.0, 0.0, 1.0), "line color")
        _require(struct.unpack_from("<f", d, p + LINE_WIDTH)[0] == 0.0, "line width")
        _require(d[p + FILL - 7:p + FILL] == b"rounded" and d[p + FILL] == 0, "fill style")
        for b in FILL_BLOCKS:
            _require(p + b < p + FILL < p + b + 1 + _u32(d, p + b + 1), "a fill block does not enclose FILL")
        self.path = self.xform + 65
        self.path_end = _block_end(d, self.path)
        name_at = d.index(b"\x07\x00\x00\x00Polygon", self.path_end, self.rec_end)
        self.id_at = d.index(b"\x20\x00\x00\x00", name_at) + 4
        _require(all(c in b"0123456789abcdef" for c in d[self.id_at:self.id_at + 32]), "object id is not hex")
        _require(d[self.xform + 60] == 2, "cut mode")  # the shape's cut mode (see CUT_MAP)
        _require(d[CUT_MAP] == 1 and _u32(d, CUT_MAP + 5) == 4 and _u32(d, CUT_MAP + 10) == 9, "cut map header")
        _require(self.rec_end < CUT_MAP and _block_end(d, CUT_MAP) < ROOT_OBJ, "cut map position")
        _require(d[_block_end(d, CUT_MAP) - 11:_block_end(d, CUT_MAP)] == b"\x01\x06\x00\x00\x00@cper:", "cut map tail")
        _require(d[ROOT_OBJ] == 1 and _u32(d, ROOT_OBJ + 1) == 877, "root object")
        _require(struct.unpack_from("<f", d, ROOT_OBJ + 0x2EA)[0] == 1.0, "root object scale")
        for i in TEMPLATE_IDS:
            _require(i in d[:self.doc_end], f"template id {i!r}")
        # serials: 01 + u64 right after each record's page path; must stay unique
        _require(d[self.path_end] == 1, "serial marker")
        self.serial_at = self.path_end + 1 - RECORD           # inside a record
        self.next_serial = 1 + max(struct.unpack_from("<Q", d, o)[0]
                                   for o in (self.path_end + 1, 0xA0D, 0xF9C, ROOT_OBJ + 0x315))

    def record(self, shape, serial: int, style: Style = Style(), by_line=False, box=None) -> bytes:
        d = self.d
        geom, xf, path = _local_geometry(shape), _transform(shape, box), encode_path(shape)
        head = bytearray(d[RECORD:self.geom])
        line, width, fill = _style_bytes(style)
        p = self.props - RECORD
        head[p + LINE_RGBA:p + LINE_RGBA + 16] = line
        head[p + LINE_WIDTH:p + LINE_WIDTH + 4] = width
        head[p + FILL:p + FILL + 1] = fill
        for b in FILL_BLOCKS:
            struct.pack_into("<I", head, p + b + 1, _u32(head, p + b + 1) + len(fill) - 1)
        tail = bytearray(d[self.xform + 60:self.path] + path + d[self.path_end:self.rec_end])
        id_off = self.id_at - self.path_end + (len(d[self.xform + 60:self.path]) + len(path))
        tail[id_off:id_off + 32] = secrets.token_hex(16).encode()
        if by_line:
            tail[0] = 1                          # d[self.xform + 60]: the shape's cut mode
        rec = head + geom + xf + tail
        struct.pack_into("<I", rec, 1, len(rec) - 1)                          # record length
        struct.pack_into("<I", rec, 7, self.geom - (self.props + 1) + len(fill) - 1 + len(geom))  # properties length
        serial_at = len(head) + len(geom) + len(xf) + len(d[self.xform + 60:self.path]) + len(path) + 1
        _require(rec[serial_at - 1] == 1, "serial marker in the new record")
        struct.pack_into("<Q", rec, serial_at, serial)
        return bytes(rec)


def write_document(shapes, page_mm=None, mat="12x12", styles=None, marks=None) -> bytes:
    """Return the bytes of a .studio3 document holding these shapes.

    page_mm: (width, height) in millimeters, at most the mat; None makes the page the mat's size.
    mat: "12x12" or "12x24" (CAMEO cutting mats).
    styles: one Style per shape; None draws every shape as Studio's default (black hairline, no fill, cut).
    A Style with cut=False writes Send's "Cut by Line Color" table, which turns cutting off for its line color.
    marks: Print & Cut registration marks to turn on, as (insets left, top, right, bottom, arm length,
    thickness) in mm; None leaves them off.
    """
    if mat not in MATS:
        raise Studio3Error(f"mat must be one of {sorted(MATS)}")
    try:
        w, h = page_mm if page_mm is not None else MATS[mat]
        page_mm = (float(w), float(h))
    except (TypeError, ValueError) as e:
        raise Studio3Error(f"page_mm must be (width, height) in mm, got {page_mm!r}") from e
    shapes = list(shapes)
    if not shapes:
        raise Studio3Error("at least one shape is required")
    if all(s and _all_valid(s) for s in shapes):
        # Valid shapes: one rounding pass gives every shape's box, which the checks and the records reuse.
        boxes = derived.bounds_each(_plain(shapes))
        for s, box in zip(shapes, boxes):
            _check_shape(s, box)
    else:
        boxes = [None] * len(shapes)
        for s in shapes:
            _check_shape(s)
    styles = [Style()] * len(shapes) if styles is None else list(styles)
    if len(styles) != len(shapes):
        raise Studio3Error(f"styles must have one Style per shape ({len(shapes)}), got {len(styles)}")
    for st in styles:
        _style_bytes(st)
    cut_by_color = {}
    for st in styles:
        key = _line_key(st.line_rgba)
        if cut_by_color.setdefault(key, st.cut) != st.cut:
            raise Studio3Error(f"shapes with line color {key} disagree on cut: Studio keeps one setting per line color")
    by_line = not all(cut_by_color.values())
    cut = [s for s, st in zip(shapes, styles) if st.cut]   # Studio derives cut data from these alone
    t = _Template()
    out = bytearray(t.d)
    _fresh_ids(out)
    _root_bbox(out, cut)                          # template coordinates: before any splice
    if by_line:
        _cut_by_line_color(out, cut_by_color)   # after the records' place, so RECORD still holds
    records = b"".join(t.record(s, t.next_serial + i, st, by_line, box) for i, (s, st, box) in enumerate(zip(shapes, styles, boxes)))
    out = out[:RECORD] + records + out[t.rec_end:]
    grow = len(records) - (t.rec_end - RECORD)
    struct.pack_into("<i", out, LAYERS + 5, 2 + len(shapes) - 1)
    for off in (LAYERS, ROOT):
        struct.pack_into("<I", out, off + 1, _u32(out, off + 1) + grow)
    struct.pack_into("<Q", out, SECTIONS, struct.unpack_from("<Q", out, SECTIONS)[0] + grow)
    out = _set_page(out, page_mm, mat)
    if marks is not None:
        _set_marks(out, page_mm, mat, marks)
    out = _replace_sections(out, _derived_sections(shapes, cut, page_mm, mat))
    return bytes(out)


# Registration fields, from each page-setup copy's page size (Studio 5.0.556.1 saves, 2026-12-10; the same
# offsets studio3_paths reads, there counted from the page block's content, where the size is at +0x29).
REG_FROM_SIZE = {"enabled": 0x04 - 0x29, "insets": 0x05 - 0x29, "kind": 0x15 - 0x29, "length": 0x1D - 0x29,
                 "thickness": 0x21 - 0x29}


def _set_marks(out: bytearray, page, mat, marks) -> None:
    """Turn on Studio's registration marks in all three page-setup copies. Copies 1 and 2 hold the page's
    insets; copy 3, the mat, adds the mat's extra width and height to the right and bottom insets, as every
    Studio save does."""
    *insets, length, thickness = (float(v) for v in marks)
    if len(insets) != 4 or not all(math.isfinite(v) and 0 <= v <= 100 for v in insets):
        raise Studio3Error(f"registration insets must be four values from 0 to 100 mm, got {insets!r}")
    if not (math.isfinite(length) and 0 < length <= 100 and math.isfinite(thickness) and 0 < thickness <= 10):
        raise Studio3Error(f"registration arm length {length} or thickness {thickness} out of range")
    w, h = page
    mw, mh = MATS[mat]
    for k, n in enumerate(_page_copies(out)):
        size = n - 0x31
        _require(struct.unpack_from("<2I", out, size + REG_FROM_SIZE["kind"]) == (1, 1), "registration mark kind")
        left, top, right, bottom = insets
        if k == 2:
            right, bottom = right + mw - w, bottom + mh - h
        out[size + REG_FROM_SIZE["enabled"]] = 1
        struct.pack_into("<4f", out, size + REG_FROM_SIZE["insets"], left, top, right, bottom)
        struct.pack_into("<2f", out, size + REG_FROM_SIZE["length"], length, thickness)


def _line_key(rgba) -> str:
    """Studio's name for a line color in the cut table: RRGGBB, upper-case hex (alpha is not part of it)."""
    return "".join(f"{math.floor(derived.f32(c) * 255 + 0.5):02X}" for c in rgba[:3])


def _cut_by_line_color(out: bytearray, cut_by_color: dict) -> None:
    """Send's "Cut by Line Color" table: one entry per line color, appended to the cut-settings map,
    then the map's current key names a color instead of Standard's "@cper:"."""
    entry = LINE_ENTRY.read_bytes()
    if len(entry) != 326 or entry.count(b"line:000000") != 2 or entry[LINE_ENTRY_CUT] != 1:
        raise Studio3Error(f"{LINE_ENTRY.name} is not the 000000 entry Studio wrote")
    # Studio always keeps an FF0000 entry (cut, unless a red shape says otherwise), first in its Send saves, and adds
    # it to a table that lacks one. shortcut: the other colors' order is unsampled (each sample had one); they go
    # in order of first appearance. Get a 3-color Send sample if a reader turns out to care.
    cut_by_color = {"FF0000": cut_by_color.get("FF0000", True), **cut_by_color}
    keys = list(cut_by_color)
    new = bytearray()
    for k in keys:
        e = bytearray(entry.replace(b"line:000000", b"line:" + k.encode()))
        e[LINE_ENTRY_CUT] = cut_by_color[k]
        new += e
    # The current key is the row last clicked; in each sample that was the color switched off.
    current = [k for k in keys if not cut_by_color[k]][-1]
    new += b"\x00" + struct.pack("<I", 12) + b"@line:" + current.encode()
    end = _block_end(out, CUT_MAP)
    out[end - 11:end] = new                      # replaces 01 [u32 6] "@cper:"
    grow = len(new) - 11
    struct.pack_into("<I", out, CUT_MAP + 5, CUT_MODE_BY_LINE)
    struct.pack_into("<I", out, CUT_MAP + 10, _u32(out, CUT_MAP + 10) + len(keys))
    for off in (CUT_MAP, ROOT):
        struct.pack_into("<I", out, off + 1, _u32(out, off + 1) + grow)
    struct.pack_into("<Q", out, SECTIONS, struct.unpack_from("<Q", out, SECTIONS)[0] + grow)


def _fresh_ids(out: bytearray) -> None:
    """Every per-save id gets a new random value, in every copy (same length, no shifts)."""
    for old in TEMPLATE_IDS:
        new = secrets.token_hex(16).encode()
        out[:] = out.replace(old, new)
    new = secrets.token_hex(16).encode()
    out[:] = out.replace(TEMPLATE_ROOT_UUID, new)           # the CSV copy
    old64 = base64.encodebytes(b'{"root_uuid":"' + TEMPLATE_ROOT_UUID + b'","children":{}}')
    new64 = base64.encodebytes(b'{"root_uuid":"' + new + b'","children":{}}')
    for a, b in ((old64, new64), (old64.replace(b"\n", b"\r\n"), new64.replace(b"\n", b"\r\n"))):
        out[:] = out.replace(a.rstrip(), b.rstrip())


def _root_bbox(out: bytearray, shapes) -> None:
    """Root object's cached content box, exactly as Studio writes it."""
    box = derived.root_bbox(_plain(shapes))
    out[ROOT_OBJ + derived.ROOT_BBOX_OFFSET:ROOT_OBJ + derived.ROOT_BBOX_OFFSET + len(box)] = box


def _sections(out):
    lens = [struct.unpack_from("<Q", out, SECTIONS + 8 * i)[0] for i in range(14)]
    if 0x400 + sum(lens) != len(out):
        raise Studio3Error("section table does not add up to the file size")
    o, res = 0x400, []
    for n in lens:
        res.append(bytes(out[o:o + n]))
        o += n
    return res


def _replace_sections(out: bytearray, new: dict) -> bytearray:
    """new: {header field offset: section bytes}; lengths in the header follow."""
    secs = _sections(out)
    for field, data in new.items():
        secs[(field - SECTIONS) // 8] = data
    head = bytearray(out[:0x400])
    for i, s in enumerate(secs):
        struct.pack_into("<Q", head, SECTIONS + 8 * i, len(s))
    return head + b"".join(secs)


def _derived_sections(shapes, cut, page_mm, mat) -> dict:
    """Sections Studio computes from the geometry (derived.py): cut-command streams and their
    box exactly as Studio writes them, from the shapes it cuts; preview raster and PNG thumbnail
    approximately, from every shape."""
    plain = derived.Quantized(derived._q(_plain(shapes)))
    cut = derived.Quantized(derived._q(_plain(cut)))
    s38, s40 = derived.cut_streams(cut, page_mm, mat)
    lines = derived._polylines(plain)
    return {0x20: derived.thumbnail_png(plain, polylines=lines), 0x28: derived.preview_rgb565(plain, page_mm, lines),
            0x30: derived.bbox_array(cut, page_mm, mat, len(s38)), 0x38: s38, 0x40: s40}


_MAT_NAME = re.compile(rb"\x05\x00\x00\x0012x(12|24)")


def _page_copies(out):
    """The document holds the page setup three times (one in the root block, two after it);
    each copy is found by its first mat name, the next match being the same copy's second."""
    names = [m.start() + 4 for m in _MAT_NAME.finditer(out, 0x400, 0x400 + struct.unpack_from("<Q", out, SECTIONS)[0])]
    if len(names) != 6:
        raise Studio3Error(f"expected 3 page-setup copies, found {len(names) / 2}")
    return names[0::2]


def _set_page(out: bytearray, page, mat) -> bytearray:
    """Page size and mat in all three copies, as Studio writes them: copies 1 and 2 hold the page
    centered on the mat, copy 3 the mat itself; all three carry the page's cut-margin box. Only
    copy 1 names the media; a custom size is an empty name there, 'auto:auto' elsewhere."""
    w, h = page
    mw, mh = MATS[mat]
    if not (0 < w <= mw and 0 < h <= mh):
        raise Studio3Error(f"page {w}x{h} mm does not fit the {mat} mat ({mw}x{mh} mm)")
    copies = _page_copies(out)
    _require(copies[0] + 0x6D == MEDIA_ID and copies[0] - 0x31 == PAGE_WH, "page copy offsets")
    for k, n in enumerate(copies):
        pw, ph = (w, h) if k < 2 else (mw, mh)
        struct.pack_into("<2f", out, n - 0x31, pw, ph)
        struct.pack_into("<2f", out, n - 0x15, (mw - pw) / 2, (mh - ph) / 2)
        out[n:n + 5] = out[n + 0x3A:n + 0x3F] = mat.encode()
        struct.pack_into("<2f", out, n + 5, mw + 20, mh + 40)
        media = n + 0x6D
        margin = media + 4 + _u32(out, media)
        if out[margin:margin + 2] != b"\x01\xa4":
            raise Studio3Error("page-setup copy is not laid out as expected")
        struct.pack_into("<2f", out, margin + 0x27, w - 10, h - 10)
    if struct.pack("<2f", w, h) != struct.pack("<2f", *MATS["12x12"]) or mat != "12x12":   # as stored
        old = _u32(out, MEDIA_ID)
        out = out[:MEDIA_ID] + struct.pack("<I", 0) + out[MEDIA_ID + 4 + old:]
        for off in (PAGE_BLOCK, ROOT):
            struct.pack_into("<I", out, off + 1, _u32(out, off + 1) - old)
        struct.pack_into("<Q", out, SECTIONS, struct.unpack_from("<Q", out, SECTIONS)[0] - old)
    return out


def _read_handle(d, o):
    if d[o] == 0:
        return None, o + 1
    return struct.unpack_from("<2f", d, o + 1), o + 9


def _read_page_path(d, o):
    end = _block_end(d, o)
    o += 5
    n_sub = struct.unpack_from("<i", d, o)[0] + 1
    o += 4
    subs = []
    for _ in range(n_sub):
        size, closed, n = struct.unpack_from("<IBi", d, o)
        stop, o = o + size, o + 9
        verts = []
        for _ in range(n + 1):
            x, y = struct.unpack_from("<2f", d, o)
            hi, o = _read_handle(d, o + 8)
            ho, o = _read_handle(d, o)
            verts.append(Vertex((x, y), hi, ho))
        if o != stop:
            raise Studio3Error(f"subpath size mismatch at {o:#x}")
        subs.append(Outline("Polygon", bool(closed), tuple(verts)))
    if o != end:
        raise Studio3Error(f"path size mismatch at {o:#x}")
    return tuple(subs)


def read_document(data: bytes):
    """(page_mm, shapes): walks the record container the way write_document lays it out.
    Records with no geometry (Studio's layer records) are skipped."""
    if not data.startswith(MAGIC) or len(data) < 0x400:
        raise Studio3Error("not a silhouette05 document")
    _sections(data)                               # refuses a truncated file
    try:
        return _read_records(data)
    except (struct.error, IndexError) as e:
        raise Studio3Error(f"document is not laid out as write_document writes it: {e}") from e


def _read_records(data):
    page = struct.unpack_from("<2f", data, PAGE_WH)
    layers = LAYERS + _u32(data, MEDIA_ID) - len(b"auto:auto")   # the media id moves what follows
    end = _block_end(data, layers)
    n = struct.unpack_from("<i", data, layers + 5)[0] + 1
    o, shapes = layers + 9, []
    for _ in range(n):
        rec_end = _block_end(data, o)
        props_end = _block_end(data, o + 6)
        subs = _read_page_path(data, props_end + 65)
        if subs:
            shapes.append(subs)
        o = rec_end
    if o != end:
        raise Studio3Error(f"record container ends at {end:#x}, records at {o:#x}")
    return page, shapes
