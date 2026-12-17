"""Sheet, card and grid geometry in millimeters.

Everything here works in mm with the origin at the **top-left of the sheet**,
x to the right and y down, which is the convention both the PDF and Silhouette
Studio use.  The conversion to the cutter's own axes happens once, at the
protocol boundary in `graphtec.py`, and nowhere else.

Two layout engines live here, because there are two different things a cut
template can have to line up with:

`scm_layout`
    The Silhouette Card Maker algorithm, reimplemented from its
    `page_manager.py` (`select_best_margins` / `compute_card_positions` /
    `generate_layout`).  It works in integer pixels at a fixed ppi, which is
    what makes its output reproducible, and it refuses a layout rather than
    quietly returning one that fouls a registration mark.  Our implementation
    reproduces every published number in SCM's own `layouts.json` exactly -
    see `tests/test_geometry.py::test_matches_scm_published_layouts`, which is
    the test that matters most in this project.

`centered_layout`
    A grid centered on the whole sheet, the way most card-printing tools lay
    out a page.  Use this when the sheet came out of such a tool, because
    then the cut has to match the print that exists, not the print we would
    have preferred.

The two do not agree, and they are not meant to: SCM centers cards in a
*usable area* inset from the paper edge and spaces them by a fixed 1.25 mm,
while the centered grid sits on the *whole sheet* and takes bleed, gap
and margin from the user.  `cutline` therefore always records which engine
produced a template, and `verify.py` refuses to cut a template against a
mismatched sheet.
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
import itertools
import math

from . import _native

# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------

MM_PER_INCH = 25.4

# SCM works in integer pixels at 300 ppi; that quantization is part of the
# algorithm's output, not an implementation detail, so it is reproduced.
SCM_PPI = 300

# SCM: page_manager.generate_layout, CARD_DISTANCE = "1.25mm".  The gap
# between adjacent card faces; the usable bleed is half of it.
SCM_CARD_DISTANCE_MM = 1.25


def mm_to_px(mm: float, ppi: int = SCM_PPI) -> int:
    """SCM's `size_convert.size_to_pixel` for a mm value."""
    return round(mm / MM_PER_INCH * ppi)


def px_to_mm(px: float, ppi: int = SCM_PPI) -> float:
    return px * MM_PER_INCH / ppi


# --------------------------------------------------------------------------
# Sheets and cards
# --------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Sheet:
    """A paper size, stored portrait (width <= height).

    `printable` says whether an ordinary desktop printer can feed it. A
    sheet the Cameo could happily cut is no use if it cannot be printed, so
    the recommendations filter on this rather than offering a layout that
    cannot exist.
    """

    name: str
    portrait_width_mm: float
    portrait_height_mm: float
    printable: bool = True
    # Whether the card stock this suite uses is actually sold in this size.
    # ProxyJak comes in Letter and A4 and nothing else, so a layout on any
    # other sheet is a layout for paper that cannot be bought - which is
    # worse than no recommendation, because it reads like advice.
    stocked: bool = False

    def size(self, portrait: bool = True) -> tuple[float, float]:
        w, h = self.portrait_width_mm, self.portrait_height_mm
        return (w, h) if portrait else (h, w)


# Letter and A4 are the two the printer in this suite is set up for.  Legal and
# Tabloid are here because SCM supports them and the geometry is free, but
# nothing downstream has been tested on them.
SHEETS: dict[str, Sheet] = {
    "Letter": Sheet("Letter", 215.9, 279.4, stocked=True),
    "A4": Sheet("A4", 210.0, 297.0, stocked=True),
    "Legal": Sheet("Legal", 215.9, 355.6),
    # Desktop printers stop well short of Tabloid; it is here because the
    # Cameo can cut it and someone may print elsewhere.
    "Tabloid": Sheet("Tabloid", 279.4, 431.8, printable=False),
    "A3": Sheet("A3", 297.0, 420.0, printable=False),
    "Arch B": Sheet("Arch B", 304.8, 457.2, printable=False),
}


def match_sheet(dimensions: tuple[float, float]) -> tuple[str, bool] | None:
    """Recognize a named paper size and orientation from measured millimeters."""
    for paper in SHEETS.values():
        for portrait in (True, False):
            if all(abs(a - b) <= 0.1 for a, b in zip(dimensions, paper.size(portrait))):
                return paper.name, portrait
    return None


