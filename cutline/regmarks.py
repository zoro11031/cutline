"""Silhouette optical registration marks: geometry, scan window, clearances.

The cutter does not read a template.  It reads three (or four) printed marks
with an optical sensor, decides where the sheet actually is, and then treats
the top-left mark as the origin of every coordinate it is subsequently given.
So two numbers have to be right or nothing else matters:

* where the marks are **printed**, which this module defines, and
* where the cutter is **told to look**, which `scan_window` derives from the
  same numbers.

Get the first wrong and the sensor never finds a mark.  Get the second wrong
and it finds them but the cut lands somewhere else.

Mark geometry is taken from Silhouette Card Maker's `page_manager.py`
(`generate_reg_mark`) and the constants in its SPECIFICATION.md.  Note that
the prose in that specification says the 5x5 mm square is *centered* on the
inset, while its own code places the square's **corner** there
(`Rectangle((inset, paper_height - inset - 5), 5, 5)` in matplotlib's
lower-left-origin coordinates).  The code wins: it is what the published
templates were cut against, and it is what card-printing tools draw.
"""

from __future__ import annotations

import array
import ctypes
import dataclasses
import math

from . import _native
from .geometry import Grid, Rect

_REGMARKS_STATUS = _native.NEGATIVE_STATUS_MESSAGES
_OVERLAP_TOL = 1e-9
_bound_lib: object | None = None


def _native_regmarks() -> ctypes.CDLL:
    """Return the native library with the regmarks signatures set."""
    global _bound_lib
    lib = _native.require()
    if lib is _bound_lib:
        return lib
    try:
        c_dptr = ctypes.POINTER(ctypes.c_double)
        c_i32ptr = ctypes.POINTER(ctypes.c_int32)
        c_u8ptr = ctypes.POINTER(ctypes.c_uint8)

        lib.cutline_regmarks_clamp.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double, c_dptr,
        ]
        lib.cutline_regmarks_clamp.restype = ctypes.c_int32

        lib.cutline_regmarks_corner_zones.argtypes = [
            c_dptr, ctypes.c_size_t, ctypes.c_double,
            ctypes.c_int32, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            c_dptr,
        ]
        lib.cutline_regmarks_corner_zones.restype = ctypes.c_int32

        lib.cutline_regmarks_collisions.argtypes = [
            c_dptr, ctypes.c_size_t, c_dptr, ctypes.c_size_t,
            ctypes.c_double, ctypes.c_double, ctypes.c_double, c_i32ptr,
        ]
        lib.cutline_regmarks_collisions.restype = ctypes.c_int32

        lib.cutline_regmarks_mask_gaps.argtypes = [
            c_dptr, ctypes.c_size_t, c_dptr, ctypes.c_size_t,
            c_i32ptr, c_dptr,
        ]
        lib.cutline_regmarks_mask_gaps.restype = ctypes.c_int32

        lib.cutline_regmarks_find_arm_length.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            c_dptr, ctypes.c_size_t,
            ctypes.c_double, ctypes.c_double, ctypes.c_int32,
            c_dptr, c_i32ptr,
        ]
        lib.cutline_regmarks_find_arm_length.restype = ctypes.c_int32

        lib.cutline_regmarks_off_sheet.argtypes = [
            ctypes.c_double, ctypes.c_double, c_dptr, ctypes.c_size_t, c_u8ptr,
        ]
        lib.cutline_regmarks_off_sheet.restype = ctypes.c_int32

        lib.cutline_regmarks_scan_window.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double, c_dptr,
        ]
        lib.cutline_regmarks_scan_window.restype = ctypes.c_int32
    except AttributeError:
        raise _native.NativeMissing(_native.MISSING_MESSAGE) from None
    _bound_lib = lib
    return lib


def _pack_rects(rects) -> tuple[array.array, int]:
    flat = array.array("d")
    count = 0
    for r in rects:
        flat.extend((float(r.x), float(r.y), float(r.w), float(r.h)))
        count += 1
    return flat, count


