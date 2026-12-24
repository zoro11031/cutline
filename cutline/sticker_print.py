"""Export matched sticker artwork and checked cut geometry."""

from collections import deque
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import zipfile

from . import bundle, editor_model, geometry, job, regmarks, sticker_assets, sticker_pdf, template, vector_regions

_DPI = 300
_SCALE = _DPI / geometry.MM_PER_INCH
_BLEED_SAMPLES = sorted(((x, y) for y in range(-3, 4) for x in range(-3, 4)),
                        key=lambda offset: offset[0] ** 2 + offset[1] ** 2)


def destination(path):
    if path.suffix.casefold() == ".zip":
        return path
    target = path.with_name(path.name + ".zip")
    if target.exists():
        raise ValueError(f"Choose {target.name} to confirm replacement.")
    return target


def _rings_mask(size, rings, left, top):
    from PIL import ImageChops, ImageDraw

    Image = sticker_assets.pillow()
    mask = Image.new("1", size)
    for ring in rings:
        part = Image.new("1", size)
        ImageDraw.Draw(part).polygon([(x * _SCALE - left, y * _SCALE - top) for x, y in ring], fill=1)
        mask = ImageChops.logical_xor(mask, part)
    return mask.convert("L")


def _extend_color(image, cut, outer):
    from PIL import ImageChops, ImageFilter

    # Grow the edge colors into the offset band. The vector offset defines
    # its physical width, independent of the artwork's resolution or scale.
    band = ImageChops.subtract(outer, cut)
    if not band.getbbox():
        return image
    original = image.load()
    fringe = band.load()
    boundary = ImageChops.subtract(cut, cut.filter(ImageFilter.MinFilter(3)))
    edge = boundary.load()
    bounds = boundary.getbbox()
    if bounds is None:
        return image
    x1, y1, x2, y2 = bounds
    width, height = image.size
    pending = deque()
    for y in range(y1, y2):
        for x in range(x1, x2):
            if not edge[x, y]:
                continue
            color = original[x, y]
            if color[3] < 255:
                # Prefer a nearby solid sample to repeating a faded, antialiased
                # edge across the full bleed band.
                color = max((original[x + dx, y + dy] for dx, dy in _BLEED_SAMPLES
                             if 0 <= x + dx < width and 0 <= y + dy < height), key=lambda pixel: pixel[3])
            if color[3]:
                pending.append((x, y, color))
    neighbors = ((-1, 0), (0, -1), (1, 0), (0, 1), (-1, -1), (1, -1), (1, 1), (-1, 1))
    for x, y, color in pending:
        original[x, y] = color
    while pending:
        x, y, color = pending.popleft()
        for dx, dy in neighbors:
            a, b = x + dx, y + dy
            if 0 <= a < width and 0 <= b < height and fringe[a, b]:
                original[a, b] = color
                fringe[a, b] = 0
                pending.append((a, b, color))
    return image


def _within(left, top, right, bottom, window, spare_mm=0.0):
    """Pixel bounds cut down to a page window (a geometry.Rect), or as they were without one."""
    if window is None:
        return left, top, right, bottom
    spare = math.ceil(spare_mm * _SCALE) + 2
    left, top = max(left, math.floor(window.x * _SCALE) - spare), max(top, math.floor(window.y * _SCALE) - spare)
    right = min(right, math.ceil(window.x2 * _SCALE) + spare)
    bottom = min(bottom, math.ceil(window.y2 * _SCALE) + spare)
    return left, top, max(right, left + 1), max(bottom, top + 1)


def stamp(shape, window=None):
    """Rasterize one transformed sticker in physical page space, with bleed. `window`
    limits the work to that part of the page, for a design larger than one sheet."""
    from PIL import ImageChops

    Image = sticker_assets.pillow()
    image = shape.sticker.shown_image()
    paths = tuple(path.points for path in shape.paths())
    outer = (vector_regions.modify("Offset", (paths,), distance=shape.sticker.bleed_mm)
             if paths and shape.sticker.bleed_mm else paths)
    frame = shape.frame().points
    xs, ys = zip(*(p for ring in (outer or (frame,)) for p in ring))
    left, top = math.floor(min(xs) * _SCALE) - 1, math.floor(min(ys) * _SCALE) - 1
    right, bottom = math.ceil(max(xs) * _SCALE) + 1, math.ceil(max(ys) * _SCALE) + 1
    left, top, right, bottom = _within(left, top, right, bottom, window, shape.sticker.bleed_mm)
    size = right - left, bottom - top
    if math.prod(size) > 30_000_000:
        raise ValueError(f"{shape.sticker.name} is too large to print. Resize it on the page.")

    (x, y), (rx, ry), _, (bx, by) = frame
    ax, ay = rx - x, ry - y
    cx, cy = bx - x, by - y
    det = ax * cy - ay * cx
    if abs(det) < 1e-12:
        raise ValueError(f"{shape.sticker.name} has a degenerate size. Resize it before printing.")
    u, v = left / _SCALE - x, top / _SCALE - y
    row_x = (image.width * cy / det, -image.width * cx / det)
    row_y = (-image.height * ay / det, image.height * ax / det)
    pixels = image.transform(size, Image.Transform.AFFINE,
                             (row_x[0] / _SCALE, row_x[1] / _SCALE, row_x[0] * u + row_x[1] * v,
                              row_y[0] / _SCALE, row_y[1] / _SCALE, row_y[0] * u + row_y[1] * v),
                             resample=Image.Resampling.BICUBIC)
    if paths:
        cut = _rings_mask(size, paths, left, top)
        pixels.putalpha(ImageChops.multiply(pixels.getchannel("A"), cut))
        if shape.sticker.bleed_mm:
            pixels = _extend_color(pixels, cut, _rings_mask(size, outer, left, top))
    return pixels, left / _SCALE, top / _SCALE, _SCALE


