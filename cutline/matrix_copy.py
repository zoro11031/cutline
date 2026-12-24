"""Matrix Copy: cut a whole job several times, in rows and columns, on one sheet or more.

The copies exist only in the job. The artwork that Send holds stays a single original, so
Edit in Design opens one copy. Replicate repeats a selection in the design itself, and
tiling.py does the reverse of this: it splits one design across several sheets.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

MAX_PER_SIDE = 100
MAX_COPIES = 1000        # on one sheet
MAX_TOTAL = 10_000
MAX_SHEETS = 100
# Every copied point is planned, encoded, and then decoded again to check it.
MAX_POINTS = 400_000
MAX_SPACING_MM = 1000.0
MAX_MARGIN_MM = 100.0

REGISTRATION_ERROR = ("Matrix Copy cuts without registration marks. "
                      "Turn off Scan for printed marks or remove the copies.")
REGISTRATION_NOTE = "Copies are cut without registration marks. Scan for printed marks will be turned off."
CONTROL_NAMES = {"columns": "Columns", "rows": "Rows", "gap_x": "Horizontal spacing", "gap_y": "Vertical spacing",
                 "fill": "Fill page", "margin": "Edge margin", "several": "Use more sheets", "total": "Total copies",
                 "show": "Show"}
HELP = {
    "gap_x": "The gap between columns, measured between the outermost cut lines.",
    "gap_y": "The gap between rows, measured between the outermost cut lines.",
    "fill": "Cuts as many copies as fit on the sheet, starting at its top left.",
    "margin": "How far the copies stay from the edge of the sheet when Fill page is on.",
    "several": "Cuts the total number of copies on as many sheets as they need. "
               "Cutline asks for each sheet before cutting it.",
    "total": "How many copies to cut on all sheets together.",
}


@dataclass(frozen=True)
class Options:
    columns: int = 2
    rows: int = 2
    gap_x: float = 5.0
    gap_y: float = 5.0
    fill: bool = False      # as many columns and rows as fit, in place of the counts above
    margin: float = 5.0     # used by `fill` only
    total: int = 0          # copies on all sheets together; 0 is one full sheet
    sheet: int = 1          # which of those sheets the job is for

    def problem(self):
        if not all(type(count) is int and 1 <= count <= MAX_PER_SIDE for count in (self.columns, self.rows)):
            return f"Set columns and rows from 1 to {MAX_PER_SIDE}."
        if not all(math.isfinite(gap) and 0 <= gap <= MAX_SPACING_MM for gap in (self.gap_x, self.gap_y)):
            return f"Set the spacing from 0 to {MAX_SPACING_MM:g} mm."
        if not (math.isfinite(self.margin) and 0 <= self.margin <= MAX_MARGIN_MM):
            return f"Set the edge margin from 0 to {MAX_MARGIN_MM:g} mm."
        if not (type(self.total) is int and 0 <= self.total <= MAX_TOTAL):
            return f"Set the total copies from 1 to {MAX_TOTAL}."
        if type(self.sheet) is not int or self.sheet < 1:
            return "Sheets are numbered from 1."
        return None


@dataclass(frozen=True)
class Layout:
    """Where the copies go: the first is the original moved by `shift`, the rest a `step` apart."""
    columns: int
    rows: int
    shift: tuple[float, float]
    step: tuple[float, float]
    total: int = 0      # copies on all sheets; 0 is one full sheet
    sheet: int = 1

    @property
    def full(self):
        """How many copies one sheet has room for."""
        return self.columns * self.rows

    @property
    def sheets(self):
        return max(1, math.ceil(self.total / self.full))

    def on_sheet(self, sheet):
        return min(self.full, self.total - (sheet - 1) * self.full) if self.total else self.full

    @property
    def count(self):
        """The copies on this sheet. The last one can be part empty."""
        return self.on_sheet(self.sheet)

    def offsets(self):
        return tuple((self.shift[0] + column * self.step[0], self.shift[1] + row * self.step[1])
                     for row in range(self.rows) for column in range(self.columns))[:self.count]

    def describe(self):
        text = f"{_copies(self.count)}, {self.columns} × {self.rows} (columns × rows)"
        return f"Sheet {self.sheet} of {self.sheets}: {text}" if self.sheets > 1 else text

    def describe_all(self):
        """Every sheet at once, for the Matrix Copy window."""
        if self.sheets == 1:
            return self.describe()
        return f"{_copies(self.total)} on {self.sheets} sheets, {self.columns} × {self.rows} (columns × rows) on a full one"

    def sheet_titles(self):
        return [f"Sheet {sheet} of {self.sheets} ({_copies(self.on_sheet(sheet))})"
                for sheet in range(1, self.sheets + 1)]


def _copies(count):
    return "1 copy" if count == 1 else f"{count} copies"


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
    layout = Layout(columns, rows, shift, (width + options.gap_x, height + options.gap_y), options.total, options.sheet)
    if layout.sheets > MAX_SHEETS:
        raise ValueError(f"The copies need {layout.sheets} sheets. Use {MAX_SHEETS} or fewer.")
    if options.sheet > layout.sheets:
        raise ValueError(f"There is no sheet {options.sheet}. The copies fit on {layout.sheets}.")
    points = sum(len(path.points) for path in artwork.paths)
    count = layout.on_sheet(1)
    if count > MAX_COPIES or (count > 1 and count * points > MAX_POINTS):
        most = max(1, min(MAX_COPIES, MAX_POINTS // points))
        raise ValueError(f"{count} copies are too many for one sheet. Use {most} or fewer, "
                         + ("or turn off Fill page." if options.fill else "in fewer columns or rows."))
    return layout


def registration_errors(layout):
    """Why a job that scans marks cannot be cut with this Layout (None without Matrix Copy)."""
    # Fill page can hold a single copy, but it still moves it away from where it was printed.
    # One copy a sheet, left in place, is a printed sheet cut several times over: marks are right.
    changed = layout is not None and (layout.on_sheet(1) > 1 or layout.shift != (0.0, 0.0))
    return [REGISTRATION_ERROR] if changed else []


def in_force(options):
    """`options`, or None when they leave the job as it is: one copy where the original was."""
    return options if options and (moves_copies(options) or options.total > 1) else None


def moves_copies(options):
    """Whether any copy is cut away from where the original is, where no marks can place it."""
    return options.fill or (options.columns * options.rows > 1 and options.total != 1)


def next_sheet(options, layout):
    """The options once the sheet of `layout` is cut: the next sheet, or the first again after the
    last. None when there is only one."""
    if options is None or layout is None or layout.sheets == 1:
        return None
    return replace(options, sheet=layout.sheet % layout.sheets + 1)


def sheet_cut_message(layout):
    """What Send says when the sheet of `layout` is cut and there are more of them."""
    if layout.sheet == layout.sheets:
        return f"All {layout.sheets} sheets cut."
    return (f"Sheet {layout.sheet} of {layout.sheets} cut. Load sheet {layout.sheet + 1}, "
            "then choose Send to Cutter.")


def apply(artwork, layout):
    """`artwork` with every copy's paths, one copy after another. Path n of copy k is k * paths + n."""
    # A path's `shape` says which contours are one object's, so no two copies may share one.
    span = max((path.shape for path in artwork.paths if path.shape is not None), default=-1) + 1
    return replace(artwork, paths=tuple(
        replace(path, points=tuple((x + dx, y + dy) for x, y in path.points),
                shape=None if path.shape is None else path.shape + copy * span)
        for copy, (dx, dy) in enumerate(layout.offsets()) for path in artwork.paths))


