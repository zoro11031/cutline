"""Matrix Copy: cut a whole job several times on one sheet, in rows and columns.

The copies exist only in the job. The artwork that Send holds stays a single original, so
Edit in Design opens one copy. Replicate repeats a selection in the design itself, and
tiling.py does the reverse of this: it splits one design across several sheets.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

MAX_PER_SIDE = 100
MAX_COPIES = 1000
# Every copied point is planned, encoded, and then decoded again to check it.
MAX_POINTS = 400_000
MAX_SPACING_MM = 1000.0
MAX_MARGIN_MM = 100.0

REGISTRATION_ERROR = ("Matrix Copy cuts without registration marks. "
                      "Turn off Scan for printed marks or remove the copies.")
REGISTRATION_NOTE = "Copies are cut without registration marks. Scan for printed marks will be turned off."
CONTROL_NAMES = {"columns": "Columns", "rows": "Rows", "gap_x": "Horizontal spacing", "gap_y": "Vertical spacing",
                 "fill": "Fill page", "margin": "Edge margin"}
HELP = {
    "gap_x": "The gap between columns, measured between the outermost cut lines.",
    "gap_y": "The gap between rows, measured between the outermost cut lines.",
    "fill": "Cuts as many copies as fit on the sheet, starting at its top left.",
    "margin": "How far the copies stay from the edge of the sheet when Fill page is on.",
}


@dataclass(frozen=True)
class Options:
    columns: int = 2
    rows: int = 2
    gap_x: float = 5.0
    gap_y: float = 5.0
    fill: bool = False      # as many columns and rows as fit, in place of the counts above
    margin: float = 5.0     # used by `fill` only

    def problem(self):
        if not all(type(count) is int and 1 <= count <= MAX_PER_SIDE for count in (self.columns, self.rows)):
            return f"Set columns and rows from 1 to {MAX_PER_SIDE}."
        if not all(math.isfinite(gap) and 0 <= gap <= MAX_SPACING_MM for gap in (self.gap_x, self.gap_y)):
            return f"Set the spacing from 0 to {MAX_SPACING_MM:g} mm."
        if not (math.isfinite(self.margin) and 0 <= self.margin <= MAX_MARGIN_MM):
            return f"Set the edge margin from 0 to {MAX_MARGIN_MM:g} mm."
        return None


@dataclass(frozen=True)
class Layout:
    """Where the copies go: the first is the original moved by `shift`, the rest a `step` apart."""
    columns: int
    rows: int
    shift: tuple[float, float]
    step: tuple[float, float]

    @property
    def count(self):
        return self.columns * self.rows

    def offsets(self):
        return tuple((self.shift[0] + column * self.step[0], self.shift[1] + row * self.step[1])
                     for row in range(self.rows) for column in range(self.columns))

    def describe(self):
        return (f"{self.count} {'copy' if self.count == 1 else 'copies'}, "
                f"{self.columns} × {self.rows} (columns × rows)")


def fits(room, size, gap):
    """How many things `size` long fit in `room`, `gap` apart."""
    return max(0, int((room + gap + 1e-9) // (size + gap))) if size + gap > 0 else 0


def arrange(artwork, options, sheet_mm):
    """The Layout for `artwork` on a sheet (width, height), or ValueError saying what to change.

    A set number of columns and rows is not held to the sheet here: the job's own checks refuse
    a cut that runs off it, whichever way it came to be there."""
    if problem := options.problem():
        raise ValueError(problem)
    if not any(path.points for path in artwork.paths):
        raise ValueError("This file has no cut lines to copy.")
    x0, y0, x1, y1 = artwork.bounds
    width, height = x1 - x0, y1 - y0
    columns, rows, shift = options.columns, options.rows, (0.0, 0.0)
    if options.fill:
        if width + options.gap_x <= 0 or height + options.gap_y <= 0:
            raise ValueError("Set a spacing above 0 mm to copy a straight line.")
        columns = fits(sheet_mm[0] - 2 * options.margin, width, options.gap_x)
        rows = fits(sheet_mm[1] - 2 * options.margin, height, options.gap_y)
        if not columns or not rows:
            raise ValueError("One copy does not fit inside the edge margin. Reduce the margin or choose a larger sheet.")
        shift = (options.margin - x0, options.margin - y0)
    layout = Layout(columns, rows, shift, (width + options.gap_x, height + options.gap_y))
    points = sum(len(path.points) for path in artwork.paths)
    if layout.count > MAX_COPIES or (layout.count > 1 and layout.count * points > MAX_POINTS):
        most = max(1, min(MAX_COPIES, MAX_POINTS // points))
        raise ValueError(f"{layout.count} copies are too many for one job. Use {most} or fewer, "
                         + ("or turn off Fill page." if options.fill else "in fewer columns or rows."))
    return layout


def registration_errors(layout):
    """Why a job that scans marks cannot be cut with this Layout (None without Matrix Copy)."""
    # Fill page can hold a single copy, but it still moves it away from where it was printed.
    changed = layout is not None and (layout.count > 1 or layout.shift != (0.0, 0.0))
    return [REGISTRATION_ERROR] if changed else []


def in_force(options):
    """`options`, or None when they leave the job as it is: one copy where the original was."""
    return options if options and (options.fill or options.columns * options.rows > 1) else None


def apply(artwork, layout):
    """`artwork` with every copy's paths, one copy after another. Path n of copy k is k * paths + n."""
    # A path's `shape` says which contours are one object's, so no two copies may share one.
    span = max((path.shape for path in artwork.paths if path.shape is not None), default=-1) + 1
    return replace(artwork, paths=tuple(
        replace(path, points=tuple((x + dx, y + dy) for x, y in path.points),
                shape=None if path.shape is None else path.shape + copy * span)
        for copy, (dx, dy) in enumerate(layout.offsets()) for path in artwork.paths))


def preview(artwork, options, sheet_mm):
    """(the copied artwork, summary, usable) for the Matrix Copy window. Copies that run off
    the sheet are still drawn, with how many would fit from where the original is."""
    layout = arrange(artwork, options, sheet_mm)
    copied = apply(artwork, layout)
    x0, y0, x1, y1 = copied.bounds
    if x0 >= -1e-6 and y0 >= -1e-6 and x1 <= sheet_mm[0] + 1e-6 and y1 <= sheet_mm[1] + 1e-6:
        return copied, layout.describe(), True
    left, top, right, bottom = artwork.bounds
    columns = fits(sheet_mm[0] - left, right - left, options.gap_x)
    rows = fits(sheet_mm[1] - top, bottom - top, options.gap_y)
    if left < 0 or top < 0 or not columns or not rows:
        return copied, "The original runs off the sheet. Turn on Fill page or choose a larger sheet.", False
    return copied, f"The copies run off the sheet. {columns} × {rows} (columns × rows) fit from here.", False


def starting_options(remembered=None, active=None):
    """What the window opens with: the copies in force, else the last ones used."""
    return active or remembered or Options()


def button_label(options):
    """Send's button: what is set, so copies are never a surprise."""
    if options is None:
        return "Matrix Copy…"
    return "Matrix Copy: Fill Page…" if options.fill else f"Matrix Copy: {options.columns} × {options.rows}…"