def _double_ptr(buf: array.array):
    return (ctypes.c_double * len(buf)).from_buffer(buf)


# --------------------------------------------------------------------------
# Limits: the one definition every mark setting is checked against
# --------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Limit:
    """What Cutline accepts for one mark setting, and the range it offered
    before 2026-12-10.

    The model, both Page Setups, both Send pages, the command line, the job
    builder, the print export and the project reader all read these, so they
    cannot disagree. Every mark geometry Cutline sent before that date lies
    inside `previous`. Outside it is allowed - StencilCraft's print-and-cut
    sheet needs it - but has never been cut-tested with Cutline, and
    `untested_warning` says so wherever a job is described.
    """

    name: str
    low: float
    high: float
    previous: tuple[float, float]

    def allows(self, value) -> bool:
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and self.low <= value <= self.high)

    def familiar(self, value: float) -> bool:
        return self.previous[0] <= value <= self.previous[1]

    def range_text(self) -> str:
        return f"{self.low:g} to {self.high:g} mm"

    def previous_text(self) -> str:
        low, high = self.previous
        return f"{low:g} mm" if low == high else f"{low:g} to {high:g} mm"


# Inset: Page Setup and Send offered 2 to 40 mm; StencilCraft prints at 0.
INSET = Limit("inset", 0.0, 40.0, (2.0, 40.0))
# Arm length: SCM's clamps, unchanged. StencilCraft's 6 mm fits.
LENGTH = Limit("arm length", 5.0, 20.0, (5.0, 20.0))
# Line thickness: SCM's 0.5 to 1.0 mm; StencilCraft prints 1.5 mm.
THICKNESS = Limit("line thickness", 0.5, 1.5, (0.5, 1.0))
# The top-left square: SCM's fixed 5 mm; StencilCraft prints 6 mm.
SQUARE = Limit("square", 5.0, 6.0, (5.0, 5.0))

# Where an L mark's inset point is. Card Maker (and every sheet Cutline cut
# before 2026-12-10) puts the L's center lines there, so the ink reaches half
# a line further out. StencilCraft puts the L's outer edge there, at the page
# corner. The square's own corner is at the inset point either way.
CENTER = "center"
OUTER = "outer"
ANCHORS = (CENTER, OUTER)
# Files written by the CircuitBoardGames fork spell the center anchor "centre".
ANCHOR_ALIASES = {"centre": CENTER}

# --------------------------------------------------------------------------
# Constraints, from SCM page_manager.py
# --------------------------------------------------------------------------

MIN_LENGTH_MM = LENGTH.low
MAX_LENGTH_MM = LENGTH.high
MIN_THICKNESS_MM = THICKNESS.low
MAX_THICKNESS_MM = THICKNESS.high
MIN_INSET_MM = 10.0
INSET_SIDES = ("left", "top", "right", "bottom")  # the order of Studio's separate insets
MAX_INSET_MM = 86.36
PADDING_MM = 1.5            # extra clearance SCM keeps around a mark

# The clearance an auto-sized arm keeps from the nearest card: one card
# gap, which is what SCM's own max-length formula subtracts.
SCM_SAFETY_MM = 1.25

SQUARE_MM = 5.0             # SCM's top-left square: 5x5 mm, the default

# SCM's two documented presets.
DEFAULT_INSET_MM = 10.0
BORDERLESS_INSET_MM = 3.5   # below MIN_INSET_MM on purpose; see note below
DEFAULT_THICKNESS_MM = 1.0

# Patterns.
THREE = "three"              # square top-left + L at two corners: every Cameo
FOUR = "four"                # L at all four corners: Cameo 5 Alpha only
PATTERNS = (THREE, FOUR)