def preview(artwork, options, sheet_mm):
    """(the copied artwork of `options.sheet`, its Layout, summary, usable) for the Matrix Copy window.
    Copies that run off the sheet are still drawn, with how many would fit from where the original is."""
    layout = arrange(artwork, options, sheet_mm)
    copied = apply(artwork, layout)
    left, top, right, bottom = artwork.bounds
    # The first sheet is the fullest, whichever one is drawn.
    count = layout.on_sheet(1)
    x, y = left + layout.shift[0], top + layout.shift[1]
    x1 = x + (min(count, layout.columns) - 1) * layout.step[0] + right - left
    y1 = y + (math.ceil(count / layout.columns) - 1) * layout.step[1] + bottom - top
    if x >= -1e-6 and y >= -1e-6 and x1 <= sheet_mm[0] + 1e-6 and y1 <= sheet_mm[1] + 1e-6:
        return copied, layout, layout.describe_all(), True
    columns = fits(sheet_mm[0] - left, right - left, options.gap_x)
    rows = fits(sheet_mm[1] - top, bottom - top, options.gap_y)
    if left < 0 or top < 0 or not columns or not rows:
        return copied, layout, "The original runs off the sheet. Turn on Fill page or choose a larger sheet.", False
    return copied, layout, (f"The copies run off the sheet. {columns} × {rows} (columns × rows) fit from here. "
                            "For more, turn on Use more sheets."), False


def starting_options(remembered=None, active=None):
    """What the window opens with: the copies in force, else the last ones used."""
    return replace(active or remembered or Options(), sheet=1)


def button_label(options):
    """Send's button: what is set, so copies are never a surprise."""
    if options is None:
        return "Matrix Copy…"
    text = "Fill Page" if options.fill else f"{options.columns} × {options.rows}"
    return f"Matrix Copy: {text}, {_copies(options.total)}…" if options.total else f"Matrix Copy: {text}…"
