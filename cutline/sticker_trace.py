"""Trace sticker contours in the image's local coordinates."""

import ctypes
from dataclasses import replace
import struct

from . import _native, editor_model as model, sticker_assets

_SOURCE_MODES = {
    "Automatic": 0,
    "Transparency": 1,
    "Dark artwork": 2,
    "Light artwork": 3,
}
_configured_libs: set[int] = set()


def _native_trace_lib():
    lib = _native.load()
    if lib is None:
        return None
    lib_id = id(lib)
    if lib_id not in _configured_libs:
        try:
            outline_fn = lib.cutline_trace_outline_mask
            outline_fn.argtypes = [
                ctypes.c_char_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint8,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_size_t),
            ]
            outline_fn.restype = ctypes.c_int32

            rgba_fn = lib.cutline_trace_rgba
            rgba_fn.argtypes = [
                ctypes.c_char_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint8,
                ctypes.c_int32,
                ctypes.c_uint8,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_size_t),
            ]
            rgba_fn.restype = ctypes.c_int32

            panel_fn = lib.cutline_trace_panel_mask
            panel_fn.argtypes = [
                ctypes.c_char_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_int32,
                ctypes.c_uint8,
                ctypes.c_double,
                ctypes.c_uint8,
                ctypes.c_int32,
                ctypes.c_int32,
                ctypes.c_int32,
                ctypes.c_int32,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_size_t),
            ]
            panel_fn.restype = ctypes.c_int32
        except AttributeError:
            return None
        _configured_libs.add(lib_id)
    return lib


def _unpack_contours(raw: bytes):
    mv = memoryview(raw)
    ring_count = struct.unpack_from("=Q", mv, 0)[0]
    if ring_count == 0:
        return ()
    offsets_end = 8 + (ring_count + 1) * 8
    offsets = mv[8:offsets_end].cast("Q")
    coords = mv[offsets_end:].cast("d")
    rings = []
    for i in range(ring_count):
        start = offsets[i] * 2
        end = offsets[i + 1] * 2
        pts = coords[start:end]
        rings.append(tuple((pts[j], pts[j + 1]) for j in range(0, len(pts), 2)))
    return tuple(rings)


def _native_outline_mask(mask, keep_holes):
    lib = _native_trace_lib()
    if lib is None:
        return None
    if mask.mode != "L":
        mask = mask.convert("L")
    width, height = mask.size
    buf = mask.tobytes()
    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    rc = lib.cutline_trace_outline_mask(
        buf, width, height, 1 if keep_holes else 0, ctypes.byref(out_ptr), ctypes.byref(out_len)
    )
    if rc != 0:
        _native.raise_status("Tracing the mask", rc, _native.NEGATIVE_STATUS_MESSAGES)
    try:
        raw = ctypes.string_at(out_ptr.value, out_len.value) if out_ptr.value else b""
    finally:
        if out_ptr.value:
            lib.cutline_core_free_buffer(out_ptr, out_len.value)
    return _unpack_contours(raw)


def _native_trace_rgba(image, source, threshold, keep_holes):
    mode = _SOURCE_MODES.get(source)
    if mode is None or not isinstance(threshold, int):
        return None
    lib = _native_trace_lib()
    if lib is None:
        return None
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    width, height = image.size
    buf = image.tobytes()
    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    rc = lib.cutline_trace_rgba(
        buf,
        width,
        height,
        mode,
        threshold,
        1 if keep_holes else 0,
        ctypes.byref(out_ptr),
        ctypes.byref(out_len),
    )
    if rc != 0:
        _native.raise_status("Tracing the image", rc, _native.NEGATIVE_STATUS_MESSAGES)
    try:
        raw = ctypes.string_at(out_ptr.value, out_len.value) if out_ptr.value else b""
    finally:
        if out_ptr.value:
            lib.cutline_core_free_buffer(out_ptr, out_len.value)
    return _unpack_contours(raw)


def _native_trace_panel_mask(image, threshold, high_pass, smoothing, box):
    if not isinstance(threshold, int):
        return None
    lib = _native_trace_lib()
    if lib is None:
        return None
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    width, height = image.size
    buf = image.tobytes()
    has_area = 1 if box is not None else 0
    box_left, box_top, box_right, box_bottom = box if box is not None else (0, 0, 0, 0)
    out_ptr = ctypes.c_void_p()
    out_len = ctypes.c_size_t()
    rc = lib.cutline_trace_panel_mask(
        buf,
        width,
        height,
        threshold,
        1 if high_pass else 0,
        float(smoothing),
        has_area,
        box_left,
        box_top,
        box_right,
        box_bottom,
        ctypes.byref(out_ptr),
        ctypes.byref(out_len),
    )
    if rc != 0:
        _native.raise_status("Building the trace mask", rc, _native.NEGATIVE_STATUS_MESSAGES)
    try:
        raw = ctypes.string_at(out_ptr.value, out_len.value) if out_ptr.value else b""
    finally:
        if out_ptr.value:
            lib.cutline_core_free_buffer(out_ptr, out_len.value)
    Image = sticker_assets.pillow()
    return Image.frombytes("L", (width, height), raw)