@dataclasses.dataclass(frozen=True)
class Ell:
    """One L-shaped mark: a corner point and two arms drawn inward.

    `dx`/`dy` are +1 or -1 and say which way the arms run from the corner, so
    a renderer never has to know which corner of the sheet this is.
    """

    corner_x: float
    corner_y: float
    dx: int
    dy: int
    length: float
    thickness: float
    # The L's outer corner, when the mark is placed by its outer edge
    # (StencilCraft). None for Card Maker's marks, placed by their center
    # lines; `corner_x`/`corner_y` are the center-line corner either way.
    edge: tuple[float, float] | None = None

    def arms(self) -> tuple[tuple[float, float, float, float], ...]:
        """The two arms as (x1, y1, x2, y2) center-lines.

        SCM shortens each arm by half the line thickness so that the two arms
        meet flush at the corner instead of overshooting by a half-width.
        A mark placed by its outer edge starts its first arm at that edge, so
        the ink is a full L exactly `length` on a side from the outer corner.
        """
        reach = self.length - self.thickness / 2
        start = self.edge[0] if self.edge is not None else self.corner_x
        return (
            (start, self.corner_y,
             self.corner_x + self.dx * reach, self.corner_y),
            (self.corner_x, self.corner_y,
             self.corner_x, self.corner_y + self.dy * reach),
        )

    def bbox(self) -> Rect:
        if self.edge is not None:
            return self._edge_square(self.length)
        x = self.corner_x if self.dx > 0 else self.corner_x - self.length
        y = self.corner_y if self.dy > 0 else self.corner_y - self.length
        return Rect(x, y, self.length, self.length).grown(self.thickness / 2)

    def _edge_square(self, side: float) -> Rect:
        """A `side` square inward from the outer corner."""
        ex, ey = self.edge
        return Rect(ex if self.dx > 0 else ex - side, ey if self.dy > 0 else ey - side, side, side)


