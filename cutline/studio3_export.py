"""A Design project as a Silhouette Studio `.studio3` document.

Turns a project's objects into the shapes and styles `studio3_document.write_document` takes. Paths keep their
cubic curves and ellipses are written as four curves, both exact through the object's rotation and flips (an affine
map keeps a Bezier a Bezier); other objects go as the outlines Cutline cuts. What the writer cannot represent yet is
refused by name rather than approximated: Score, a line colour that is cut on some objects and not others (Studio
keeps cut per line colour), objects above or left of the page, and mats other than the CAMEO 12x12 and 12x24.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile

from . import editor_model, studio3_document
from .studio3 import Studio3Error
from .studio3_paths import Outline, Vertex

KAPPA = 4 * (math.sqrt(2) - 1) / 3   # a quarter ellipse as one cubic
MATS = {"cameo-12x12": "12x12", "cameo-12x24": "12x24"}   # Cutline's mat keys -> Studio's mat names


class ExportError(ValueError):
    pass


def save(path, data):
    path = Path(path)
    if path.suffix.lower() != ".studio3":
        path = path.with_name(path.name + ".studio3")
        if path.exists():
            raise ExportError(f"{path.name} already exists. Choose it in the dialog to replace it.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _placer(shape):
    """Map a point in the object's own 0..1 frame to the page, rotation and flips included (Shape._cut_path)."""
    cx, cy = shape.x + shape.width / 2, shape.y + shape.height / 2
    r = math.radians(shape.rotation)
    c, s = math.cos(r), math.sin(r)
    fx, fy = (-1 if shape.flip_x else 1), (-1 if shape.flip_y else 1)

    def place(point):
        x, y = shape.x + point[0] * shape.width, shape.y + point[1] * shape.height
        return (cx + c * fx * (x - cx) - s * fy * (y - cy), cy + s * fx * (x - cx) + c * fy * (y - cy))
    return place


def _offset(tip, anchor):
    return None if tip is None else (tip[0] - anchor[0], tip[1] - anchor[1])


def _path_outline(shape):
    place = _placer(shape)
    anchors = [place(p) for p in shape.points]
    handles = shape.handles or ((),) * len(anchors)
    vertices = []
    for anchor, handle in zip(anchors, handles):
        incoming = place(handle[0]) if handle else None
        outgoing = place(handle[1]) if handle else None
        vertices.append(Vertex(anchor, _offset(incoming, anchor), _offset(outgoing, anchor)))
    return (Outline("Path", bool(shape.closed), tuple(vertices)),)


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
    if shape.kind == "Path" and shape.handles:
        return _path_outline(shape)
    if shape.kind == "Ellipse":
        return _ellipse_outline(shape)
    return _outline_from_paths(shape)


def _rgba(colour, default):
    if not colour:
        return default
    value = colour.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (1.0,)


def _name(shape, index):
    return shape.name or f"{shape.kind} {index + 1}"


def shape_problem(shape, index, cut, cut_by_colour):
    """Why this object cannot go in a .studio3 yet, or None. `cut_by_colour` collects each line colour's cut
    setting as objects are checked, since Studio keeps one per line colour."""
    if shape.action == "Score":
        return f"{_name(shape, index)} is set to Score, which Studio files cannot hold yet. Set it to Cut or None."
    box = editor_model.bounds((shape,))
    if box.x < 0 or box.y < 0:
        return f"{_name(shape, index)} reaches above or left of the page. Move it onto the page."
    key = shape.stroke.lower() or "#000000"
    if cut_by_colour.setdefault(key, cut) != cut:
        return (f"Objects with line colour {key} are cut and not cut. Studio keeps one setting per line colour; "
                "give the objects that should not cut another line colour.")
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


def document(project):
    """(bytes of a .studio3 document, notes on what it leaves out). Raises ExportError when it cannot be written."""
    shapes, styles, cut_by_colour = [], [], {}
    # Hidden objects and layers stay out, as on the canvas; a layer set not to cut keeps its objects, uncut.
    chosen = [(i, shape) for i, shape in enumerate(project.shapes) if editor_model.shown(project, shape)]
    no_cut = {layer.name for layer in project.layers if not layer.cut}
    for index, shape in chosen:
        geometry = outlines(shape)
        if not geometry:
            continue
        cut = shape.action == "Cut" and shape.layer.strip() not in no_cut
        if problem := shape_problem(shape, index, cut, cut_by_colour):
            raise ExportError(problem)
        line = _rgba(shape.stroke, (0.0, 0.0, 0.0, 1.0))
        shapes.append(geometry)
        styles.append(studio3_document.Style(line, max(0.0, shape.line_width_mm), _rgba(shape.fill, None), cut))
    if not shapes:
        raise ExportError("Nothing to save: the design has no visible objects on a layer that cuts.")
    try:
        data = studio3_document.write_document(shapes, page_mm=(project.width, project.height),
                                               mat=mat_name(project), styles=styles)
    except Studio3Error as error:
        raise ExportError(str(error)) from error
    notes = []
    if project.registration is not None:
        notes.append("Registration marks are not saved; turn them on in Studio's Page Setup.")
    if any(shape.kind in ("Text", "Sticker") or shape.gradient or shape.pattern for _, shape in chosen):
        notes.append("Text is saved as outlines, and images and pattern or gradient fills are left out.")
    if project.layers or any(shape.layer.strip() for _, shape in chosen):
        notes.append("Layers and their materials are not saved; a .2mf keeps them.")
    return data, notes
