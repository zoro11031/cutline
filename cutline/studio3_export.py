"""A Design project as a Silhouette Studio `.studio3` document.

Turns a project's objects into the shapes and styles `studio3_document.write_document` takes. Paths keep their
cubic curves and ellipses are written as four curves, both exact through the object's rotation and flips (an affine
map keeps a Bezier a Bezier); other objects go as the outlines Cutline cuts. Score lines go with cutting off, in a
line color no other object uses: how Studio stores a scoring action is not known, so a note asks for it to be
chosen in Send. Images go as placed; one with a cut outline goes as Cutline prints it, trimmed to the outline with
its bleed, under the outline. What the writer cannot represent yet is refused by name rather than approximated: a
line color that is cut on some objects and not others (Studio keeps cut per line color), objects above or left of the
page, and mats other than the CAMEO 12x12 and 12x24.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
from io import BytesIO
from pathlib import Path

from . import editor_model, files, regmarks, sticker_print, studio3_document
from .studio3 import Studio3Error
from .studio3_paths import Outline, PlacedImage, Vertex

KAPPA = 4 * (math.sqrt(2) - 1) / 3   # a quarter ellipse as one cubic
MATS = {"cameo-12x12": "12x12", "cameo-12x24": "12x24"}   # Cutline's mat keys -> Studio's mat names


# Line colors for Score lines whose own color another object uses. Not red, which Studio's cut table always lists.
SCORE_COLORS = ("#0000ff", "#00c000", "#ff00ff", "#00c0c0", "#ff8000", "#8000ff")


class ExportError(ValueError):
    pass


def save(path, data):
    path = Path(path)
    if path.suffix.lower() != ".studio3":
        path = path.with_name(path.name + ".studio3")
        if path.exists():
            raise ExportError(f"{path.name} already exists. Choose it in the dialog to replace it.")
    return files.write(path, data)


def _placer(shape):
    """Map a point in the object's own 0..1 frame to the page, rotation and flips included."""
    orient = shape.orienter()
    return lambda point: orient(shape.x + point[0] * shape.width, shape.y + point[1] * shape.height)


def _offset(tip, anchor):
    return None if tip is None else (tip[0] - anchor[0], tip[1] - anchor[1])


def _curved_outline(shape):
    return tuple(_ring_outline(shape, points, handles) for points, handles in shape.rings())


def _ring_outline(shape, points, handles):
    place = _placer(shape)
    anchors = [place(p) for p in points]
    vertices = []
    for anchor, handle in zip(anchors, handles):
        incoming = place(handle[0]) if handle else None
        outgoing = place(handle[1]) if handle else None
        vertices.append(Vertex(anchor, _offset(incoming, anchor), _offset(outgoing, anchor)))
    return Outline(shape.kind, bool(shape.closed), tuple(vertices))


def _ellipse_outline(shape):
    """Four cubics through the right, bottom, left and top points of the ellipse's box."""
    place = _placer(shape)
    k = KAPPA / 2
    # (point, incoming tip, outgoing tip) in the 0..1 frame, going right -> bottom -> left -> top (y down).
    frame = (((1, .5), (1, .5 - k), (1, .5 + k)), ((.5, 1), (.5 + k, 1), (.5 - k, 1)),
             ((0, .5), (0, .5 + k), (0, .5 - k)), ((.5, 0), (.5 - k, 0), (.5 + k, 0)))
    vertices = []
    for point, incoming, outgoing in frame:
        anchor = place(point)
        vertices.append(Vertex(anchor, _offset(place(incoming), anchor), _offset(place(outgoing), anchor)))
    return (Outline("Ellipse", True, tuple(vertices)),)


def _outline_from_paths(shape):
    return tuple(Outline(shape.kind, path.closed, tuple(Vertex(point, None, None) for point in path.points))
                 for path in shape.paths() if len(path.points) >= 2)


def outlines(shape):
    """The object's geometry as studio3 subpaths in page mm."""
    if shape.handles:
        return _curved_outline(shape)
    if shape.kind == "Ellipse":
        return _ellipse_outline(shape)
    return _outline_from_paths(shape)


