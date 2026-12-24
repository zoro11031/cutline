"""Split a design across several sheets: the plan both windows preview, and the files they save.

tiling.py clips paths to a rectangle. This module decides the rectangles. With registration
marks each sheet is an ordinary Print & Cut page: the marks are regmarks' own, and the part of
the design on the sheet stays out of their corners. Without marks it stays an edge margin away
from the paper edge.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import itertools
import json
from pathlib import Path
import shutil
import tempfile

from . import (actions, editor_model, emboss, geometry, graphtec, job, regmarks, stencilcraft, sticker_print,
               template, tiling, toolpath)
from .geometry import Rect

MAX_SHEETS = 100
MIN_MM, MAX_MM = 50.0, 1000.0
MIN_CONTENT_MM = 20.0
MAX_OVERLAP_MM = 50.0
DEFAULT_OVERLAP_MM = 5.0
DEFAULT_MARGIN_MM = 5.0
# Printers rarely reach closer to the paper edge than this.
PRINT_EDGE_MM = 5.0

UNTESTED = "Tiled sheets with registration marks have not been tried on a cutter. Test on scrap first."


def sheet_sizes():
    """(name, portrait width, portrait height) for each size offered: papers, then mats of another size."""
    found = [(name, sheet.portrait_width_mm, sheet.portrait_height_mm) for name, sheet in geometry.SHEETS.items()]
    found += [(graphtec.MAT_OPTIONS[key], width, height) for key, (_command, width, height) in graphtec.MATS.items()]
    return tuple(found)


@dataclass(frozen=True)
class Options:
    width: float     # the sheet, as it is loaded
    height: float
    overlap: float = DEFAULT_OVERLAP_MM
    registration: bool = True
    margin: float = DEFAULT_MARGIN_MM     # used without marks; marks set their own

    def problem(self):
        if not all(MIN_MM <= side <= MAX_MM for side in (self.width, self.height)):
            return f"Set the sheet size from {MIN_MM:g} to {MAX_MM:g} mm."
        if not 0 <= self.overlap <= MAX_OVERLAP_MM:
            return f"Set the overlap from 0 to {MAX_OVERLAP_MM:g} mm."
        if self.margin < 0:
            return "Set the edge margin to 0 mm or more."
        return None


@dataclass(frozen=True)
class Sheet:
    """One sheet that has something to cut or print."""
    number: int
    row: int            # from 0
    col: int
    window: Rect        # the part of the design on this sheet, in design coordinates
    paths: tuple[template.CutPath, ...]     # clipped, in sheet coordinates
    printed: tuple[int, ...]                # indices of project shapes that print here

    @property
    def place(self):
        return f"row {self.row + 1}, column {self.col + 1}"

    def title(self):
        return f"Sheet {self.number} ({self.place})"


@dataclass(frozen=True)
class Plan:
    project: editor_model.Project
    options: Options
    registration: editor_model.Registration | None
    marks: regmarks.Marks | None
    content: Rect       # where the design goes on every sheet
    area: Rect          # the part of the design that is split
    rows: int
    cols: int
    sheets: tuple[Sheet, ...]
    notes: tuple[str, ...]

    def offset(self, sheet):
        """What to add to a design coordinate to place it on this sheet."""
        return self.content.x - sheet.window.x, self.content.y - sheet.window.y

    def summary(self):
        count = len(self.sheets)
        text = f"{count} {'sheet' if count == 1 else 'sheets'}, {self.rows} × {self.cols} (rows × columns)"
        blank = self.rows * self.cols - count
        return text + (f", {blank} empty left out" if blank else "")


def _box(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def content_areas(width, height, marks, margin):
    """The rectangles on one sheet the design can use. Marks leave two: full width between
    the top and bottom marks, or full height between the left and right ones."""
    if marks is None:
        return (Rect(margin, margin, width - 2 * margin, height - 2 * margin),)
    zones = [zone.grown(regmarks.PADDING_MM) for zone in (*marks.corner_zones(), *marks.bboxes())]
    # Marks that reach past the middle of the sheet leave a side with no room at all.
    left = max((zone.x2 for zone in zones if zone.x < width / 2), default=width)
    right = min((zone.x for zone in zones if zone.x >= width / 2), default=0)
    top = max((zone.y2 for zone in zones if zone.y < height / 2), default=height)
    bottom = min((zone.y for zone in zones if zone.y >= height / 2), default=0)
    insets = marks.insets_mm or (marks.inset_mm,) * 4
    edge = [max(PRINT_EDGE_MM, side) for side in insets]
    return (Rect(edge[0], top, width - edge[0] - edge[2], bottom - top),
            Rect(left, edge[1], right - left, height - edge[1] - edge[3]))


def _printed_parts(shape):
    """What a printed object covers, as (rings, spare mm around them): the object, its shadow, and each
    piece of its line."""
    parts = []
    if sticker_print.prints_fill(shape):
        bleed = shape.sticker.bleed_mm if shape.sticker else 0
        rings = [path.points for path in shape.paths()] or [shape.frame().points]
        parts.append((rings, bleed))
        if shape.shadow:
            dx, dy = shape.shadow[:2]
            parts.append(([tuple((x + dx, y + dy) for x, y in ring) for ring in rings], bleed))
    if sticker_print.prints_line(shape):
        parts += [(rings, 0) for rings in sticker_print.line_area(shape)]
    return parts


def _reaches(parts, window):
    """Whether a printed object has ink in this part of the design."""
    for rings, spare in parts:
        grown = window.grown(spare)
        rect = (grown.x, grown.y, grown.x2, grown.y2)
        if any(tiling._rects_touch(_box(ring), rect) and tiling._clip_polyline_runs([*ring, ring[0]], rect)
               for ring in rings):
            return True
        # No outline crosses the window: it is all inside the object, or all outside.
        middle = (grown.x + grown.w / 2, grown.y + grown.h / 2)
        if toolpath._inside(middle, [edge for ring in rings for edge in toolpath._edges(tuple(ring), True)]):
            return True
    return False


CUSTOM = "Custom"
WHOLE_DESIGN = "Whole design"
EXPORT_LABEL, CUT_FILES_LABEL = "Export Print & Cut…", "Save Cut Files…"
CONTROL_NAMES = {"size": "Sheet size", "width": "Width", "height": "Height", "orientation": "Orientation",
                 "overlap": "Overlap", "registration": "Registration marks", "margin": "Edge margin", "show": "Show"}
HELP = {
    "size": "The paper or mat each part is cut from.",
    "overlap": "How much of the design neighboring sheets both hold, for joining them.",
    "registration": "On: a Print & Cut file with a page and a cut file for each sheet. "
                    "Off: a cut file for each sheet, for vinyl and other unprinted material.",
    "margin": "How far cuts stay from the edge of the sheet. Registration marks set their own margin.",
}


def size_name(width, height):
    """The offered size these sheet dimensions are, either way up, or CUSTOM."""
    sides = sorted((width, height))
    return next((name for name, w, h in sheet_sizes()
                 if all(abs(a - b) <= 0.05 for a, b in zip(sides, sorted((w, h))))), CUSTOM)


def starting_options(project):
    """The options the window opens with: Letter, whichever way up needs fewer sheets."""
    sheet = geometry.SHEETS["Letter"]
    options = Options(sheet.portrait_width_mm, sheet.portrait_height_mm,
                      registration=project.registration is not None or prints_anything(project))
    return fewest_sheets(project, options)


def resized(options, name):
    """`options` on the offered size `name`, the same way up."""
    short, long = next(sorted((w, h)) for label, w, h in sheet_sizes() if label == name)
    return replace(options, width=short, height=long) if options.width <= options.height else replace(
        options, width=long, height=short)


def file_stem(name):
    """What saved files are called for a design of this name."""
    return Path(name or "design").stem or "design"


def exported_message(name, count, opened):
    where = "opened in Send" if opened else "ready to open in Send → Printed Sheet"
    return (f"Saved {name} with {count} {'sheet' if count == 1 else 'sheets'}, {where}. Print at 100% scale. "
            "In Printed Sheet, choose each sheet before cutting it.")


def cut_files_message(folder, count):
    return f"Saved {count} cut {'file' if count == 1 else 'files'} in {folder.name}. Open each one to send it."


def prints_anything(project):
    return any(sticker_print.prints(shape) and editor_model.shown(project, shape) for shape in project.shapes)


def _uses_kerf(project):
    return project.kerf is not None and project.kerf.apply and project.kerf.width_mm > 0


def _drawing(project, options):
    """The cut paths to split. A Print & Cut file holds Cut lines only, as Export Print & Cut's does."""
    return replace(project, kerf=None, mirrored=False).artwork("Cut" if options.registration else editor_model.ALL_ACTIONS)


