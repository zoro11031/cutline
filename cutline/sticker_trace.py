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
    lib = _native.require()
    lib_id = id(lib)
    if lib_id not in _configured_libs:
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
    mode = _SOURCE_MODES[source]
    lib = _native_trace_lib()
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
        raise ValueError("The trace threshold must be a whole number.")
    lib = _native_trace_lib()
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
    if source not in _SOURCE_MODES or not isinstance(threshold, int):
        raise ValueError("Invalid sticker settings.")
    rings = _native_trace_rgba(shape.sticker.working_image(), source, threshold, keep_holes)
    if not rings:
        raise ValueError("No artwork matches this threshold. Adjust it or choose a different background.")
    settings = replace(shape.sticker, trace_source=source, threshold=threshold,
                       keep_holes=keep_holes, bleed_mm=bleed_mm)
    settings.validate()
    return replace(shape, contours=rings, sticker=settings)


def _outline(mask, keep_holes):
    return _native_outline_mask(mask, keep_holes)


# ---- Studio's Trace panel (user manual chapter 06) ----------------------------

def _mask_box(image, area):
    if area is None:
        return None
    left, top, right, bottom = area
    box = (
        round(left * image.width),
        round(top * image.height),
        round(right * image.width),
        round(bottom * image.height),
    )
    if box[2] - box[0] < 2 or box[3] - box[1] < 2:
        raise ValueError("Drag a larger trace area over the image.")
    return box


def _grid_to_mask_image(grid: list[list[bool]], width: int, height: int):
    Image = sticker_assets.pillow()
    raw = bytes(255 if cell else 0 for row in grid for cell in row)
    return Image.frombytes("L", (width, height), raw)


def _image_to_rgba_grid(image) -> list[list[tuple[int, int, int, int]]]:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    width, height = image.size
    raw = image.tobytes()
    return [
        [
            (
                raw[(y * width + x) * 4],
                raw[(y * width + x) * 4 + 1],
                raw[(y * width + x) * 4 + 2],
                raw[(y * width + x) * 4 + 3],
            )
            for x in range(width)
        ]
        for y in range(height)
    ]


def trace_mask(
    shape,
    *,
    area=None,
    threshold=128,
    high_pass=False,
    smoothing=0.0,
    despeckle_min_area: int = 0,
    low_pass_radius: int = 0,
):
    """The part of a placed image that tracing would outline, as a 0/255 mask
    at the working resolution. `area` is (left, top, right, bottom) in 0..1 of
    the image, as Studio's Select Trace Area drag; None traces all of it."""
    despeckle_min_area = _validate_int(despeckle_min_area, "despeckle_min_area", minimum=0)
    low_pass_radius = _validate_int(low_pass_radius, "low_pass_radius", minimum=0)
    image = shape.sticker.working_image()
    box = _mask_box(image, area)
    mask = _native_trace_panel_mask(image, threshold, high_pass, smoothing, box)
    if despeckle_min_area == 0 and low_pass_radius == 0:
        return mask

    width, height = mask.size
    raw = mask.tobytes()
    if low_pass_radius > 0:
        values = [[float(raw[y * width + x]) for x in range(width)] for y in range(height)]
        grid = low_pass_mask(values, threshold=128.0, radius=low_pass_radius)
    else:
        grid = [[raw[y * width + x] != 0 for x in range(width)] for y in range(height)]
    if despeckle_min_area > 0:
        grid = despeckle_mask(grid, min_area=despeckle_min_area)
    return _grid_to_mask_image(grid, width, height)


def trace_shapes(
    shape,
    *,
    area=None,
    threshold=128,
    high_pass=False,
    smoothing=0.0,
    style="Trace",
    despeckle_min_area: int = 0,
    low_pass_radius: int = 0,
):
    """Cut lines traced from a placed image, on the page: Studio's Trace (every
    outline), Trace Outer Edge (outer outlines only) and Trace and Detach
    (Trace, plus the image cut away from its background)."""
    if style not in ("Trace", "Trace Outer Edge", "Trace and Detach"):
        raise ValueError(f"Unknown trace style {style!r}.")
    mask = trace_mask(
        shape,
        area=area,
        threshold=threshold,
        high_pass=high_pass,
        smoothing=smoothing,
        despeckle_min_area=despeckle_min_area,
        low_pass_radius=low_pass_radius,
    )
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
                despeckle_min_area: int = 0, low_pass_radius: int = 0, styled=lambda shape: shape):
    """Studio's Trace panel on one placed image, as both frontends commit
    it: the image (detached when asked) stays at `index`, and the cut lines
    follow it, grouped when there are several. Returns (shapes, new indices)."""
    shape = shapes[index]
    if not shape.sticker:
        raise ValueError("Select one placed image to trace.")
    image, traced = trace_shapes(
        shape,
        area=area,
        threshold=threshold,
        high_pass=high_pass,
        smoothing=smoothing,
        style=style,
        despeckle_min_area=despeckle_min_area,
        low_pass_radius=low_pass_radius,
    )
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