def place(path, page_width, page_height):
    sticker, (width, height) = sticker_assets.load(path)
    scale = min(1, page_width * 0.65 / width, page_height * 0.65 / height)
    width, height = max(0.1, width * scale), max(0.1, height * scale)
    return model.Shape("Sticker", (page_width - width) / 2, (page_height - height) / 2,
                       width, height, sticker=sticker)


def trace(shape, *, source, threshold, keep_holes, bleed_mm):
    from PIL import ImageOps

    Image = sticker_assets.pillow()
    original = shape.sticker.image()
    image = original.copy()
    image.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
    rings = _native_trace_rgba(image, source, threshold, keep_holes)
    if rings is None:
        alpha = image.getchannel("A")
        if source == "Transparency" or (source == "Automatic" and alpha.getextrema()[0] < 255):
            coverage = alpha
        else:
            background = 0 if source == "Light artwork" else 255
            gray = Image.composite(ImageOps.grayscale(image), Image.new("L", image.size, background), alpha)
            coverage = gray if source == "Light artwork" else ImageOps.invert(gray)
        mask = coverage.point([0 if value < threshold else 255 for value in range(256)])
        rings = _outline(mask, keep_holes)
    if not rings:
        raise ValueError("No artwork matches this threshold. Adjust it or choose a different background.")
    settings = replace(shape.sticker, trace_source=source, threshold=threshold,
                       keep_holes=keep_holes, bleed_mm=bleed_mm)
    settings.validate()
    return replace(shape, contours=rings, sticker=settings)


# Marching squares, clockwise around foreground in image coordinates. At a
# diagonal contact, each foreground pixel keeps its own boundary.
_SEGMENTS = (
    (), ((3, 2),), ((2, 1),), ((3, 1),), ((1, 0),), ((1, 0), (3, 2)), ((2, 0),), ((3, 0),),
    ((0, 3),), ((0, 2),), ((0, 3), (2, 1)), ((0, 1),), ((1, 3),), ((1, 2),), ((2, 3),), (),
)


def _outline(mask, keep_holes):
    native = _native_outline_mask(mask, keep_holes)
    if native is not None:
        return native
    Image = sticker_assets.pillow()
    width, height = mask.size
    crop = mask.getbbox()
    if crop is None:
        return ()
    left, top, right, bottom = crop
    stride = right - left + 2
    padded = Image.new("L", (stride, bottom - top + 2))
    padded.paste(mask.crop(crop), (1, 1))
    pixels = padded.tobytes()
    links = {}
    for y in range(padded.height - 1):
        row = y * stride
        for x in range(stride - 1):
            here = row + x
            case = (8 * bool(pixels[here]) + 4 * bool(pixels[here + 1])
                    + 2 * bool(pixels[here + stride + 1]) + bool(pixels[here + stride]))
            if not _SEGMENTS[case]:
                continue
            u, v = (x + left) * 2, (y + top) * 2
            edges = ((u, v - 1), (u + 1, v), (u, v + 1), (u - 1, v))
            for a, b in _SEGMENTS[case]:
                links[edges[a]] = edges[b]
    rings = []
    while links:
        first = next(iter(links))
        points = [first]
        current = links.pop(first)
        while current != first:
            points.append(current)
            current = links.pop(current)
        area = sum(x * b - y * a for (x, y), (a, b) in zip(points, points[1:] + points[:1]))
        if keep_holes or area > 0:
            corners = [point for index, point in enumerate(points)
                       if _corner(points[index - 1], point, points[(index + 1) % len(points)])]
            rings.append(tuple((x / (2 * width), y / (2 * height)) for x, y in corners))
    return tuple(rings)


def _corner(a, b, c):
    return (b[0] - a[0]) * (c[1] - b[1]) != (b[1] - a[1]) * (c[0] - b[0])


# ---- Studio's Trace panel (user manual chapter 06) ----------------------------

def trace_mask(shape, *, area=None, threshold=128, high_pass=False, smoothing=0.0):
    """The part of a placed image that tracing would outline, as a 0/255 mask
    at the working resolution. `area` is (left, top, right, bottom) in 0..1 of
    the image, as Studio's Select Trace Area drag; None traces all of it."""
    from PIL import ImageChops, ImageFilter, ImageOps

    Image = sticker_assets.pillow()
    image = shape.sticker.image().copy()
    image.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
    box = None
    if area is not None:
        left, top, right, bottom = area
        box = (round(left * image.width), round(top * image.height), round(right * image.width),
               round(bottom * image.height))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            raise ValueError("Drag a larger trace area over the image.")
    native = _native_trace_panel_mask(image, threshold, high_pass, smoothing, box)
    if native is not None:
        return native
    alpha = image.getchannel("A")
    gray = Image.composite(ImageOps.grayscale(image), Image.new("L", image.size, 255), alpha)
    if smoothing > 0:
        gray = gray.filter(ImageFilter.GaussianBlur(smoothing))
    if high_pass:
        # Edges: how far each pixel differs from its neighborhood.
        coverage = ImageOps.autocontrast(ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(4))))
    else:
        coverage = ImageOps.invert(gray)
    mask = coverage.point([0 if value < 256 - threshold else 255 for value in range(256)])
    if box is not None:
        keep = Image.new("L", mask.size, 0)
        keep.paste(mask.crop(box), box[:2])
        mask = keep
    return mask