@dataclasses.dataclass(frozen=True)
class Card:
    """A card face.  `radius_mm` is the printed corner radius."""

    name: str
    width_mm: float
    height_mm: float
    radius_mm: float = 3.0


# Sizes and radii from SCM's layouts.json `card_sizes`.  "standard" is the
# 63x88 trading-card face.
CARDS: dict[str, Card] = {
    "standard": Card("standard", 63.0, 88.0, 3.0),
    "poker": Card("poker", 63.5, 88.9, 3.0),
    "japanese": Card("japanese", 59.0, 86.0, 1.0),
    "tarot": Card("tarot", 70.0, 120.0, 3.0),
    "catan": Card("catan", 54.0, 80.0, 3.0),
    "euro_mini": Card("euro_mini", 44.0, 68.0, 3.0),
    "american_mini": Card("american_mini", 41.0, 63.0, 3.0),
}

def card_label(name: str) -> str:
    """What a picker shows: "Standard (63 × 88 mm)"."""
    card = CARDS[name]
    return f"{name.replace('_', ' ').capitalize()} ({card.width_mm:g} × {card.height_mm:g} mm)"


# Other common names for them, so a user can say either.
CARD_ALIASES = {"mtg": "standard", "euro_poker": "standard", "mini_euro": "euro_mini"}