def preview_png(
    sticker,
    area=None,
    threshold=128,
    high_pass=False,
    smoothing=0.0,
    despeckle_min_area: int = 0,
    low_pass_radius: int = 0,
):
    """Studio paints what Trace will outline in yellow: that overlay, as PNG."""
    from io import BytesIO
    mask = trace_mask(
        model.Shape("Sticker", sticker=sticker),
        area=area,
        threshold=threshold,
        high_pass=high_pass,
        smoothing=smoothing,
        despeckle_min_area=despeckle_min_area,
        low_pass_radius=low_pass_radius,
    )
    Image = sticker_assets.pillow()
    overlay = Image.new("RGBA", mask.size, (250, 214, 0, 150))
    overlay.putalpha(mask.point(lambda value: 150 if value else 0))
    data = BytesIO()
    overlay.save(data, "PNG")
    return data.getvalue()


# ---- Raster mask & palette helpers -----------------------------------------

_MAX_PALETTE_COLORS = 16
_MAX_PALETTE_SAMPLES = 250_000
_OPAQUE_ALPHA = 128
_MIN_COLOR_SEPARATION_SQ = 48 * 48 * 3
_MIN_COLOR_SHARE_PCT = 1
_PALETTE_REFINE_PASSES = 4


def _validate_grid_dimensions(grid, name: str) -> tuple[int, int]:
    """Validate that a 2D grid has uniform row lengths and return (height, width)."""
    height = len(grid)
    if height == 0:
        return 0, 0
    width = len(grid[0])
    for row in grid:
        if len(row) != width:
            raise ValueError(f"{name} rows must have equal length.")
    return height, width