def plan(project, options):
    """How `project` splits, or ValueError saying what to change."""
    if problem := options.problem():
        raise ValueError(problem)
    if options.registration and project.mirrored:
        raise ValueError(emboss.MIRROR_WITH_MARKS)
    drawing = _drawing(project, options)
    if not drawing.paths:
        raise ValueError("Set a shape to Cut before tiling the design.")
    printed = {number: _printed_parts(shape) for number, shape in enumerate(project.shapes)
               if options.registration and sticker_print.prints(shape) and editor_model.shown(project, shape)}
    if options.registration:
        for shape in editor_model.live_shapes(project.shapes, project.layers):
            if shape.visible and shape.sticker and shape.action == "Cut" and not shape.contours:
                raise ValueError(f"Trace {shape.sticker.name} or set its action to None to print it without cutting.")
    boxes = [_box(path.points) for path in drawing.paths if path.points]
    for rings, spare in itertools.chain.from_iterable(printed.values()):
        x0, y0, x1, y1 = _union([_box(ring) for ring in rings])
        boxes.append((x0 - spare, y0 - spare, x1 + spare, y1 + spare))
    x0, y0, x1, y1 = _union(boxes)
    area = Rect(x0, y0, x1 - x0, y1 - y0)

    registration = marks = None
    if options.registration:
        registration = project.registration or editor_model.Registration.from_marks(
            regmarks.marks(options.width, options.height))
        marks = registration.on_page(options.width, options.height)
    choices = [rect for rect in content_areas(options.width, options.height, marks, options.margin)
               if min(rect.w, rect.h) >= MIN_CONTENT_MM]
    if not choices:
        raise ValueError("Choose a larger sheet. The registration marks leave no room for the design." if marks
                         else "Reduce the edge margin or choose a larger sheet.")
    choices = [rect for rect in choices if options.overlap < min(rect.w, rect.h)]
    if not choices:
        raise ValueError("Reduce the overlap or choose a larger sheet.")

    def grid(rect):
        return (tiling._axis_tiles(area.h, rect.h, rect.h - options.overlap),
                tiling._axis_tiles(area.w, rect.w, rect.w - options.overlap))

    content = min(choices, key=lambda rect: (grid(rect)[0] * grid(rect)[1], -rect.w * rect.h))
    rows, cols = grid(content)
    if rows * cols > MAX_SHEETS:
        raise ValueError(f"The design needs {rows * cols} sheets. Choose a larger sheet to use {MAX_SHEETS} or fewer.")

    path_boxes = [(path, _box(path.points)) for path in drawing.paths if path.points]
    sheets = []
    for row in range(rows):
        for col in range(cols):
            left = area.x + col * (content.w - options.overlap)
            top = area.y + row * (content.h - options.overlap)
            window = Rect(left, top, min(content.w, area.x2 - left), min(content.h, area.y2 - top))
            rect = (window.x, window.y, window.x2, window.y2)
            paths = tuple(replace(path, points=tuple((x + content.x, y + content.y) for x, y in path.points))
                          for whole, box in path_boxes if tiling._rects_touch(box, rect)
                          for path in tiling._clip_path_to_rect(whole, box, rect))
            inked = tuple(number for number, parts in printed.items() if _reaches(parts, window))
            if paths or inked:
                sheets.append(Sheet(len(sheets) + 1, row, col, window, paths, inked))
    notes = []
    if options.registration and any(shape.action == "Score" and shape.visible for shape in
                                    editor_model.live_shapes(project.shapes, project.layers)):
        notes.append("Score lines are left out of Print & Cut sheets.")
    if not options.registration and prints_anything(project):
        notes.append("Printed artwork is left out. Turn on registration marks to print it.")
    if project.mirrored:
        notes.append("Each sheet is mirrored when it is sent, to emboss from the back.")
    if options.registration and (kinds := stencilcraft.other_cuts(project)):
        notes.append(f"Print & Cut sheets do not keep which lines are {kinds}. Check the material and depth in Send "
                     "before you cut, or turn off registration marks to keep it.")
    if not options.registration:
        notes += [f"The Cut Edge outline of {name} joins different StencilCraft cuts, so its sheets cut it as a "
                  "plain Cut line. Check its material in Send before you cut." for name in _mixed_edges(project)]
    if _uses_kerf(project):
        notes.append("The design's kerf is not applied to tiled sheets.")
    return Plan(project, options, registration, marks, content, area, rows, cols, tuple(sheets), tuple(notes))