class UnknownName(KeyError, ValueError):
    """A card, sheet, cutter or preset name that is not known.

    It is a KeyError for lookups and a ValueError for callers that report bad
    input, and it reads as its message without KeyError's quotes."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


def card(name: str) -> Card:
    key = CARD_ALIASES.get(name.lower(), name.lower())
    if key not in CARDS:
        raise UnknownName(
            f"unknown card size {name!r}; known: {', '.join(sorted(CARDS))}")
    return CARDS[key]


def sheet(name: str) -> Sheet:
    for key, value in SHEETS.items():
        if key.lower() == name.lower():
            return value
    raise UnknownName(
        f"unknown sheet {name!r}; known: {', '.join(SHEETS)}")


# --------------------------------------------------------------------------
# A laid-out grid
# --------------------------------------------------------------------------

def cubic_point(p0, c1, c2, p3, t: float) -> tuple[float, float]:
    """The point at *t* on the cubic Bezier from p0 to p3 with controls c1, c2."""
    u = 1 - t
    a, b, c, d = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
    return (a * p0[0] + b * c1[0] + c * c2[0] + d * p3[0],
            a * p0[1] + b * c1[1] + c * c2[1] + d * p3[1])


@dataclasses.dataclass(frozen=True)
class Rect:
    """An axis-aligned rectangle in mm, top-left origin."""

    x: float
    y: float
    w: float
    h: float

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    def grown(self, by: float) -> "Rect":
        return Rect(self.x - by, self.y - by, self.w + 2 * by, self.h + 2 * by)

    def overlaps(self, other: "Rect", tol: float = 1e-9) -> bool:
        return (self.x < other.x2 - tol and other.x < self.x2 - tol
                and self.y < other.y2 - tol and other.y < self.y2 - tol)

    @classmethod
    def around(cls, points) -> "Rect":
        """The smallest rectangle holding every (x, y) in *points*."""
        min_x, min_y, max_x, max_y = points_bounds(points)
        return cls(min_x, min_y, max_x - min_x, max_y - min_y)


# How each layout engine is named to a person, rather than by its id.
ENGINE_NAMES = {"scm": "Card Maker layout", "centered": "centered grid", "imported": "from the file"}


@dataclasses.dataclass(frozen=True)
class Grid:
    """Where every card face sits on one sheet.

    `cards` is in reading order: left to right, then top to bottom, which is
    the order a print layout fills slots and the order the cut is
    emitted in unless a cut strategy reorders it.
    """

    engine: str                 # "scm" or "centered"
    sheet_name: str
    portrait: bool
    sheet_w_mm: float
    sheet_h_mm: float
    card: Card
    cols: int
    rows: int
    cards: tuple[Rect, ...]
    card_distance_mm: float
    # The largest registration-mark arm length that still clears the grid.
    # SCM reports this per layout; it is advisory, not a constraint.
    max_mark_length_mm: float

    @property
    def count(self) -> int:
        return len(self.cards)

    @property
    def bounds(self) -> Rect:
        """The bounding box of every card face (not including bleed)."""
        x = min(c.x for c in self.cards)
        y = min(c.y for c in self.cards)
        return Rect(x, y,
                    max(c.x2 for c in self.cards) - x,
                    max(c.y2 for c in self.cards) - y)

    def describe(self) -> str:
        o = "portrait" if self.portrait else "landscape"
        layout = ENGINE_NAMES.get(self.engine, self.engine)
        return (f"{self.cols}x{self.rows} = {self.count} {self.card.name} cards "
                f"on {self.sheet_name} {o} ({layout})")


# --------------------------------------------------------------------------
# Engine 1: Silhouette Card Maker
# --------------------------------------------------------------------------

def _scm_grid_fit(usable_px: int, card_px: int, bleed_px: int) -> int:
    """SCM `page_manager.compute_grid_fit`.

    Bleed may hang off the usable area; only the card faces have to be inside
    it, hence the `+ bleed` on the numerator.
    """
    if usable_px <= 0:
        return 0
    return max(0, math.floor((usable_px + bleed_px) / (card_px + bleed_px)))


def _scm_best_margins(page_w: int, page_h: int, card_w: int, card_h: int,
                      bleed: int, inset: int, corner_len: int):
    """SCM `page_manager.select_best_margins`, in integer pixels.

    The corner rule: a layout is invalid when the grid comes within
    `corner_len` of the inset boundary on *both* axes at once, because that is
    the square region a registration mark occupies.  Clearing one axis is
    enough, which is why the three margin strategies and the two
    shrink-one-axis candidates exist.
    """
    strategies = (
        (inset, inset),                 # minimal margins
        (inset + corner_len, inset),    # clear the corners horizontally
        (inset, inset + corner_len),    # clear the corners vertically
    )
    best = None
    best_count = 0

    def record(cols, rows, mx, my, uw, uh):
        nonlocal best, best_count
        if cols <= 0 or rows <= 0:
            return
        grid_w = cols * card_w + (cols + 1) * bleed
        grid_h = rows * card_h + (rows + 1) * bleed
        gap_x = mx + (uw - grid_w) / 2 - inset
        gap_y = my + (uh - grid_h) / 2 - inset
        if gap_x < corner_len and gap_y < corner_len:
            return
        if cols * rows > best_count:
            best_count = cols * rows
            best = (cols, rows, mx, my, uw, uh)

    for mx, my in strategies:
        uw, uh = page_w - 2 * mx, page_h - 2 * my
        max_cols = _scm_grid_fit(uw, card_w, bleed)
        max_rows = _scm_grid_fit(uh, card_h, bleed)
        if max_cols == 0 or max_rows == 0:
            continue
        record(max_cols, max_rows, mx, my, uw, uh)
        cols_clear = max(0, math.floor(
            (uw - bleed - 2 * (corner_len - mx + inset)) / (card_w + bleed)))
        rows_clear = max(0, math.floor(
            (uh - bleed - 2 * (corner_len - my + inset)) / (card_h + bleed)))
        record(cols_clear, max_rows, mx, my, uw, uh)
        record(max_cols, rows_clear, mx, my, uw, uh)

    if best is None:
        raise LayoutImpossible(
            "No layout fits without a card or its bleed intruding into a "
            "registration-mark corner zone.")
    return best


class LayoutImpossible(ValueError):
    """Raised instead of returning a layout that fouls a registration mark."""


def scm_layout(sheet_name: str = "Letter", card_name: str = "standard",
               portrait: bool | None = None, inset_mm: float = 10.0,
               probe_length_mm: float = 5.0,
               card_distance_mm: float = SCM_CARD_DISTANCE_MM,
               ppi: int = SCM_PPI) -> Grid:
    """Lay out a sheet the way Silhouette Card Maker does.

    `portrait=None` tries both and keeps whichever fits more cards, which is
    SCM's "orientation optimization".  `probe_length_mm` is the mark arm
    length used *while choosing* the layout (SCM's default 5 mm); the longest
    arm the chosen layout can actually carry comes back as
    `Grid.max_mark_length_mm`.

    Raises `LayoutImpossible` when nothing fits clear of the marks.
    """
    sh = sheet(sheet_name)
    cd = card(card_name)

    candidates = [True, False] if portrait is None else [portrait]
    best: Grid | None = None
    for is_portrait in candidates:
        try:
            grid = _scm_layout_one(sh, cd, is_portrait, inset_mm,
                                   probe_length_mm, card_distance_mm, ppi)
        except LayoutImpossible:
            continue
        # More cards wins; a tie goes to the first orientation tried, so that
        # an explicit request is never silently flipped.
        if best is None or grid.count > best.count:
            best = grid
    if best is None:
        raise LayoutImpossible(
            f"No {card_name} layout fits on {sheet_name} with a {inset_mm} mm "
            f"registration inset.")
    return best


def _scm_layout_one(sh: Sheet, cd: Card, portrait: bool, inset_mm: float,
                    probe_length_mm: float, card_distance_mm: float,
                    ppi: int) -> Grid:
    # SCM stores paper landscape and swaps for portrait; card dimensions are
    # never swapped, so a "rotated" card layout is expressed by the page
    # orientation rather than by turning the cards.
    page_w_mm, page_h_mm = sh.size(portrait)
    page_w = mm_to_px(page_w_mm, ppi)
    page_h = mm_to_px(page_h_mm, ppi)
    card_w = mm_to_px(cd.width_mm, ppi)
    card_h = mm_to_px(cd.height_mm, ppi)
    bleed = mm_to_px(card_distance_mm, ppi)
    inset = mm_to_px(inset_mm, ppi)
    corner_len = mm_to_px(probe_length_mm, ppi)

    cols, rows, mx, my, uw, uh = _scm_best_margins(
        page_w, page_h, card_w, card_h, bleed, inset, corner_len)

    grid_w = cols * card_w + (cols + 1) * bleed
    grid_h = rows * card_h + (rows + 1) * bleed
    start_x = round(mx + (uw - grid_w) / 2 + bleed)
    start_y = round(my + (uh - grid_h) / 2 + bleed)

    cards = tuple(
        Rect(px_to_mm(start_x + c * (card_w + bleed), ppi),
             px_to_mm(start_y + r * (card_h + bleed), ppi),
             px_to_mm(card_w, ppi), px_to_mm(card_h, ppi))
        for r in range(rows) for c in range(cols))

    # SCM: the longest arm that still leaves one card-distance of slack
    # between the mark and the nearest card.
    max_len_px = max(0, max(start_x - inset, start_y - inset) - bleed)

    return Grid(
        engine="scm", sheet_name=sh.name, portrait=portrait,
        sheet_w_mm=page_w_mm, sheet_h_mm=page_h_mm, card=cd,
        cols=cols, rows=rows, cards=cards,
        card_distance_mm=card_distance_mm,
        max_mark_length_mm=round(px_to_mm(max_len_px, ppi), 2),
    )


# --------------------------------------------------------------------------
# Engine 2: centered grid
# --------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class CenteredGridSettings:
    """The centered-grid layout settings that move the cards.

    `rotation` "auto" picks whichever of upright or side-on fits more cards.
    """

    card_w_mm: float = 63.0
    card_h_mm: float = 88.0
    bleed_mm: float = 1.0
    gap_mm: float = 0.0
    margin_mm: float = 4.0
    cols: int = 0               # 0 means "as many as fit"
    rows: int = 0
    rotation: str = "auto"      # auto | upright | rotated
    # 3.2 mm, not the 3 mm that Silhouette Card Maker uses. Cutting a sheet
    # printed with 3.2 mm corners to a 3 mm radius leaves a visibly different
    # corner from the printed guide.
    corner_radius_mm: float = 3.2


def centered_layout(sheet_name: str = "Letter", portrait: bool = False,
                    settings: CenteredGridSettings | None = None) -> Grid:
    """A grid centered on the **whole sheet**, not on an inset usable area,
    with each card face `bleed` inside its slot.
    """
    s = settings or CenteredGridSettings()
    sh = sheet(sheet_name)
    W, H = sh.size(portrait)

    def fit(cw: float, ch: float):
        sw, sh_ = cw + 2 * s.bleed_mm, ch + 2 * s.bleed_mm
        cols = s.cols if s.cols > 0 else max(1, math.floor(
            (W - 2 * s.margin_mm + s.gap_mm) / (sw + s.gap_mm)))
        rows = s.rows if s.rows > 0 else max(1, math.floor(
            (H - 2 * s.margin_mm + s.gap_mm) / (sh_ + s.gap_mm)))
        gw = cols * sw + (cols - 1) * s.gap_mm
        gh = rows * sh_ + (rows - 1) * s.gap_mm
        # The grid may reach to within `edge` of the paper.
        edge = 2 * min(s.margin_mm, 3)
        fits = gw <= W - edge + 0.01 and gh <= H - edge + 0.01
        return dict(cw=cw, ch=ch, sw=sw, sh=sh_, cols=cols, rows=rows,
                    per=cols * rows, gw=gw, gh=gh, fits=fits)

    up = fit(s.card_w_mm, s.card_h_mm)
    side = fit(s.card_h_mm, s.card_w_mm)
    use_side = (s.rotation == "rotated"
                or (s.rotation == "auto" and side["fits"]
                    and (not up["fits"] or side["per"] > up["per"])))
    g = side if use_side else up

    x0 = (W - g["gw"]) / 2
    y0 = (H - g["gh"]) / 2
    cards = tuple(
        Rect(x0 + c * (g["sw"] + s.gap_mm) + s.bleed_mm,
             y0 + r * (g["sh"] + s.gap_mm) + s.bleed_mm,
             g["cw"], g["ch"])
        for r in range(g["rows"]) for c in range(g["cols"]))

    # The face presented to the cutter, which is the card turned on its side
    # when the sheet is laid out that way.
    face = Card(f"{s.card_w_mm:g}x{s.card_h_mm:g}",
                g["cw"], g["ch"], s.corner_radius_mm)

    return Grid(
        engine="centered", sheet_name=sh.name, portrait=portrait,
        sheet_w_mm=W, sheet_h_mm=H, card=face,
        cols=g["cols"], rows=g["rows"], cards=cards,
        card_distance_mm=s.gap_mm + 2 * s.bleed_mm,
        # A centered grid has no arm limit of its own; report the slack that exists.
        max_mark_length_mm=round(max(0.0, min(x0, y0)), 2),
    )


# --------------------------------------------------------------------------
# 2D polyline and polygon kernels (pure-Python with optional Rust native core)
# --------------------------------------------------------------------------

# Minimum vertex count where ctypes marshaling pays off over a Python loop.
_NATIVE_POINT_THRESHOLD = 32

# The geometry entry points return 0 (or -1 for point_in_polygon) on a null
# pointer, a count mismatch, or a caught panic.
_GEOMETRY_STATUS = {
    0: "the native library rejected the input",
    -1: "the native library hit an internal error",
}

_bound_lib: object | None = None
_bound_ok: bool = False


def _native_geometry() -> ctypes.CDLL | None:
    """Return the bound native library when available and compatible."""
    lib = _native.load()
    if lib is None:
        return None
    global _bound_lib, _bound_ok
    if lib is not _bound_lib:
        _bound_lib = lib
        _bound_ok = False
        try:
            c_dptr = ctypes.POINTER(ctypes.c_double)
            c_u8ptr = ctypes.POINTER(ctypes.c_uint8)
            c_u32ptr = ctypes.POINTER(ctypes.c_uint32)

            lib.cutline_geom_polyline_length.argtypes = [c_dptr, ctypes.c_size_t, ctypes.c_int32]
            lib.cutline_geom_polyline_length.restype = ctypes.c_double

            lib.cutline_geom_signed_area.argtypes = [c_dptr, ctypes.c_size_t]
            lib.cutline_geom_signed_area.restype = ctypes.c_double

            lib.cutline_geom_point_in_polygon.argtypes = [
                ctypes.c_double, ctypes.c_double, c_dptr, ctypes.c_size_t,
            ]
            lib.cutline_geom_point_in_polygon.restype = ctypes.c_int32

            lib.cutline_geom_points_in_polygon.argtypes = [
                c_dptr, ctypes.c_size_t, c_dptr, ctypes.c_size_t, c_u8ptr,
            ]
            lib.cutline_geom_points_in_polygon.restype = ctypes.c_int32

            lib.cutline_geom_point_to_segment_distance.argtypes = [
                ctypes.c_double, ctypes.c_double,
                ctypes.c_double, ctypes.c_double,
                ctypes.c_double, ctypes.c_double,
            ]
            lib.cutline_geom_point_to_segment_distance.restype = ctypes.c_double

            lib.cutline_geom_point_to_polyline_distance.argtypes = [
                ctypes.c_double, ctypes.c_double, c_dptr, ctypes.c_size_t, ctypes.c_int32,
            ]
            lib.cutline_geom_point_to_polyline_distance.restype = ctypes.c_double

            lib.cutline_geom_simplify_polyline.argtypes = [
                c_dptr, ctypes.c_size_t, ctypes.c_double, ctypes.c_int32, c_u32ptr, ctypes.c_size_t,
            ]
            lib.cutline_geom_simplify_polyline.restype = ctypes.c_size_t

            lib.cutline_geom_bounds.argtypes = [c_dptr, ctypes.c_size_t, c_dptr]
            lib.cutline_geom_bounds.restype = ctypes.c_int32

            lib.cutline_geom_batch_bounds.argtypes = [
                c_dptr, ctypes.c_size_t, c_u32ptr, ctypes.c_size_t, c_dptr,
            ]
            lib.cutline_geom_batch_bounds.restype = ctypes.c_int32

            _bound_ok = True
        except AttributeError:
            _bound_ok = False
    return lib if _bound_ok else None


def _as_point_sequence(points):
    return points if isinstance(points, (list, tuple)) else tuple(points)


def _pack_points(points, expected_count: int) -> array.array:
    flat = array.array("d", itertools.chain.from_iterable(points))
    if len(flat) != 2 * expected_count:
        raise ValueError("each point must be a 2D (x, y) pair")
    return flat


def _double_ptr(buf: array.array):
    return (ctypes.c_double * len(buf)).from_buffer(buf)


def _py_polyline_length(points, closed: bool = False) -> float:
    n = len(points)
    if n < 2:
        return 0.0
    total = 0.0
    px, py = points[0]
    for i in range(1, n):
        qx, qy = points[i]
        total += math.hypot(qx - px, qy - py)
        px, py = qx, qy
    if closed:
        fx, fy = points[0]
        total += math.hypot(fx - px, fy - py)
    return total


def polyline_length(points, closed: bool = False) -> float:
    """Return total Euclidean length of a 2D polyline."""
    pts = _as_point_sequence(points)
    n = len(pts)
    if n < 2:
        return 0.0
    if n >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = _pack_points(pts, n)
            return float(lib.cutline_geom_polyline_length(
                _double_ptr(flat), n, 1 if closed else 0))
    return _py_polyline_length(pts, closed)


def _py_signed_polygon_area(points) -> float:
    n = len(points)
    if n < 3:
        return 0.0
    acc = 0.0
    ax, ay = points[0]
    for i in range(1, n):
        bx, by = points[i]
        acc += ax * by - bx * ay
        ax, ay = bx, by
    fx, fy = points[0]
    acc += ax * fy - fx * ay
    return 0.5 * acc


def signed_polygon_area(points) -> float:
    """Return the signed shoelace area of a 2D polygon (positive for CW in y-down)."""
    pts = _as_point_sequence(points)
    n = len(pts)
    if n < 3:
        return 0.0
    if n >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = _pack_points(pts, n)
            return float(lib.cutline_geom_signed_area(_double_ptr(flat), n))
    return _py_signed_polygon_area(pts)


def polygon_area(points) -> float:
    """Return the unsigned area of a 2D polygon."""
    return abs(signed_polygon_area(points))


def _py_point_in_polygon(point, polygon) -> bool:
    n = len(polygon)
    if n < 3:
        return False
    px, py = point
    inside = False
    ax, ay = polygon[-1]
    for bx, by in polygon:
        if (ay > py) != (by > py):
            if px < ax + (py - ay) / (by - ay) * (bx - ax):
                inside = not inside
        ax, ay = bx, by
    return inside


def point_in_polygon(point, polygon) -> bool:
    """Return True if *point* lies inside *polygon* by the even-odd rule."""
    poly = _as_point_sequence(polygon)
    n = len(poly)
    if n < 3:
        return False
    if n >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = _pack_points(poly, n)
            inside = lib.cutline_geom_point_in_polygon(
                float(point[0]), float(point[1]), _double_ptr(flat), n)
            if inside < 0:
                _native.raise_status("Point in polygon", inside, _GEOMETRY_STATUS)
            return bool(inside)
    return _py_point_in_polygon(point, poly)


def _py_points_in_polygon(points, polygon) -> tuple[bool, ...]:
    if len(polygon) < 3:
        return (False,) * len(points)
    min_x, min_y, max_x, max_y = _py_points_bounds(polygon)
    out = []
    for pt in points:
        x, y = pt
        if x < min_x or x > max_x or y < min_y or y > max_y:
            out.append(False)
        else:
            out.append(_py_point_in_polygon(pt, polygon))
    return tuple(out)


def points_in_polygon(points, polygon) -> tuple[bool, ...]:
    """Batch even-odd point-in-polygon query for a sequence of query points."""
    queries = _as_point_sequence(points)
    poly = _as_point_sequence(polygon)
    n_q = len(queries)
    n_p = len(poly)
    if n_q == 0:
        return ()
    if n_p < 3:
        return (False,) * n_q
    if n_q * n_p >= _NATIVE_POINT_THRESHOLD or n_q >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            q_flat = _pack_points(queries, n_q)
            p_flat = _pack_points(poly, n_p)
            out = (ctypes.c_uint8 * n_q)()
            if not lib.cutline_geom_points_in_polygon(
                    _double_ptr(q_flat), n_q, _double_ptr(p_flat), n_p, out):
                _native.raise_status("Points in polygon", 0, _GEOMETRY_STATUS)
            return tuple(bool(v) for v in out)
    return _py_points_in_polygon(queries, poly)


def _py_point_to_segment_distance(point, a, b) -> float:
    px, py = point
    ax, ay = a
    bx, by = b
    dx = bx - ax
    dy = by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / length_sq
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_to_segment_distance(point, a, b) -> float:
    """Return the Euclidean distance from *point* to segment *a*..*b*."""
    return _py_point_to_segment_distance(point, a, b)


def _py_point_to_polyline_distance(point, points, closed: bool = False) -> float:
    n = len(points)
    if n == 0:
        raise ValueError("points must not be empty")
    px, py = point
    if n == 1:
        return math.hypot(px - points[0][0], py - points[0][1])
    best = math.inf
    ax, ay = points[0]
    for i in range(1, n):
        bx, by = points[i]
        d = _py_point_to_segment_distance((px, py), (ax, ay), (bx, by))
        if d < best:
            best = d
        ax, ay = bx, by
    if closed:
        d = _py_point_to_segment_distance((px, py), (ax, ay), points[0])
        if d < best:
            best = d
    return best


def point_to_polyline_distance(point, points, closed: bool = False) -> float:
    """Return the minimum Euclidean distance from *point* to a polyline."""
    pts = _as_point_sequence(points)
    n = len(pts)
    if n == 0:
        raise ValueError("points must not be empty")
    if n >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = _pack_points(pts, n)
            dist = float(lib.cutline_geom_point_to_polyline_distance(
                float(point[0]), float(point[1]),
                _double_ptr(flat), n, 1 if closed else 0))
            if not math.isnan(dist):
                return dist
    return _py_point_to_polyline_distance(point, pts, closed)


def _py_simplify_line(points, tolerance: float) -> tuple[tuple[float, float], ...]:
    keep = {0, len(points) - 1}
    work = [(0, len(points) - 1)]
    while work:
        start, end = work.pop()
        if end <= start + 1:
            continue
        ax, ay = points[start]
        bx, by = points[end]
        dx = bx - ax
        dy = by - ay
        length_sq = dx * dx + dy * dy
        split = start
        best_dist = tolerance
        for index in range(start + 1, end):
            x, y = points[index]
            along = ((x - ax) * dx + (y - ay) * dy) / length_sq if length_sq else 0.0
            if along < 0.0:
                along = 0.0
            elif along > 1.0:
                along = 1.0
            error = math.hypot(x - ax - along * dx, y - ay - along * dy)
            if error > best_dist:
                split = index
                best_dist = error
        if split != start:
            keep.add(split)
            work.append((start, split))
            work.append((split, end))
    return tuple((float(points[i][0]), float(points[i][1])) for i in sorted(keep))


def _py_simplify_polyline(
    points, tolerance: float, *, closed: bool = False
) -> tuple[tuple[float, float], ...]:
    pts = tuple((float(p[0]), float(p[1])) for p in points)
    if len(pts) < 3:
        return pts
    if closed:
        split = max(range(1, len(pts)), key=lambda i: math.hypot(pts[i][0] - pts[0][0], pts[i][1] - pts[0][1]))
        first = _py_simplify_line(pts[:split + 1], tolerance)
        second = _py_simplify_line(pts[split:] + pts[:1], tolerance)
        return tuple(first[:-1] + second[:-1])
    return _py_simplify_line(pts, tolerance)


def simplify_polyline(
    points, tolerance: float, *, closed: bool = False
) -> tuple[tuple[float, float], ...]:
    """Simplify a 2D polyline using Douglas-Peucker with point-to-segment distance."""
    pts = _as_point_sequence(points)
    n = len(pts)
    if n < 3:
        return tuple((float(p[0]), float(p[1])) for p in pts)
    if n >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = _pack_points(pts, n)
            out_idx = (ctypes.c_uint32 * n)()
            count = int(lib.cutline_geom_simplify_polyline(
                _double_ptr(flat), n, float(tolerance),
                1 if closed else 0, out_idx, n))
            if count == 0:
                _native.raise_status("Polyline simplification", 0, _GEOMETRY_STATUS)
            return tuple((float(pts[i][0]), float(pts[i][1])) for i in out_idx[:count])
    return _py_simplify_polyline(pts, tolerance, closed=closed)


def _py_points_bounds(points) -> tuple[float, float, float, float]:
    it = iter(points)
    try:
        x0, y0 = next(it)
    except StopIteration:
        raise ValueError("points must not be empty") from None
    min_x = max_x = float(x0)
    min_y = max_y = float(y0)
    for x, y in it:
        fx, fy = float(x), float(y)
        if fx < min_x:
            min_x = fx
        elif fx > max_x:
            max_x = fx
        if fy < min_y:
            min_y = fy
        elif fy > max_y:
            max_y = fy
    return min_x, min_y, max_x, max_y


def points_bounds(points) -> tuple[float, float, float, float]:
    """Return (min_x, min_y, max_x, max_y) for a non-empty sequence of (x, y) points."""
    pts = _as_point_sequence(points)
    n = len(pts)
    if n == 0:
        raise ValueError("points must not be empty")
    if n >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = _pack_points(pts, n)
            out = (ctypes.c_double * 4)()
            if not lib.cutline_geom_bounds(_double_ptr(flat), n, out):
                _native.raise_status("Point bounds", 0, _GEOMETRY_STATUS)
            return (out[0], out[1], out[2], out[3])
    return _py_points_bounds(pts)


def _py_batch_bounds(polylines) -> tuple[Rect, ...]:
    out = []
    for poly in polylines:
        min_x, min_y, max_x, max_y = _py_points_bounds(poly)
        out.append(Rect(min_x, min_y, max_x - min_x, max_y - min_y))
    return tuple(out)


def batch_bounds(polylines) -> tuple[Rect, ...]:
    """Return bounding Rects for a sequence of non-empty polylines."""
    polys = tuple(_as_point_sequence(p) for p in polylines)
    n_polys = len(polys)
    if n_polys == 0:
        return ()
    total_pts = 0
    for p in polys:
        n = len(p)
        if n == 0:
            raise ValueError("points must not be empty")
        total_pts += n
    if total_pts >= _NATIVE_POINT_THRESHOLD:
        lib = _native_geometry()
        if lib is not None:
            flat = array.array("d", (c for p in polys for pt in p for c in pt))
            if len(flat) != 2 * total_pts:
                raise ValueError("each point must be a 2D (x, y) pair")
            counts = (ctypes.c_uint32 * n_polys)(*(len(p) for p in polys))
            out = (ctypes.c_double * (4 * n_polys))()
            if not lib.cutline_geom_batch_bounds(
                    _double_ptr(flat), total_pts, counts, n_polys, out):
                _native.raise_status("Batch bounds", 0, _GEOMETRY_STATUS)
            return tuple(
                Rect(out[4 * i], out[4 * i + 1],
                     out[4 * i + 2] - out[4 * i],
                     out[4 * i + 3] - out[4 * i + 1])
                for i in range(n_polys)
            )
    return _py_batch_bounds(polys)