@dataclasses.dataclass(frozen=True)
class Marks:
    """Every mark on one sheet, plus the numbers the cutter needs."""

    pattern: str
    sheet_w_mm: float
    sheet_h_mm: float
    inset_mm: float
    length_mm: float
    thickness_mm: float
    square: Rect | None
    ells: tuple[Ell, ...]
    # Studio's separate insets (left, top, right, bottom); None when all four are inset_mm.
    insets_mm: tuple[float, float, float, float] | None = None
    # The top-left square's side (kept for the four-mark pattern too, which
    # draws no square, so the setting survives a pattern change).
    square_mm: float = SQUARE_MM
    # CENTER (Card Maker) or OUTER (StencilCraft); see ANCHORS.
    anchor: str = CENTER

    # ---- what the cutter is told -------------------------------------
    @property
    def origin_mm(self) -> tuple[float, float]:
        """The registration origin: the top-left mark's corner.

        After a successful scan the cutter places logical (0, 0) here, so
        every cut coordinate is measured from this point, not from the paper
        corner.
        """
        if self.square is not None:
            return self.square.x, self.square.y
        return self.ells[0].corner_x, self.ells[0].corner_y

    @property
    def reg_width_mm(self) -> float:
        """Distance from the top-left mark to the top-right mark, in x."""
        top_right = self.ells[0] if self.square is not None else self.ells[1]
        return top_right.corner_x - self.origin_mm[0]

    @property
    def reg_length_mm(self) -> float:
        """Distance from the top-left mark to the bottom-left mark, in y."""
        bottom_left = self.ells[1] if self.square is not None else self.ells[2]
        return bottom_left.corner_y - self.origin_mm[1]

    def bboxes(self) -> tuple[Rect, ...]:
        """The actual ink of each mark, for drawing it."""
        out = [e.bbox() for e in self.ells]
        if self.square is not None:
            # Card Maker strokes its square's border as well as filling it;
            # StencilCraft fills it only, so its ink is the square itself.
            out.append(self.square if self.anchor == OUTER
                       else self.square.grown(self.thickness_mm / 2))
        return tuple(out)

    def corner_zones(self) -> tuple[Rect, ...]:
        """The square regions nothing printed may enter.

        This is SCM's corner rule, not a bounding box of the ink: a
        `length` x `length` square anchored at each mark's inset corner.  It
        matters that it is exactly that and no larger, because the same rule
        is what chose the layout - `Grid.max_mark_length_mm` already carries a
        one-card-distance safety margin inside it.  Growing the zone here by a
        padding or by half the line width would make this check reject SCM's
        own published layouts, which are known good.

        The top-left square mark keeps its own size whatever the arm length
        is, so its zone is the larger of the two. An L placed by its outer
        edge has its zone anchored at that edge, which is where its inset
        corner is.
        """
        side = self.length_mm
        n_ells = len(self.ells)
        has_square = 1 if self.square is not None else 0
        total = n_ells + has_square
        if total == 0:
            return ()
        lib = _native_regmarks()
        if n_ells:
            ells_flat = array.array("d")
            for e in self.ells:
                ax, ay = e.edge if e.edge is not None else (e.corner_x, e.corner_y)
                ells_flat.extend((float(ax), float(ay), float(e.dx), float(e.dy)))
            ells_ptr = _double_ptr(ells_flat)
        else:
            ells_ptr = None
        sq_x = float(self.square.x) if self.square is not None else 0.0
        sq_y = float(self.square.y) if self.square is not None else 0.0
        sq_w = float(self.square.w) if self.square is not None else 0.0
        out = (ctypes.c_double * (4 * total))()
        status = int(lib.cutline_regmarks_corner_zones(
            ells_ptr, n_ells, float(side),
            has_square, sq_x, sq_y, sq_w, out,
        ))
        if status < 0:
            _native.raise_status("Corner exclusion zones", status, _REGMARKS_STATUS)
        return tuple(
            Rect(out[4 * i], out[4 * i + 1], out[4 * i + 2], out[4 * i + 3])
            for i in range(total)
        )

    def describe(self) -> str:
        n = len(self.ells) + (1 if self.square else 0)
        x, y = self.origin_mm
        shape = ""
        if self.square is not None and self.square.w != SQUARE_MM:
            shape += f", {self.square.w:g} mm square"
        if self.anchor == OUTER:
            shape += ", placed by their outer edge"
        return (f"{self.pattern}: {n} marks, "
                f"arm {self.length_mm:g} mm, line {self.thickness_mm:g} mm{shape}; "
                f"scan window {self.reg_width_mm:.2f} x "
                f"{self.reg_length_mm:.2f} mm from "
                f"({x:g}, {y:g}) mm")


def clamp(inset_mm: float, length_mm: float,
          thickness_mm: float) -> tuple[float, float, float]:
    """Apply SCM's own clamps, which are the machine's limits.

    The one deliberate exception is the inset: SCM declares MIN_REG_INSET_MM
    = 10 mm but ships a `borderless` preset at 3.5 mm and uses it for the 3x3
    layouts, so a smaller inset is allowed here rather than silently raised,
    which would move every mark and invalidate the template.
    """
    lib = _native_regmarks()
    out = (ctypes.c_double * 3)()
    status = int(lib.cutline_regmarks_clamp(
        float(inset_mm), float(length_mm), float(thickness_mm), out,
    ))
    if status < 0:
        _native.raise_status("Registration mark clamp", status, _REGMARKS_STATUS)
    return out[0], out[1], out[2]