def placed_image(shape):
    """A Sticker's image where Studio keeps it: pixels over a -1..1 square, mapped to the page in mm."""
    if shape.contours:
        try:
            pixels, left, top, scale = sticker_print.stamp(shape)
        except ValueError as error:
            raise ExportError(str(error)) from error
        data = BytesIO()
        pixels.save(data, "PNG")
        half_w, half_h = pixels.width / scale / 2, pixels.height / scale / 2
        return PlacedImage(shape.sticker.name, data.getvalue(), (half_w, 0, left + half_w, 0, half_h, top + half_h))
    place = _placer(shape)
    center, right, bottom = place((.5, .5)), place((1, .5)), place((.5, 1))
    return PlacedImage(shape.sticker.name, shape.sticker.png_bytes(),
                       (right[0] - center[0], bottom[0] - center[0], center[0],
                        right[1] - center[1], bottom[1] - center[1], center[1]))


def _rgba(color, default):
    if not color:
        return default
    value = color.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (1.0,)


def _name(shape, index):
    return shape.name or f"{shape.kind} {index + 1}"


def _line_color(shape):
    return shape.stroke.lower() or "#000000"


def spare_colors():
    """Line colors to try for an object that needs one nothing else uses."""
    return itertools.chain(SCORE_COLORS, map("#{:06x}".format, range(1, 1 << 24)))


def score_colors(scores, others):
    """{a Score line's color in the design: its color in the file}, given the Score lines and the other objects.
    Studio picks an action per line color, so a color another object uses is replaced by one nothing uses."""
    others = {_line_color(shape) for shape in others}
    scored = dict.fromkeys(_line_color(shape) for shape in scores)
    used, colors = others | set(scored), {}
    for color in scored:
        if color in others:
            colors[color] = next(c for c in spare_colors() if c not in used)
            used.add(colors[color])
        else:
            colors[color] = color
    return colors


def _action(project, shape):
    """What is done along the object's outline, as Send does it: "Cut", "Score", or "None" for an object on a layer
    set not to cut or with a sketch fill that leaves the outline out."""
    off = {layer.name for layer in project.layers if not layer.cut}
    if editor_model._home(shape, project.layers) in off or not editor_model.outline_cut(shape):
        return "None"
    return shape.action


def cuts_every_outline(project):
    """Whether every visible object's outline is cut, so a program that reads each outline as a cut is right."""
    return all(_action(project, shape) == "Cut" for shape in project.shapes if editor_model.shown(project, shape))


def shape_problem(shape, index, cut, cut_by_color):
    """Why this object cannot go in a .studio3 yet, or None. `cut_by_color` collects each line color's cut
    setting as objects are checked, since Studio keeps one per line color."""
    points = [point for path in shape.paths() for point in path.points]   # an image itself may run off the page
    if min(x for x, _ in points) < 0 or min(y for _, y in points) < 0:
        return f"{_name(shape, index)} reaches above or left of the page. Move it onto the page."
    key = _line_color(shape)
    if cut_by_color.setdefault(key, cut) != cut:
        return (f"Line color {key} mixes Cut and non-Cut objects. Studio stores one cut setting per line color; "
                "assign a different line color to objects that should not cut.")
    return None


def mat_name(project):
    """Studio's mat name for the project's mat, or ExportError naming the one Studio files cannot hold yet."""
    if project.mat in MATS:
        name = MATS[project.mat]
    elif project.mat == "auto":
        width, height = studio3_document.MATS["12x12"]
        name = "12x12" if project.width <= width and project.height <= height else "12x24"
    else:
        raise ExportError(f"The {project.mat} mat cannot be saved in a .studio3 yet; "
                          "choose the CAMEO 12x12 or 12x24 mat in Page Setup.")
    width, height = studio3_document.MATS[name]
    if project.width > width or project.height > height:
        raise ExportError(f"A {project.width:g} x {project.height:g} mm page does not fit Studio's {name} mat.")
    return name


def studio3_marks(project):
    """(marks for studio3_document.write_document, or None; a note, or "") for the design's registration marks.
    Studio stores its default three-mark pattern with an inset per side, an arm length and a thickness."""
    registration = project.registration
    if registration is None:
        return None, ""
    if registration.pattern != regmarks.THREE or not registration.card_maker_shape:
        return None, ("Registration marks are not saved: Studio's file holds only the three-mark pattern with "
                      "a 5 mm square. Turn them on in Studio's Page Setup.")
    marks = registration.on_page(project.width, project.height)
    insets = marks.insets_mm or (marks.inset_mm,) * 4
    return (*insets, marks.length_mm, marks.thickness_mm), ""