def prints(shape):
    """What the print sheet carries, as Studio prints it: placed images,
    closed shapes with a fill color, and lines set to print."""
    return prints_fill(shape) or prints_line(shape)


def prints_line(shape):
    """Whether the shape's line prints: Print line is on, and it is wider than a hairline."""
    return shape.visible and shape.print_line and shape.line_width_mm > 0 and bool(shape.paths())


def prints_fill(shape):
    """Whether the inside of the object prints: a placed image or a filled closed shape. Only these cast a shadow."""
    if not shape.visible:
        return False
    if shape.sticker:
        return True
    paths = shape.paths()
    return (bool(shape.fill) or bool(shape.pattern)) and bool(paths) and all(path.closed for path in paths)


def fill_paint(shape, size, origin, part=None):
    """The fill as an RGB image of `size` pixels whose top-left is at `origin`
    (mm): a plain color, Studio's linear gradient from the fill color to
    the end color at an angle (0° runs left to right), or a pattern tiled
    from the shape's top-left corner. `part` is the (left, top, right, bottom)
    of those pixels to paint, or None for all of them."""
    Image = sticker_assets.pillow()
    x0, y0, x1, y1 = part or (0, 0, *size)
    painted = x1 - x0, y1 - y0
    if shape.pattern:
        encoded, tile_mm = shape.pattern
        tile = editor_model.pattern_image(encoded).convert("RGBA")
        width = max(1, round(tile_mm * _SCALE))
        height = max(1, round(width * tile.height / tile.width))
        tile = tile.resize((width, height), Image.Resampling.LANCZOS)
        paint = Image.new("RGBA", painted, (255, 255, 255, 0))
        for top in range(-(y0 % height), painted[1], height):
            for left in range(-(x0 % width), painted[0], width):
                paint.paste(tile, (left, top))
        return paint
    start = tuple(int(shape.fill[i:i + 2], 16) for i in (1, 3, 5))
    if not shape.gradient:
        return Image.new("RGBA", painted, (*start, 255))
    color, angle = shape.gradient
    end = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    corners = [x * cos + y * sin for x in (0, size[0]) for y in (0, size[1])]
    low, span = min(corners), max(max(corners) - min(corners), 1e-9)
    strip = Image.linear_gradient("L").rotate(90, expand=True).resize((256, 1))
    scale = 255 / span
    begin = x0 * cos + y0 * sin - low
    mask = strip.transform(painted, Image.Transform.AFFINE, (cos * scale, sin * scale, begin * scale, 0, 0, 0),
                           resample=Image.Resampling.BILINEAR)
    paint = Image.composite(Image.new("RGB", painted, end), Image.new("RGB", painted, start), mask)
    paint.putalpha(255)
    return paint


def stamp_fill(shape, window=None):
    """Rasterize one filled shape in physical page space at the print
    resolution, holes cut by the even-odd rule. `window` as in stamp."""
    from PIL import ImageChops, ImageDraw

    Image = sticker_assets.pillow()
    rings = tuple(path.points for path in shape.paths())
    xs, ys = zip(*(point for ring in rings for point in ring))
    left, top = math.floor(min(xs) * _SCALE) - 1, math.floor(min(ys) * _SCALE) - 1
    right, bottom = math.ceil(max(xs) * _SCALE) + 1, math.ceil(max(ys) * _SCALE) + 1
    whole, corner = (right - left, bottom - top), (left, top)
    left, top, right, bottom = _within(left, top, right, bottom, window)
    size = (right - left, bottom - top)
    if math.prod(size) > 30_000_000:
        raise ValueError(f"{shape.name or shape.kind} is too large to print. Resize it on the page.")
    mask = Image.new("1", size, 0)
    for ring in rings:
        single = Image.new("1", size, 0)
        ImageDraw.Draw(single).polygon([(x * _SCALE - left, y * _SCALE - top) for x, y in ring], fill=1)
        mask = ImageChops.logical_xor(mask, single)
    pixels = fill_paint(shape, whole, (corner[0] / _SCALE, corner[1] / _SCALE),
                        (left - corner[0], top - corner[1], right - corner[0], bottom - corner[1]))
    coverage = mask.convert("L").point(lambda value: 255 if value else 0)
    pixels.putalpha(ImageChops.multiply(pixels.getchannel("A"), coverage))
    return pixels, left / _SCALE, top / _SCALE, _SCALE