def marks(sheet_w_mm: float, sheet_h_mm: float,
          inset_mm: float = DEFAULT_INSET_MM,
          length_mm: float = MIN_LENGTH_MM,
          thickness_mm: float = DEFAULT_THICKNESS_MM,
          pattern: str = THREE, *,
          window_mm: tuple[float, float, float, float] | None = None,
          insets_mm: tuple[float, float, float, float] | None = None,
          square_mm: float = SQUARE_MM, anchor: str = CENTER) -> Marks:
    """Build the marks for one sheet.

    Corner assignment follows SCM exactly:

    * THREE - a filled square (5x5 mm unless `square_mm` says otherwise) at
      the top-left, L marks at the bottom-left and the top-right, and
      **nothing at the bottom-right**.
    * FOUR - L marks at all four corners and no square (Cameo 5 Alpha).

    `insets_mm` is Studio's separate insets, (left, top, right, bottom) from
    the paper edges; `inset_mm` then reports the largest, for clearances.

    `anchor` OUTER places each L by its outer edge, as StencilCraft prints
    them: the outer corner at the inset point and the center lines half a
    line further in. The square's corner is at the inset point either way.
    """
    if pattern not in PATTERNS:
        raise ValueError(
            f"unknown pattern {pattern!r}; known: {', '.join(PATTERNS)}")
    if anchor not in ANCHORS:
        raise ValueError(f"unknown mark anchor {anchor!r}; known: {', '.join(ANCHORS)}")
    if not SQUARE.allows(square_mm):
        raise ValueError(f"Set the square from {SQUARE.range_text()}.")
    inset, length, thickness = clamp(inset_mm, length_mm, thickness_mm)
    W, H = sheet_w_mm, sheet_h_mm
    if insets_mm is not None:
        left, top, right, bottom = (min(float(side), MAX_INSET_MM) for side in insets_mm)
        insets_mm = (left, top, right, bottom)
        window_mm, inset = (left, top, W - right, H - bottom), max(insets_mm)

    # Generated sheets have equal insets. Imported Inkscape marks can
    # provide all four window edges independently.
    left, top, right, bottom = window_mm or (inset, inset, W - inset, H - inset)

    def ell(x, y, dx, dy):
        if anchor == CENTER:
            return Ell(x, y, dx, dy, length, thickness)
        half = thickness / 2
        return Ell(x + dx * half, y + dy * half, dx, dy, length, thickness, edge=(x, y))

    tl = ell(left, top, +1, +1)
    tr = ell(right, top, -1, +1)
    bl = ell(left, bottom, +1, -1)
    br = ell(right, bottom, -1, -1)

    square = Rect(left, top, square_mm, square_mm)

    if pattern == FOUR:
        return Marks(pattern, W, H, inset, length, thickness,
                     None, (tl, tr, bl, br), insets_mm, square_mm, anchor)
    return Marks(pattern, W, H, inset, length, thickness, square, (tr, bl), insets_mm,
                 square_mm, anchor)