def fewest_sheets(project, options):
    """`options` turned to whichever orientation needs fewer sheets, portrait when they tie."""
    short, long = sorted((options.width, options.height))
    best = None
    for width, height in ((short, long), (long, short)):
        turned = replace(options, width=width, height=height)
        try:
            count = len(plan(project, turned).sheets)
        except ValueError:
            continue
        if best is None or count < best[0]:
            best = count, turned
    return best[1] if best else options


# Preview -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Scene:
    """What a preview draws, in millimeters: both windows paint the same scene."""
    width: float
    height: float
    fills: tuple = ()       # (rings, "#rrggbb" or "" for an image)
    paths: tuple = ()       # CutPath
    frames: tuple = ()      # (Rect, sheet number)
    overlaps: tuple = ()    # Rect
    marks: regmarks.Marks | None = None


def overview(plan):
    """The whole design with each sheet's part outlined."""
    area = plan.area
    pad = max(area.w, area.h) * 0.02 + 1
    dx, dy = pad - area.x, pad - area.y

    def moved(rect):
        return Rect(rect.x + dx, rect.y + dy, rect.w, rect.h)

    windows = [sheet.window for sheet in plan.sheets]
    overlaps = []
    if plan.options.overlap > 0:
        step_x, step_y = plan.content.w - plan.options.overlap, plan.content.h - plan.options.overlap
        overlaps += [Rect(area.x + col * step_x, area.y, plan.options.overlap, area.h) for col in range(1, plan.cols)]
        overlaps += [Rect(area.x, area.y + row * step_y, area.w, plan.options.overlap) for row in range(1, plan.rows)]
    shapes = plan.project.shapes
    printed = sorted({number for sheet in plan.sheets for number in sheet.printed})
    drawing = _drawing(plan.project, plan.options)
    return Scene(area.w + 2 * pad, area.h + 2 * pad,
                 fills=tuple(fill for number in printed for fill in _fills(shapes[number], dx, dy)),
                 paths=tuple(replace(path, points=tuple((x + dx, y + dy) for x, y in path.points))
                             for path in drawing.paths),
                 frames=tuple((moved(window), sheet.number) for window, sheet in zip(windows, plan.sheets)),
                 overlaps=tuple(moved(rect) for rect in overlaps))