def document(project, *, images=True):
    """(bytes of a .studio3 document, notes on what it leaves out). Raises ExportError when it cannot be written.
    `images` False leaves placed images out."""
    shapes, styles, cut_by_color = [], [], {}
    # Hidden objects and layers stay out, as on the canvas; a layer set not to cut keeps its objects, uncut.
    chosen = [(i, shape) for i, shape in enumerate(project.shapes) if editor_model.shown(project, shape)]

    def scores(shape):
        return _action(project, shape) == "Score"

    def cuts(shape):
        return _action(project, shape) == "Cut"

    # An image is written with its outline only when something is done along it.
    drawn = [(index, shape, () if images and shape.sticker and not (cuts(shape) or scores(shape)) else outlines(shape))
             for index, shape in chosen]

    scored = score_colors([shape for _, shape, geometry in drawn if geometry and scores(shape)],
                          [shape for _, shape, geometry in drawn if geometry and not scores(shape)])
    # An uncut object with no line color of its own takes one nothing uses, or it would share the default's cut.
    taken = {_line_color(shape) for _, shape, geometry in drawn if geometry} | set(scored.values())
    uncut = next(color for color in spare_colors() if color not in taken)
    recolored = "#000000" in {_line_color(shape) for _, shape, geometry in drawn if geometry and cuts(shape)}
    unstroked = False
    for index, shape, geometry in drawn:
        if images and shape.sticker:
            shapes.append(placed_image(shape))
            styles.append(studio3_document.Style())
        if not geometry:
            continue
        if scores(shape):
            shape = dataclasses.replace(shape, stroke=scored[_line_color(shape)])
        cut = cuts(shape)
        if recolored and not shape.stroke and not cut:
            shape, unstroked = dataclasses.replace(shape, stroke=uncut), True
        if problem := shape_problem(shape, index, cut, cut_by_color):
            raise ExportError(problem)
        line = _rgba(shape.stroke, (0.0, 0.0, 0.0, 1.0))
        shapes.append(geometry)
        fill = _rgba("" if shape.sticker else shape.fill, None)
        styles.append(studio3_document.Style(line, max(0.0, shape.line_width_mm), fill, cut))
    if not shapes:
        raise ExportError("Nothing to save: the design has no visible objects on a layer that cuts.")
    marks, mark_note = studio3_marks(project)
    try:
        data = studio3_document.write_document(shapes, page_mm=(project.width, project.height),
                                               mat=mat_name(project), styles=styles, marks=marks)
    except Studio3Error as error:
        raise ExportError(str(error)) from error
    notes = [mark_note] if mark_note else []
    if scored:
        colors = " and ".join(color.upper() for color in dict.fromkeys(scored.values()))
        notes.append(f"Score lines are saved with cutting off, in line color {colors}. In Studio's Send, choose "
                     "Line, turn that color on and pick a scoring action.")
    if unstroked:
        notes.append(f"Objects that do not cut are saved with cutting off, in line color {uncut.upper()}.")
    if any(shape.kind == "Text" for _, shape in chosen):
        notes.append("Text is saved as outlines.")
    if any(shape.gradient or shape.pattern or shape.shadow for _, shape in chosen):
        notes.append("Shadows and pattern or gradient fills are left out.")
    if any(shape.line_corner != "corner" or shape.line_cap != "flat" or shape.print_line for _, shape in chosen):
        notes.append("Line corners, line ends and Print line are not saved. Set them in Studio's Line Style panel.")
    if any(shape.sketch or shape.edge for _, shape in chosen):
        notes.append("Sketch fills and edges are left out. Only the outlines are saved.")
    if project.mirrored:
        notes.append("Mirror when sent is not saved. In Studio, choose Emboss in its Emboss panel.")
    if project.layers or any(shape.layer.strip() for _, shape in chosen):
        notes.append("Layers and their materials are not saved; a .2mf keeps them.")
    return data, notes