def for_grid(grid: Grid, inset_mm: float = DEFAULT_INSET_MM,
             length_mm: float | None = None,
             thickness_mm: float = DEFAULT_THICKNESS_MM,
             pattern: str = THREE,
             bleed_mm: float | None = None,
             insets_mm: tuple[float, float, float, float] | None = None,
             square_mm: float = SQUARE_MM, anchor: str = CENTER) -> Marks:
    """Marks sized for a grid, defaulting the arm to the longest that clears.

    `Grid.max_mark_length_mm` is a per-engine estimate and only the Card
    Maker engine computes it the way the corner rule works. The centered-grid
    engine reported the slack to the nearer edge, which on an eight-up
    landscape sheet is an arm long enough to sit *on top of* four cards -
    the marks and the grid both want the same corners, so an estimate that
    does not model the rule gets it wrong in the unsafe direction.

    So when no length is asked for, find the longest arm that actually
    clears, by asking. Searching beats estimating here: it is a handful of
    rectangle tests, it is correct for any grid from any engine, and the
    answer is checkable against the thing it has to satisfy.

    The search keeps a safety margin of one card gap, which is what Card
    Maker's own formula subtracts. Without it the answer is the longest arm
    that does not *quite* touch a card - 0.05 mm of clearance on an
    eight-up sheet - and an arm that long makes the sensor's job harder for
    no benefit. Longest-that-does-not-collide is not the same as
    longest-that-is-sensible.
    """
    if bleed_mm is None:
        bleed_mm = grid.card_distance_mm or SCM_SAFETY_MM
    shape = dict(insets_mm=insets_mm, square_mm=square_mm, anchor=anchor)
    if length_mm is not None:
        return marks(grid.sheet_w_mm, grid.sheet_h_mm, inset_mm, length_mm,
                     thickness_mm, pattern, **shape)

    if pattern not in PATTERNS:
        raise ValueError(
            f"unknown pattern {pattern!r}; known: {', '.join(PATTERNS)}")
    if anchor not in ANCHORS:
        raise ValueError(f"unknown mark anchor {anchor!r}; known: {', '.join(ANCHORS)}")
    if not SQUARE.allows(square_mm):
        raise ValueError(f"Set the square from {SQUARE.range_text()}.")

    if insets_mm is not None:
        left_i, top_i, right_i, bottom_i = (min(float(side), MAX_INSET_MM) for side in insets_mm)
        left, top, right, bottom = (
            left_i, top_i, grid.sheet_w_mm - right_i, grid.sheet_h_mm - bottom_i,
        )
    else:
        inset = min(float(inset_mm), MAX_INSET_MM)
        left, top, right, bottom = (
            inset, inset, grid.sheet_w_mm - inset, grid.sheet_h_mm - inset,
        )

    lib = _native_regmarks()
    cards_flat, n_cards = _pack_rects(grid.cards)
    cards_ptr = _double_ptr(cards_flat) if n_cards else None
    out_length = ctypes.c_double(0.0)
    out_found = ctypes.c_int32(0)
    status = int(lib.cutline_regmarks_find_arm_length(
        float(left), float(top), float(right), float(bottom),
        cards_ptr, n_cards, float(bleed_mm), float(square_mm),
        4 if pattern == FOUR else 3,
        ctypes.byref(out_length), ctypes.byref(out_found),
    ))
    if status < 0:
        _native.raise_status("Arm-length search", status, _REGMARKS_STATUS)
    return marks(grid.sheet_w_mm, grid.sheet_h_mm, inset_mm, out_length.value,
                 thickness_mm, pattern, **shape)


# --------------------------------------------------------------------------
# Geometry Cutline has never cut
# --------------------------------------------------------------------------

def departures(mk: Marks) -> list[str]:
    """Each way these marks leave the geometry Cutline sent before 2026-12-10, in a few words.

    Empty for every sheet Cutline could describe before then, so the warning
    below never fires on them.
    """
    out = []
    insets = mk.insets_mm or (mk.inset_mm,)
    odd = [side for side in insets if not INSET.familiar(side)]
    if odd:
        out.append(f"inset {' and '.join(f'{side:g}' for side in sorted(set(odd)))} mm")
    if mk.square is not None and not SQUARE.familiar(mk.square.w):
        out.append(f"{mk.square.w:g} mm square")
    if not THICKNESS.familiar(mk.thickness_mm):
        out.append(f"{mk.thickness_mm:g} mm lines")
    if not LENGTH.familiar(mk.length_mm):
        out.append(f"{mk.length_mm:g} mm arms")
    if mk.anchor != CENTER:
        out.append("L marks placed by their outer edge")
    return out


def untested_warning(mk: Marks, shape_sent: bool | None = None) -> str:
    """The warning for marks outside what Cutline has cut with before, or "".

    A warning, not a refusal: StencilCraft's print-and-cut sheet needs these
    values (2026-12-10), and nobody has yet cut one with Cutline. What the
    cutter is and is not told about them (TB51/TB53 arm and line on the
    Cameo 4 only; nothing about the square; TB123 distances to the L's center
    lines) is in docs/status.md, not in the warning.

    `shape_sent` says whether this cutter is sent the marks' own arm length
    and line width; False adds that it scans for the standard marks instead.
    """
    odd = departures(mk)
    if not odd:
        return ""
    standard = (" This cutter scans for 20 mm arms and 0.5 mm lines whatever is printed."
                if shape_sent is False else "")
    return ("These registration marks have not been tested on a cutter: " + ", ".join(odd) + "."
            + standard + " Run Test Registration on scrap first.")