def sheet_scene(plan, sheet):
    """One sheet as it is printed and cut."""
    dx, dy = plan.offset(sheet)
    window = Rect(plan.content.x, plan.content.y, sheet.window.w, sheet.window.h)
    return Scene(plan.options.width, plan.options.height,
                 fills=tuple(fill for number in sheet.printed for fill in _fills(plan.project.shapes[number], dx, dy)),
                 paths=sheet.paths, frames=((window, 0),), marks=plan.marks)


def _fills(shape, dx, dy):
    """What an object prints, as Scene.fills holds it."""
    def moved(rings):
        return tuple(tuple((x + dx, y + dy) for x, y in ring) for ring in rings)

    if sticker_print.prints_fill(shape):
        yield (moved([path.points for path in shape.paths()] or [shape.frame().points]),
               "" if shape.sticker or shape.pattern else shape.fill)
    if sticker_print.prints_line(shape):
        yield moved(ring for rings in sticker_print.line_area(shape) for ring in rings), sticker_print.line_color(shape)


# Files -------------------------------------------------------------------------------------------

def _refuse_blocked(built, sheet):
    if built.blocked:
        raise ValueError(f"Fix these cut checks on sheet {sheet.number} before exporting.\n" + "\n".join(built.blocked[:4]))


def export_print_and_cut(path, plan, *, cutter):
    """One Print & Cut file holding every sheet: a PDF page and a cut file each."""
    if plan.marks is None:
        raise ValueError("Turn on registration marks to export Print & Cut sheets.")
    if not any(sheet.paths for sheet in plan.sheets):
        raise ValueError("Set a shape to Cut before tiling the design.")
    size = (plan.options.width, plan.options.height)
    rows, cut_files = [], {}
    for sheet in plan.sheets:
        rows.append(dict(sheet=sheet.number, frontPage=sheet.number, backPage=None, cards=len(sheet.paths),
                         svg=f"sheet-{sheet.number}.svg", tile=[sheet.row + 1, sheet.col + 1]))
        drawing = replace(_drawing(plan.project, plan.options), paths=sheet.paths, width_mm=size[0], height_mm=size[1],
                          page_size_mm=size, sheet_marks=None)
        if sheet.paths:
            built = job.build(cutter=cutter, imported=drawing, use_document_page=True, registration=True,
                              mat=plan.project.mat, offset_mm=(0, 0), **plan.registration.job_options())
            _refuse_blocked(built, sheet)
            cut_files[f"sheet-{sheet.number}.svg"] = template.write_svg(None, built.grid, sheet.paths)
        else:   # printed only: the file still lists it, so every PDF page has its row
            grid = geometry.Grid("imported", "Document Size", size[0] <= size[1], *size,
                                 geometry.card("standard"), 0, 0, (), 0.0, 0.0)
            cut_files[f"sheet-{sheet.number}.svg"] = template.write_svg(None, grid, ())
    manifest = sticker_print.manifest(plan.marks, plan.registration, plan.project.mat, rows)
    manifest["tiles"] = dict(rows=plan.rows, columns=plan.cols, overlap=plan.options.overlap)
    pages = ((plan.marks, _sheet_images(plan, sheet)) for sheet in plan.sheets)
    return sticker_print.write_archive(Path(path), manifest, pages, cut_files)