def line_color(shape):
    """The color a printed line has."""
    return shape.stroke or "#000000"


def line_area(shape):
    """What a printed line covers, as polygons (outer ring, then holes): the outline or its dashes,
    and the lines of a sketch fill."""
    lines = editor_model.sketch_lines(shape)
    if editor_model.outline_cut(shape):
        lines = (*lines, *editor_model.drawn_paths(shape))
    return vector_regions.stroke([(path.points, path.closed) for path in lines], shape.line_width_mm,
                                 shape.line_corner, shape.line_cap)


def stamp_line(shape, window=None):
    """Rasterize one printed line in physical page space, or None when it has no length. `window` as in stamp."""
    from PIL import ImageDraw

    Image = sticker_assets.pillow()
    area = line_area(shape)
    if not area:
        return None
    xs, ys = zip(*(point for rings in area for point in rings[0]))
    left, top = math.floor(min(xs) * _SCALE) - 1, math.floor(min(ys) * _SCALE) - 1
    right, bottom = math.ceil(max(xs) * _SCALE) + 1, math.ceil(max(ys) * _SCALE) + 1
    left, top, right, bottom = _within(left, top, right, bottom, window)
    size = (right - left, bottom - top)
    if math.prod(size) > 30_000_000:
        raise ValueError(f"{shape.name or shape.kind} is too large to print. Resize it on the page.")
    # Drawn at twice the resolution, so thin lines keep their width.
    mask = Image.new("L", (2 * size[0], 2 * size[1]), 0)
    draw = ImageDraw.Draw(mask)
    boxed = [(max(x for x, _ in rings[0]) - min(x for x, _ in rings[0]), rings) for rings in area]
    # The polygons do not overlap, but one may lie in another's hole, so wider ones go first.
    for _, rings in sorted(boxed, key=lambda item: -item[0]):
        for hole, ring in enumerate(rings):
            draw.polygon([(2 * (x * _SCALE - left) - .5, 2 * (y * _SCALE - top) - .5) for x, y in ring],
                         fill=0 if hole else 255)
    color = line_color(shape)
    pixels = Image.new("RGBA", size, tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)) + (0,))
    pixels.putalpha(mask.reduce(2))
    return pixels, left / _SCALE, top / _SCALE, _SCALE


def stamp_shadow(placed, shadow):
    """Studio's Shadow for a printed object: its coverage in the shadow's
    color and opacity, offset under it."""
    pixels, x, y, scale = placed
    dx, dy, color, opacity = shadow
    rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    Image = sticker_assets.pillow()
    shade = Image.new("RGBA", pixels.size, (*rgb, 0))
    shade.putalpha(pixels.getchannel("A").point(lambda value: round(value * opacity / 100)))
    return shade, x + dx, y + dy, scale


def check_print_area(name, placed, marks):
    """Refuse artwork that would print off-page or across a registration mark."""
    pixels, x, y, scale = placed
    alpha = pixels.getchannel("A")
    ink = alpha.getbbox()
    if not ink:
        raise ValueError(f"{name} has no printable pixels.")
    if (x + ink[0] / scale < -1 / scale or y + ink[1] / scale < -1 / scale
            or x + ink[2] / scale > marks.sheet_w_mm + 1 / scale
            or y + ink[3] / scale > marks.sheet_h_mm + 1 / scale):
        raise ValueError(f"Move or resize {name}. Its print or bleed extends off the page.")
    for zone in (*marks.corner_zones(), *marks.bboxes()):
        left, top = math.floor((zone.x - x) * scale), math.floor((zone.y - y) * scale)
        right, bottom = math.ceil((zone.x2 - x) * scale), math.ceil((zone.y2 - y) * scale)
        overlap = max(left, ink[0]), max(top, ink[1]), min(right, ink[2]), min(bottom, ink[3])
        if overlap[0] < overlap[2] and overlap[1] < overlap[3] and alpha.crop(overlap).getbbox():
            raise ValueError(f"Move {name} away from the registration marks or reduce its bleed.")