# --------------------------------------------------------------------------
# Clearance
# --------------------------------------------------------------------------

def collisions(grid: Grid, mk: Marks, bleed_mm: float = 0.0,
               padding_mm: float = 0.0) -> list[str]:
    """Every card that intrudes into a mark's corner exclusion zone.

    A mark the sensor cannot read is the single most common cause of a ruined
    sheet, and card art printed over a mark is unreadable.  The caller is
    expected to refuse the job on a non-empty result, not warn about it.

    `padding_mm` defaults to zero because `corner_zones` is already the
    clearance rule the layout was chosen under; raise it only to ask a
    deliberately stricter question.
    """
    cards = grid.cards
    if not cards:
        return []
    zones = mk.corner_zones()
    if not zones:
        return []
    lib = _native_regmarks()
    cards_flat, n_cards = _pack_rects(cards)
    zones_flat, n_zones = _pack_rects(zones)
    hits = (ctypes.c_int32 * n_cards)()
    count = int(lib.cutline_regmarks_collisions(
        _double_ptr(cards_flat), n_cards,
        _double_ptr(zones_flat), n_zones,
        float(bleed_mm), float(padding_mm), _OVERLAP_TOL, hits,
    ))
    if count < 0:
        _native.raise_status("Registration mark collision check", count, _REGMARKS_STATUS)
    out: list[str] = []
    if count == 0:
        return out
    for i, zone_idx in enumerate(hits):
        if zone_idx < 0:
            continue
        c = cards[i]
        z = zones[zone_idx].grown(padding_mm) if padding_mm else zones[zone_idx]
        row, col = divmod(i, grid.cols)
        out.append(
            f"card {i + 1} (row {row + 1}, column {col + 1}) at "
            f"({c.x:.2f}, {c.y:.2f}) mm overlaps a registration-mark "
            f"exclusion zone at ({z.x:.2f}, {z.y:.2f}) "
            f"{z.w:.2f}x{z.h:.2f} mm")
    return out


# How much clear paper a mark wants around it before the optical sensor can
# start reading a card edge as part of the mark.
#
# No number for this is published. What is documented is the failure: the
# Silhouette Card Maker cutting guide tells you to cover the bottom-left card
# with a sticky note during registration, "because this card sits close to the
# bottom-left L registration mark, and the machine can confuse the two", and
# `create_pdf.py --skip N` exists to leave that slot empty instead. Measuring
# its own layouts, the offending card clears the mark's corner zone by about
# 1.3 mm. So the threshold below is a judgment call, set well above the
# distance that is known to fail and below anything that would flag a layout
# with real room. This measures proximity; it does not establish that every
# nearby card needs covering. The documented workaround is bottom-left only.
MASK_CLEARANCE_MM = 5.0
MASK_GUIDANCE = ("Card Maker guide: cover the bottom-left card during the "
                 "registration scan, then uncover it before cutting.")


def mask_hints(grid: Grid, mk: Marks,
               clearance_mm: float = MASK_CLEARANCE_MM) -> list[dict]:
    """Cards within the conservative proximity threshold of a mark zone.

    Returns one entry per offending card, nearest first, each with the card
    index, its row and column, which mark it crowds and by how much. The
    Proximity is not evidence that each card needs masking. Keep these
    geometric measurements separate from the guide's bottom-left workaround.
    """
    cards = grid.cards
    zones = mk.corner_zones()
    if not cards or not zones:
        return []
    names = [_zone_name(z, mk) for z in zones]
    lib = _native_regmarks()
    cards_flat, n_cards = _pack_rects(cards)
    zones_flat, n_zones = _pack_rects(zones)
    zone_idx = (ctypes.c_int32 * n_cards)()
    gaps = (ctypes.c_double * n_cards)()
    status = int(lib.cutline_regmarks_mask_gaps(
        _double_ptr(cards_flat), n_cards,
        _double_ptr(zones_flat), n_zones,
        zone_idx, gaps,
    ))
    if status < 0:
        _native.raise_status("Mask clearance calculation", status, _REGMARKS_STATUS)
    out: list[dict] = []
    for i in range(n_cards):
        idx = zone_idx[i]
        gap = gaps[i]
        if idx >= 0 and gap < clearance_mm:
            row, col = divmod(i, grid.cols)
            name = names[idx]
            out.append({
                "index": i, "row": row + 1, "col": col + 1,
                "mark": name, "gap_mm": round(gap, 2),
                "text": (f"card {i + 1} (row {row + 1}, column {col + 1}) "
                         f"clears the {name} mark by only "
                         f"{gap:.2f} mm"),
            })
    out.sort(key=lambda h: h["gap_mm"])
    return out