def _sheet_images(plan, sheet):
    """The printed artwork of one sheet, rasterized in design space and moved onto it."""
    dx, dy = plan.offset(sheet)
    window = sheet.window
    for number in sheet.printed:
        shape = plan.project.shapes[number]
        name = shape.sticker.name if shape.sticker else shape.name or shape.kind
        for label, placed in sticker_print.placed_images(shape, name, window):
            placed = _cropped(placed, window)
            if placed is None:
                continue
            pixels, x, y, scale = placed
            placed = pixels, x + dx, y + dy, scale
            sticker_print.check_print_area(label, placed, plan.marks)
            yield placed


def _cropped(placed, window):
    """The pixels inside the window, or None when none of them print."""
    pixels, x, y, scale = placed
    left, top = max(0, round((window.x - x) * scale)), max(0, round((window.y - y) * scale))
    right = min(pixels.width, round((window.x2 - x) * scale))
    bottom = min(pixels.height, round((window.y2 - y) * scale))
    if left >= right or top >= bottom:
        return None
    pixels = pixels.crop((left, top, right, bottom))
    if pixels.getchannel("A").getbbox() is None:
        return None
    return pixels, x + left / scale, y + top / scale, scale


def _edge_cuts(project, layer, holder):
    """{StencilCraft kind of cut and its settings: an object's `extra`} for what a Cut Edge outline joins."""
    operations = json.loads(stencilcraft.kept_operations(project.extra) or '{"operations": []}')["operations"]
    first = project.layers[0].name if project.layers else ""
    return {stencilcraft.cut_settings(shape, operations): shape.extra
            for shape in editor_model.live_shapes(project.shapes, project.layers)
            if shape.visible and shape.action == "Cut" and shape.holder == holder
            and (shape.layer.strip() or first) == layer}