def _validate_int(value, name: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    """Validate an integer parameter (rejecting bool) within optional bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}.")
    return value


def _validate_number(value, name: str, *, minimum: float | None = None) -> float:
    """Validate a finite numeric parameter (rejecting bool)."""
    import math

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite.")
    if minimum is not None and result < minimum:
        raise ValueError(f"{name} must be at least {minimum}.")
    return result


def despeckle_mask(mask: list[list[bool]] | tuple[tuple[bool, ...], ...], *, min_area: int = 4) -> list[list[bool]]:
    """Remove 4-connected foreground components smaller than `min_area` pixels."""
    min_area = _validate_int(min_area, "min_area", minimum=1)
    height, width = _validate_grid_dimensions(mask, "mask")
    out = [[bool(cell) for cell in row] for row in mask]
    if height == 0 or width == 0:
        return out

    seen = [[False] * width for _ in range(height)]
    for sy in range(height):
        for sx in range(width):
            if seen[sy][sx] or not out[sy][sx]:
                continue
            component: list[tuple[int, int]] = []
            stack = [(sx, sy)]
            seen[sy][sx] = True
            while stack:
                x, y = stack.pop()
                component.append((x, y))
                if x > 0 and not seen[y][x - 1] and out[y][x - 1]:
                    seen[y][x - 1] = True
                    stack.append((x - 1, y))
                if x + 1 < width and not seen[y][x + 1] and out[y][x + 1]:
                    seen[y][x + 1] = True
                    stack.append((x + 1, y))
                if y > 0 and not seen[y - 1][x] and out[y - 1][x]:
                    seen[y - 1][x] = True
                    stack.append((x, y - 1))
                if y + 1 < height and not seen[y + 1][x] and out[y + 1][x]:
                    seen[y + 1][x] = True
                    stack.append((x, y + 1))
            if len(component) < min_area:
                for cx, cy in component:
                    out[cy][cx] = False
    return out


def _box_blur_pass_horizontal(grid: list[list[float]], width: int, height: int, radius: int) -> list[list[float]]:
    """Apply a 1D clamped-edge box filter along each row."""
    span = 2 * radius + 1
    out: list[list[float]] = []
    for y in range(height):
        row = grid[y]
        acc = sum(row[max(0, min(width - 1, i))] for i in range(-radius, radius + 1))
        blurred_row = [0.0] * width
        for x in range(width):
            blurred_row[x] = acc / span
            add_idx = min(width - 1, x + radius + 1)
            sub_idx = max(0, x - radius)
            acc += row[add_idx] - row[sub_idx]
        out.append(blurred_row)
    return out


def _box_blur_pass_vertical(grid: list[list[float]], width: int, height: int, radius: int) -> list[list[float]]:
    """Apply a 1D clamped-edge box filter along each column."""
    span = 2 * radius + 1
    out = [[0.0] * width for _ in range(height)]
    for x in range(width):
        acc = sum(grid[max(0, min(height - 1, j))][x] for j in range(-radius, radius + 1))
        for y in range(height):
            out[y][x] = acc / span
            add_idx = min(height - 1, y + radius + 1)
            sub_idx = max(0, y - radius)
            acc += grid[add_idx][x] - grid[sub_idx][x]
    return out


def low_pass_mask(
    values: list[list[float]] | tuple[tuple[float, ...], ...],
    *,
    threshold: float,
    radius: int = 1,
) -> list[list[bool]]:
    """Smooth `values` with a separable box blur of `radius` pixels and threshold at `>= threshold`."""
    threshold_val = _validate_number(threshold, "threshold")
    radius = _validate_int(radius, "radius", minimum=0)
    height, width = _validate_grid_dimensions(values, "values")
    if height == 0 or width == 0:
        return [[] for _ in range(height)]

    grid = [[float(cell) for cell in row] for row in values]
    if radius > 0:
        for _ in range(2):
            grid = _box_blur_pass_horizontal(grid, width, height, radius)
            grid = _box_blur_pass_vertical(grid, width, height, radius)
    return [[cell >= threshold_val for cell in row] for row in grid]


def _flatten_rgb_samples(rgb_pixels) -> list[tuple[int, int, int]]:
    """Extract opaque (r, g, b) tuples from a 1D or 2D pixel sequence."""
    if len(rgb_pixels) == 0:
        return []
    first = rgb_pixels[0]
    if isinstance(first, (list, tuple)) and (len(first) == 0 or isinstance(first[0], (tuple, list))):
        height, width = _validate_grid_dimensions(rgb_pixels, "rgb_pixels")
        if height == 0 or width == 0:
            return []
        raw_pixels = (px for row in rgb_pixels for px in row)
    else:
        raw_pixels = iter(rgb_pixels)

    samples: list[tuple[int, int, int]] = []
    for px in raw_pixels:
        if len(px) not in (3, 4):
            raise ValueError("Each pixel must have 3 (RGB) or 4 (RGBA) channels.")
        if len(px) == 4 and px[3] < _OPAQUE_ALPHA:
            continue
        samples.append((int(px[0]), int(px[1]), int(px[2])))
    return samples


def _rgb_distance_sq(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    """Return squared Euclidean distance between two RGB tuples."""
    dr = a[0] - b[0]
    dg = a[1] - b[1]
    db = a[2] - b[2]
    return dr * dr + dg * dg + db * db


def extract_palette(rgb_pixels, *, max_colors: int = 8) -> list[tuple[int, int, int]]:
    """Extract up to `max_colors` (1..16) dominant RGB tuples from opaque pixels, darkest first."""
    max_colors = _validate_int(max_colors, "max_colors", minimum=1, maximum=_MAX_PALETTE_COLORS)
    samples = _flatten_rgb_samples(rgb_pixels)
    if not samples:
        return []
    if len(samples) > _MAX_PALETTE_SAMPLES:
        stride = (len(samples) + _MAX_PALETTE_SAMPLES - 1) // _MAX_PALETTE_SAMPLES
        samples = samples[::stride]

    # 4-bit-per-channel histogram (4096 buckets): [count, sum_r, sum_g, sum_b].
    buckets: dict[int, list[int]] = {}
    for r, g, b in samples:
        idx = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)
        entry = buckets.get(idx)
        if entry is None:
            buckets[idx] = [1, r, g, b]
        else:
            entry[0] += 1
            entry[1] += r
            entry[2] += g
            entry[3] += b

    ranked = [
        (n, (sr // n, sg // n, sb // n))
        for n, sr, sg, sb in buckets.values()
        if n > 0
    ]
    ranked.sort(key=lambda item: (-item[0], item[1]))

    total_sampled = len(samples)
    colors: list[tuple[int, int, int]] = []
    for n, color in ranked:
        if len(colors) == max_colors:
            break
        if colors and n * 100 < total_sampled * _MIN_COLOR_SHARE_PCT:
            break
        if all(_rgb_distance_sq(c, color) >= _MIN_COLOR_SEPARATION_SQ for c in colors):
            colors.append(color)

    # Refine centroids with k-means passes.
    for _ in range(_PALETTE_REFINE_PASSES):
        sums = [[0, 0, 0, 0] for _ in colors]
        for px in samples:
            best_idx = min(range(len(colors)), key=lambda i: _rgb_distance_sq(px, colors[i]))
            slot = sums[best_idx]
            slot[0] += 1
            slot[1] += px[0]
            slot[2] += px[1]
            slot[3] += px[2]
        for i, (n, sr, sg, sb) in enumerate(sums):
            if n > 0:
                colors[i] = (sr // n, sg // n, sb // n)

    colors.sort(key=lambda c: c[0] + c[1] + c[2])
    deduped: list[tuple[int, int, int]] = []
    for c in colors:
        if not deduped or deduped[-1] != c:
            deduped.append(c)
    return deduped


def color_mask(
    rgb_pixels: list[list[tuple[int, ...]]] | tuple[tuple[tuple[int, ...], ...], ...],
    target_rgb: tuple[int, int, int],
    *,
    tolerance: float = 24,
) -> list[list[bool]]:
    """Return a boolean mask of opaque pixels within Euclidean RGB `tolerance` of `target_rgb`."""
    if len(target_rgb) != 3:
        raise ValueError("target_rgb must be a 3-element (R, G, B) tuple.")
    target = (
        _validate_int(target_rgb[0], "target_rgb[0]", minimum=0, maximum=255),
        _validate_int(target_rgb[1], "target_rgb[1]", minimum=0, maximum=255),
        _validate_int(target_rgb[2], "target_rgb[2]", minimum=0, maximum=255),
    )
    tol = _validate_number(tolerance, "tolerance", minimum=0.0)
    tol_sq = tol * tol
    height, width = _validate_grid_dimensions(rgb_pixels, "rgb_pixels")
    if height == 0 or width == 0:
        return [[] for _ in range(height)]

    mask: list[list[bool]] = []
    for row in rgb_pixels:
        mask_row: list[bool] = []
        for px in row:
            if len(px) not in (3, 4):
                raise ValueError("Each pixel must have 3 (RGB) or 4 (RGBA) channels.")
            if len(px) == 4 and px[3] < _OPAQUE_ALPHA:
                mask_row.append(False)
                continue
            dist_sq = _rgb_distance_sq((int(px[0]), int(px[1]), int(px[2])), target)
            mask_row.append(dist_sq <= tol_sq)
        mask.append(mask_row)
    return mask


def trace_color_mask(
    shape,
    target_rgb: tuple[int, int, int],
    *,
    tolerance: float = 24,
    despeckle_min_area: int = 0,
    area=None,
):
    """Return a 0/255 mask of opaque pixels matching `target_rgb` within `tolerance`."""
    despeckle_min_area = _validate_int(despeckle_min_area, "despeckle_min_area", minimum=0)
    image = shape.sticker.working_image()
    box = _mask_box(image, area)
    rgba_grid = _image_to_rgba_grid(image)
    grid = color_mask(rgba_grid, target_rgb, tolerance=tolerance)
    if box is not None:
        left, top, right, bottom = box
        for y in range(image.height):
            if y < top or y >= bottom:
                grid[y] = [False] * image.width
            else:
                for x in range(left):
                    grid[y][x] = False
                for x in range(right, image.width):
                    grid[y][x] = False
    if despeckle_min_area > 0:
        grid = despeckle_mask(grid, min_area=despeckle_min_area)
    return _grid_to_mask_image(grid, image.width, image.height)


def palette_masks(
    shape,
    *,
    max_colors: int = 8,
    tolerance: float = 24,
    despeckle_min_area: int = 0,
):
    """Extract dominant colors from `shape` and return `(rgb, 0/255 mask)` pairs."""
    despeckle_min_area = _validate_int(despeckle_min_area, "despeckle_min_area", minimum=0)
    image = shape.sticker.working_image()
    rgba_grid = _image_to_rgba_grid(image)
    colors = extract_palette(rgba_grid, max_colors=max_colors)
    results = []
    for color in colors:
        grid = color_mask(rgba_grid, color, tolerance=tolerance)
        if despeckle_min_area > 0:
            grid = despeckle_mask(grid, min_area=despeckle_min_area)
        results.append((color, _grid_to_mask_image(grid, image.width, image.height)))
    return results
