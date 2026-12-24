"""Emboss and Score & Emboss: lines for an embossing tool along or inside a shape.

The tool is a ball tip that presses the sheet into a soft mat. It has no blade, so its lines go
to the cutter as a pen's do, and they use the Score action, which a kerf never moves. Straight
fills are sketch fills (sketch.py) and stay adjustable in Properties. Concentric and spiral fills
are drawn here from insets of the outline.

Score & Emboss first scores the outline with the blade in holder 1, then presses along lines
inside it with the tool in holder 2.
"""

from __future__ import annotations

import dataclasses
import math

from . import editor_model as model
from . import insets, sketch

PATTERNS = {"outline": "None", "lines": "Lines", "crosshatch": "Crosshatch", "concentric": "Concentric",
            "spiral": "Spiral"}
# Tip diameters from the Studio 5.0 manual. How far inside the scored edge Studio presses is not
# published: here the tip's side runs along the edge, and each further line is half a tip in.
TIPS_MM = {"fine": 1.0, "wide": 3.0}
TIPS = {"fine": "Fine (1 mm)", "wide": "Wide (3 mm)"}
PASSES = (1, 10)
HOLDERS = (1, 2)
DEFAULT_SPACING_MM = 1.0
SCORE_COLOR, EMBOSS_COLOR = "#ff0000", "#0000ff"      # as Studio colors them
NAME = "Emboss lines"

TOO_DENSE = "The emboss fill has too many lines for this shape. Increase its spacing."
MIRROR_WITH_MARKS = ("A design mirrored for embossing cannot use registration marks: the cutter would look for the "
                     "marks on the wrong side of the sheet. Turn off Registration marks, or Mirror when sent in the "
                     "Emboss panel.")
MIRROR_NOTE = "Mirrored for embossing from the back. Load the sheet face down."


@dataclasses.dataclass(frozen=True)
class Settings:
    pattern: str = "outline"
    spacing_mm: float = DEFAULT_SPACING_MM
    angle: int = 45
    score: bool = False
    tip: str = "fine"           # with score
    passes: int = 1             # with score: lines inside the scored edge
    holder: int = 2             # without score

    def check(self):
        if self.pattern not in PATTERNS or self.tip not in TIPS_MM or self.holder not in HOLDERS:
            raise ValueError("Choose an emboss pattern, tip and tool holder.")
        low, high = sketch.SPACING_MM
        if not math.isfinite(self.spacing_mm) or not low <= self.spacing_mm <= high:
            raise ValueError(f"Enter a spacing from {low:g} to {high:g} mm.")
        if not PASSES[0] <= self.passes <= PASSES[1]:
            raise ValueError(f"Enter {PASSES[0]} to {PASSES[1]} emboss lines.")


def is_lines(shape):
    """Whether an object is lines this module made, which are not embossed again."""
    return shape.name == NAME and shape.action == "Score"


def _made(shape, holder, drawn):
    """An object of emboss lines, on the layer of the shape they press."""
    return dataclasses.replace(drawn, action="Score", stroke=EMBOSS_COLOR, fill="", holder=holder,
                               layer=shape.layer, name=NAME)


def _lines(rings, shape, settings):
    """The emboss objects for one closed shape."""
    holder = 2 if settings.score else settings.holder
    # What to press before the fill, each entry an inset of the outline. The fill starts at the last one.
    depths = [0.0]
    if settings.score:
        half = TIPS_MM[settings.tip] / 2
        depths = [half * (i + 1) for i in range(settings.passes)]
    edges = [(depth, inset) for depth in depths if (inset := insets.inset(rings, depth))]
    if not edges:
        raise ValueError(f"No emboss line fits inside this shape. Choose the Fine tip or a shape wider than "
                         f"{TIPS_MM[settings.tip]:g} mm.")
    before, (start, inner) = [ring for _depth, inset in edges[:-1] for ring in inset], edges[-1]
    made = []
    if settings.pattern in ("lines", "crosshatch"):
        fill = sketch.make(settings.pattern, settings.spacing_mm, settings.angle, 0, 0, True)
        if before:
            made.append(model.compound_shape(before))
        made.append(dataclasses.replace(model.compound_shape(inner), sketch=fill))
        model.sketch_lines(made[-1])        # raises ValueError for too many
    elif settings.pattern == "spiral":
        if before:
            made.append(model.compound_shape(before))
        made.extend(model.shape_from_path(model.template.CutPath(tuple(line), closed=False))
                    for line in insets.spiral(insets.levels(rings, start, settings.spacing_mm, TOO_DENSE)))
    else:
        if settings.pattern == "concentric":
            inner = [ring for _depth, level in insets.levels(rings, start, settings.spacing_mm, TOO_DENSE)
                     for ring in level]
        made.append(model.compound_shape([*before, *inner]))
    return [_made(shape, holder, drawn) for drawn in made]


