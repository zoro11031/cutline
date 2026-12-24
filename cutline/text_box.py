"""The text box of a selected text: its right edge, dragged, sets where the lines wrap."""

from dataclasses import dataclass, replace
from functools import lru_cache

from . import design_text, editor_model

COLOR = "#2e9b4f"
GAP = 16  # pixels from the box to its handle, clear of the side handle that stretches the text


@dataclass(frozen=True)
class WrapHandle:
    point: tuple    # where the handle is on the page
    frame: tuple    # the text box's corners on the page, or () when the lines do not wrap


@lru_cache(maxsize=16)
def _outline(spec):
    """The outline of `spec` placed from its text box's top-left corner, or None when it cannot be drawn,
    as when its font is missing."""
    try:
        return design_text.outline(spec)
    except ValueError:
        return None


def _box(shape):
    """(left, top, width, scale x, scale y) of a text's box in its own unturned frame."""
    made = _outline(shape.text)
    if made is None or min(made.width, made.height, shape.width, shape.height) <= 0:
        return None
    across, down = shape.width / made.width, shape.height / made.height
    width = shape.text.wrap_mm or made.x + made.width
    return shape.x - made.x * across, shape.y - made.y * down, width, across, down


def wrap_handle(shapes, selection, scale):
    """The handle on one selected text, or None. Text on a path has no box."""
    if len(selection) != 1:
        return None
    shape = shapes[selection[0]]
    if not shape.text or shape.text.path or not shape.visible:
        return None
    box = _box(shape)
    if box is None:
        return None
    left, _, width, across, _ = box
    right, top, bottom = left + width * across, shape.y, shape.y + shape.height
    turned = shape.orienter()
    edge = max(right, shape.x + shape.width)
    return WrapHandle(turned(edge + GAP / scale, (top + bottom) / 2),
                      tuple(turned(x, y) for x, y in ((left, top), (right, top), (right, bottom), (left, bottom)))
                      if shape.text.wrap_mm else ())


def dragged(shape, start, point):
    """The text with its handle moved from `start` to `point`: wrapped at the new width, with the box's
    top-left corner, the turn and any stretch kept."""
    box = _box(shape)
    if box is None:
        raise ValueError(f"Install {shape.text.family} or select another font to edit this text.")
    left, top, width, across, down = box
    moved = (shape.local_point(point)[0] - shape.local_point(start)[0]) / across
    # Whole tenths, as Box width shows them. 0 would stop the wrapping.
    wrap = min(max(round(width + moved, 1), 1.0), float(editor_model.SHAPE_LIMIT))
    spec = replace(shape.text, wrap_mm=wrap)
    made = _outline(spec)
    if made is None:
        raise ValueError("The text could not be wrapped.")
    new = replace(shape, x=left + made.x * across, y=top + made.y * down, width=made.width * across,
                  height=made.height * down, contours=made.contours, text=spec)
    # A shape turns about its center, which the new size has moved.
    was, now = shape.orienter()(left, top), new.orienter()(left, top)
    return replace(new, x=new.x + was[0] - now[0], y=new.y + was[1] - now[1])