def export_readiness(project):
    """Return what will print (placed images and filled shapes), the first
    image to trace, and any prerequisite."""
    shapes = tuple(shape for shape in project.shapes if editor_model.shown(project, shape))
    printed = tuple(shape for shape in shapes if prints(shape))
    if not printed:
        return printed, None, "Place an image, fill a shape, or turn on Print line before exporting Print & Cut."
    # A layer set not to cut still prints; the cut checks look only at what will cut.
    cutting = editor_model.live_shapes(shapes, project.layers)
    cutting_ids = {id(shape) for shape in cutting}
    for index, shape in enumerate(project.shapes):
        if id(shape) in cutting_ids and shape.visible and shape.sticker and shape.action == "Cut" and not shape.contours:
            return printed, index, f"Trace {shape.sticker.name} or set its action to None to print it without cutting."
    if not any(shape.visible and shape.action == "Cut" and shape.paths() for shape in cutting):
        return printed, None, "Set a traced image or a shape to Cut before exporting Print & Cut."
    return printed, None, ""


def export(path, project, *, cutter):
    printed, _, prerequisite = export_readiness(project)
    if prerequisite:
        raise ValueError(prerequisite)
    registration = project.registration or editor_model.Registration.from_marks(regmarks.marks(project.width, project.height))
    drawing = project.artwork()
    plan = job.build(cutter=cutter, imported=drawing, use_document_page=True, registration=True, mat=project.mat,
                     offset_mm=(0, 0), **registration.job_options())
    if plan.blocked:
        raise ValueError("Fix these cut checks before exporting.\n" + "\n".join(plan.blocked[:4]))
    marks = plan.marks
    rows = [dict(sheet=1, frontPage=1, backPage=None, cards=len(drawing.paths), svg="sheet-1.svg")]

    def print_images():
        # In stacking order, so a fill under an image prints under it.
        for shape in printed:
            name = shape.sticker.name if shape.sticker else shape.name or shape.kind
            for label, placed in placed_images(shape, name):
                check_print_area(label, placed, marks)
                yield placed

    return write_archive(Path(path), manifest(marks, registration, project.mat, rows), [(marks, print_images())],
                         {"sheet-1.svg": template.write_svg(None, plan.grid, drawing.paths)})


def placed_images(shape, name, window=None):
    """(name, pixels and place) for what one object prints: its shadow, then the object, then its line."""
    if prints_fill(shape):
        placed = stamp(shape, window) if shape.sticker else stamp_fill(shape, window)
        if shape.shadow:
            source = placed
            if window is not None:   # the part of the object whose shadow falls in the window
                behind = replace(window, x=window.x - shape.shadow[0], y=window.y - shape.shadow[1])
                source = stamp(shape, behind) if shape.sticker else stamp_fill(shape, behind)
            yield f"The shadow of {name}", stamp_shadow(source, shape.shadow)
        yield name, placed
    if prints_line(shape) and (placed := stamp_line(shape, window)):
        yield f"The line of {name}", placed


def manifest(marks, registration, mat, rows):
    """registration.json for sheets of one size that share these marks."""
    width, height = marks.sheet_w_mm, marks.sheet_h_mm
    size = dict(width=width, height=height, orientation="portrait" if width <= height else "landscape")
    # Version 2 carries separate insets, version 3 the square's size and the L placement: a
    # release that reads only `inset` must refuse them, not mis-cut.
    shaped = not registration.card_maker_shape
    return {"format": bundle.STICKER_FORMAT, "version": 3 if shaped else 2 if marks.insets_mm else 1,
            "units": "mm", "origin": "top left",
            "pdf": "print.pdf", "pdfPage": size, "mat": size, "cuttingMat": mat,
            "registration": dict(inset=marks.inset_mm, armLength=marks.length_mm,
                                 thickness=marks.thickness_mm, pattern=3 if marks.square else 4,
                                 **({"insets": dict(zip(regmarks.INSET_SIDES, marks.insets_mm))}
                                    if marks.insets_mm else {}),
                                 **({"square": marks.square_mm, "anchor": marks.anchor} if shaped else {})),
            "sheets": rows}


def write_archive(target, manifest, pages, cut_files):
    """Save a Print & Cut file. `pages` are (marks, images) for each PDF page, `cut_files`
    the SVG text by name."""
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        folder = Path(folder)
        pdf = folder / manifest["pdf"]
        sticker_pdf.write_pages(pdf, pages)
        archive = folder / "matched.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
            output.writestr("registration.json", json.dumps(manifest, indent=2) + "\n")
            output.write(pdf, manifest["pdf"])
            for name, text in cut_files.items():
                output.writestr(name, text)
        # Check the written geometry through the same entry point used in Send.
        loaded = bundle.load(archive)
        for row in loaded.rows:
            if row["cards"]:
                loaded.artwork(row)
        archive.replace(target)
    return target