_last = None


def add_lines(shapes, selection, settings):
    """Emboss lines on every selected shape, as (shapes, the new objects).

    The shapes themselves stay. With `score` they become the scored edge, grouped with their
    lines; without it their action is None, so only the lines are pressed."""
    global _last
    selection = tuple(selection)
    # The canvas preview, the summary and Apply ask for the same lines in turn.
    if _last and _last[0] is shapes and _last[1:3] == (selection, settings):
        return _last[3]
    settings.check()
    sources = [i for i in selection if not is_lines(shapes[i])]
    if not sources:
        raise ValueError("Select a shape or text to emboss.")
    if any(shapes[i].sticker for i in sources):
        raise ValueError("Trace the placed image, then select the traced shape.")
    is_closed = {i: all(path.closed for path in shapes[i].paths()) for i in sources}
    if settings.score or settings.pattern != "outline":
        sources = [i for i in sources if is_closed[i]]
        if not sources:
            raise ValueError("Scoring and fills need a closed shape. Choose None to emboss an open line.")
    out, added = list(shapes), []
    group = model._next_group(shapes)
    for i in sources:
        shape = shapes[i]
        if is_closed[i]:
            lines = _lines(tuple(path.points for path in shape.paths()), shape, settings)
        else:
            lines = [_made(shape, settings.holder, dataclasses.replace(
                shape, line_style="solid", gradient=(), pattern=(), shadow=(), sketch=(), edge=(), extra="",
                group=None))]
        changes = dict(action="None")
        if settings.score:
            changes = dict(action="Score", holder=1, stroke=SCORE_COLOR, sketch=(), edge=())
        if settings.score or len(lines) > 1:
            if shape.group is None:
                changes["group"] = group
                group += 1
            lines = [dataclasses.replace(line, group=changes.get("group", shape.group)) for line in lines]
        out[i] = dataclasses.replace(shape, **changes)
        added.extend(lines)
    result = (*out, *added), tuple(range(len(out), len(out) + len(added)))
    _last = (shapes, selection, settings, result)
    return result


def summary(shapes, selection, settings):
    """What the Emboss panel says under its settings: the tool each holder needs, or why no
    line can be added."""
    if not selection:
        return "Select a shape or text to emboss."
    if all(is_lines(shapes[i]) for i in selection):
        return "The selection is emboss lines. Select another shape to emboss it."
    try:
        add_lines(shapes, selection, settings)
    except ValueError as error:
        return str(error)
    if settings.score:
        return "Put the blade in Tool Holder 1 and the embossing tool in Tool Holder 2."
    return f"Put the embossing tool in Tool Holder {settings.holder}."


def registration_errors(imported):
    """Why a job that scans marks cannot be cut from a design mirrored for embossing."""
    return [MIRROR_WITH_MARKS] if imported.mirrored else []


def mirrored(drawing):
    """A design's cut paths as they are sent for embossing from the back: the page flipped left
    to right, so the design reads the right way once the sheet is turned over."""
    width = drawing.width_mm
    paths = tuple(dataclasses.replace(path, points=tuple((width - x, y) for x, y in path.points))
                  for path in drawing.paths)
    return dataclasses.replace(drawing, paths=paths, mirrored=True, warnings=[*drawing.warnings, MIRROR_NOTE])