def _mixed_edges(project):
    """The Cut Edge layers that join objects StencilCraft cuts in different ways."""
    return [layer.name for layer in project.layers if layer.cut_edge
            and any(len(_edge_cuts(project, layer.name, holder)) > 1 for holder in (None, *actions.HOLDER_SETTINGS))]


def sheet_project(plan, sheet):
    """One sheet without marks as a design of its own. Objects wholly on the sheet stay as they
    are; one that crosses its edge becomes the lines that are on it. Layers keep their settings."""
    dx, dy = plan.offset(sheet)
    project = plan.project
    live = editor_model.live_shapes(project.shapes, project.layers)
    edged = {layer.name for layer in project.layers if layer.cut_edge}
    first = project.layers[0].name if project.layers else ""
    holders = {label: holder for holder, label in actions.HOLDER_SETTINGS.items()}
    window = sheet.window
    whole = {}
    for number in {path.shape for path in sheet.paths} - {None}:
        x0, y0, x1, y1 = _union([_box(path.points) for path in
                                 (*live[number].paths(), *editor_model.sketch_lines(live[number]))])
        whole[number] = (window.x <= x0 and window.y <= y0 and x1 <= window.x2 and y1 <= window.y2
                         and (live[number].layer.strip() or first) not in edged)
    shapes, kept = [], set()
    for path in sheet.paths:
        if path.shape is None:   # the welded outline of a Cut Edge layer
            holder = holders.get(path.layer[-1])
            cuts = _edge_cuts(project, path.layer[0], holder)
            shapes.append(replace(editor_model.shape_from_path(path), layer=path.layer[0], holder=holder,
                                  extra=editor_model.reshaped_extra(*cuts.values()) if len(cuts) == 1 else ""))
            continue
        original = live[path.shape]
        if whole[path.shape]:
            if path.shape not in kept:
                kept.add(path.shape)
                if original.sticker:   # its cut lines, without the image
                    original = editor_model.styled_contours(original.paths(), original, compound=True)
                shapes.append(replace(original, x=original.x + dx, y=original.y + dy, group=None,
                                      fill="", gradient=(), pattern=(), shadow=()))
            continue
        shapes.append(replace(editor_model.shape_from_path(path), fill="", layer=original.layer, stroke=original.stroke,
                              action=original.action, holder=original.holder, name=original.name,
                              extra=editor_model.reshaped_extra(original.extra)))
    layers = tuple(replace(layer, cut_edge=False) for layer in project.layers)
    return editor_model.Project(plan.options.width, plan.options.height, tuple(shapes), None, project.mat, (), layers,
                                extra=stencilcraft.kept_operations(project.extra), mirrored=project.mirrored)


def _new_folder(parent, name):
    """A folder that does not exist yet, so no earlier export is replaced."""
    for number in range(1, 1000):
        folder = parent / (name if number == 1 else f"{name} {number}")
        if not folder.exists():
            return folder
    raise ValueError(f"Choose another folder. {parent.name} has too many exports named {name}.")


def export_cut_files(parent, name, plan, *, cutter):
    """One Cutline design per sheet in a new folder under `parent`. Returns the folder."""
    if plan.marks is not None:
        raise ValueError("Turn off registration marks to save cut files.")
    parent = Path(parent)
    target = _new_folder(parent, f"{name} tiles")
    digits = max(2, len(str(len(plan.sheets))))
    # Written aside and renamed, so a failed export leaves nothing half done.
    with tempfile.TemporaryDirectory(dir=parent) as scratch:
        folder = Path(scratch) / "tiles"
        folder.mkdir()
        for sheet in plan.sheets:
            project = sheet_project(plan, sheet)
            built = job.build(cutter=cutter, imported=project.artwork(editor_model.ALL_ACTIONS), use_document_page=True,
                              registration=False, mat=project.mat, offset_mm=(0, 0))
            _refuse_blocked(built, sheet)
            editor_model.save_project(
                folder / f"sheet-{sheet.number:0{digits}d}-row-{sheet.row + 1}-column-{sheet.col + 1}.scc-template", project)
        shutil.move(folder, target)
    return target