def _zone_name(zone: Rect, mk: Marks) -> str:
    """Which corner a zone belongs to, in words."""
    vertical = "top" if zone.y < mk.sheet_h_mm / 2 else "bottom"
    horizontal = "left" if zone.x < mk.sheet_w_mm / 2 else "right"
    return f"{vertical}-{horizontal}"


def off_sheet(grid: Grid, mk: Marks, marks: bool = True) -> list[str]:
    """Marks or cards that fall outside the sheet at all. `marks` False leaves the marks
    out: a job that does not scan them has none to lose."""
    out: list[str] = []
    lib = _native_regmarks()
    if marks:
        mark_boxes = mk.bboxes()
        if mark_boxes:
            m_flat, n_m = _pack_rects(mark_boxes)
            m_flags = (ctypes.c_uint8 * n_m)()
            status = int(lib.cutline_regmarks_off_sheet(
                float(mk.sheet_w_mm), float(mk.sheet_h_mm),
                _double_ptr(m_flat), n_m, m_flags,
            ))
            if status < 0:
                _native.raise_status("Off-sheet check", status, _REGMARKS_STATUS)
            for box, outside in zip(mark_boxes, m_flags):
                if outside:
                    out.append(f"a registration mark at ({box.x:.2f}, {box.y:.2f}) mm "
                               f"falls off the {mk.sheet_w_mm:g}x{mk.sheet_h_mm:g} mm sheet")
    cards = grid.cards
    if cards:
        c_flat, n_c = _pack_rects(cards)
        c_flags = (ctypes.c_uint8 * n_c)()
        status = int(lib.cutline_regmarks_off_sheet(
            float(mk.sheet_w_mm), float(mk.sheet_h_mm),
            _double_ptr(c_flat), n_c, c_flags,
        ))
        if status < 0:
            _native.raise_status("Off-sheet check", status, _REGMARKS_STATUS)
        for i, outside in enumerate(c_flags):
            if outside:
                c = cards[i]
                out.append(f"card {i + 1} at ({c.x:.2f}, {c.y:.2f}) mm falls off "
                           f"the sheet")
    return out


def scan_window(mk: Marks, search_mm: float = 10.0) -> dict:
    """The arguments for the cutter's mark search.

    `search_mm` is how far back from the expected mark position the sensor
    starts hunting; inkscape-silhouette uses 10 mm and clamps at zero, which
    is reproduced here.
    """
    ox, oy = mk.origin_mm
    top_right = mk.ells[0] if mk.square is not None else mk.ells[1]
    bottom_left = mk.ells[1] if mk.square is not None else mk.ells[2]
    lib = _native_regmarks()
    out = (ctypes.c_double * 6)()
    status = int(lib.cutline_regmarks_scan_window(
        float(ox), float(oy),
        float(top_right.corner_x), float(bottom_left.corner_y),
        float(search_mm), out,
    ))
    if status < 0:
        _native.raise_status("Scan window calculation", status, _REGMARKS_STATUS)
    return {
        "origin_x_mm": out[0],
        "origin_y_mm": out[1],
        "reg_width_mm": out[2],
        "reg_length_mm": out[3],
        "search_top_mm": out[4],
        "search_left_mm": out[5],
        "quad": mk.pattern == FOUR,
    }