def trace_shapes(shape, *, area=None, threshold=128, high_pass=False, smoothing=0.0, style="Trace"):
    """Cut lines traced from a placed image, on the page: Studio's Trace (every
    outline), Trace Outer Edge (outer outlines only) and Trace and Detach
    (Trace, plus the image cut away from its background)."""
    if style not in ("Trace", "Trace Outer Edge", "Trace and Detach"):
        raise ValueError(f"Unknown trace style {style!r}.")
    mask = trace_mask(shape, area=area, threshold=threshold, high_pass=high_pass, smoothing=smoothing)
    rings = _outline(mask, style != "Trace Outer Edge")
    if not rings:
        raise ValueError("Nothing in the trace area passes the threshold. Adjust the threshold or the area.")
    frame = shape.frame().points
    (x0, y0), (x1, y1), _, (x3, y3) = frame
    place = lambda u, v: (x0 + (x1 - x0) * u + (x3 - x0) * v, y0 + (y1 - y0) * u + (y3 - y0) * v)  # noqa: E731
    page_rings = tuple(tuple(place(u, v) for u, v in ring) for ring in rings)
    if style == "Trace Outer Edge":
        traced = [model.shape_from_path(model.template.CutPath(ring, True)) for ring in page_rings]
    else:
        traced = [model.compound_shape(page_rings) if len(page_rings) > 1
                  else model.shape_from_path(model.template.CutPath(page_rings[0], True))]
    image = shape
    if style == "Trace and Detach":
        Image = sticker_assets.pillow()
        original = shape.sticker.image()
        cut_out = original.copy()
        alpha = Image.composite(original.getchannel("A"), Image.new("L", original.size, 0),
                                mask.resize(original.size, Image.Resampling.NEAREST))
        cut_out.putalpha(alpha)
        data = __import__("io").BytesIO()
        cut_out.save(data, "PNG")
        sticker = replace(shape.sticker, png=__import__("base64").b64encode(data.getvalue()).decode("ascii"))
        sticker.validate()
        image = replace(shape, sticker=sticker)
    return image, tuple(traced)


TRACE_STYLES = ("Trace", "Trace Outer Edge", "Trace and Detach")


def apply_trace(shapes, index, *, style="Trace", area=None, threshold=128, high_pass=False, smoothing=0.0,
                styled=lambda shape: shape):
    """Studio's Trace panel on one placed image, as both frontends commit
    it: the image (detached when asked) stays at `index`, and the cut lines
    follow it, grouped when there are several. Returns (shapes, new indices)."""
    shape = shapes[index]
    if not shape.sticker:
        raise ValueError("Select one placed image to trace.")
    image, traced = trace_shapes(shape, area=area, threshold=threshold, high_pass=high_pass,
                                 smoothing=smoothing, style=style)
    shapes = list(shapes)
    shapes[index] = image
    group = model._next_group(shapes) if len(traced) > 1 else None
    traced = tuple(replace(styled(line), group=group) for line in traced)
    start = len(shapes)
    return (*shapes, *traced), range(start, start + len(traced))


def area_from_box(shape, box):
    """A dragged page box as Studio's trace area: (left, top, right, bottom)
    in 0..1 of the image, in the image's own frame, clamped to it."""
    left, top, right, bottom = box
    corners = [shape.local_point((left, top)), shape.local_point((right, bottom))]
    u = sorted(max(0.0, min(1.0, (x - shape.x) / shape.width)) for x, _ in corners)
    v = sorted(max(0.0, min(1.0, (y - shape.y) / shape.height)) for _, y in corners)
    return u[0], v[0], u[1], v[1]


def preview_png(sticker, area=None, threshold=128, high_pass=False, smoothing=0.0):
    """Studio paints what Trace will outline in yellow: that overlay, as PNG."""
    from io import BytesIO
    mask = trace_mask(model.Shape("Sticker", sticker=sticker), area=area, threshold=threshold,
                      high_pass=high_pass, smoothing=smoothing)
    Image = sticker_assets.pillow()
    overlay = Image.new("RGBA", mask.size, (250, 214, 0, 150))
    overlay.putalpha(mask.point(lambda value: 150 if value else 0))
    data = BytesIO()
    overlay.save(data, "PNG")
    return data.getvalue()
