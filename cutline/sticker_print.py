"""Export matched sticker artwork and checked cut geometry."""

from collections import deque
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
    neighbours = ((-1, 0), (0, -1), (1, 0), (0, 1), (-1, -1), (1, -1), (1, 1), (-1, 1))
    for x, y, color in pending:
        original[x, y] = color
    while pending:
        x, y, color = pending.popleft()
        for dx, dy in neighbours:
            a, b = x + dx, y + dy
            if 0 <= a < width and 0 <= b < height and fringe[a, b]:
                original[a, b] = color
                fringe[a, b] = 0
                pending.append((a, b, color))
    return image


def stamp(shape):
    """Rasterize one transformed sticker in physical page space, with bleed."""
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
    """What the print sheet carries, as Studio prints it: placed images, and
    closed shapes with a fill colour."""
    if not shape.visible:
        return False
    if shape.sticker:
        return True
    paths = shape.paths()
    return (bool(shape.fill) or bool(shape.pattern)) and bool(paths) and all(path.closed for path in paths)


def fill_paint(shape, size, origin):
    """The fill as an RGB image of `size` pixels whose top-left is at `origin`
    (mm): a plain colour, Studio's linear gradient from the fill colour to
    the end colour at an angle (0° runs left to right), or a pattern tiled
    from the shape's top-left corner."""
    Image = sticker_assets.pillow()
    if shape.pattern:
        encoded, tile_mm = shape.pattern
        tile = editor_model.pattern_image(encoded).convert("RGBA")
        width = max(1, round(tile_mm * _SCALE))
        height = max(1, round(width * tile.height / tile.width))
        tile = tile.resize((width, height), Image.Resampling.LANCZOS)
        paint = Image.new("RGBA", size, (255, 255, 255, 0))
        for top in range(0, size[1], height):
            for left in range(0, size[0], width):
                paint.paste(tile, (left, top))
        return paint
    start = tuple(int(shape.fill[i:i + 2], 16) for i in (1, 3, 5))
    if not shape.gradient:
        return Image.new("RGBA", size, (*start, 255))
    colour, angle = shape.gradient
    end = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    corners = [x * cos + y * sin for x in (0, size[0]) for y in (0, size[1])]
    low, span = min(corners), max(max(corners) - min(corners), 1e-9)
    strip = Image.linear_gradient("L").rotate(90, expand=True).resize((256, 1))
    scale = 255 / span
    mask = strip.transform(size, Image.Transform.AFFINE, (cos * scale, sin * scale, -low * scale, 0, 0, 0),
                           resample=Image.Resampling.BILINEAR)
    paint = Image.composite(Image.new("RGB", size, end), Image.new("RGB", size, start), mask)
    paint.putalpha(255)
    return paint


def stamp_fill(shape):
    """Rasterize one filled shape in physical page space at the print
    resolution, holes cut by the even-odd rule."""
    from PIL import ImageChops, ImageDraw

    Image = sticker_assets.pillow()
    rings = tuple(path.points for path in shape.paths())
    xs, ys = zip(*(point for ring in rings for point in ring))
    left, top = math.floor(min(xs) * _SCALE) - 1, math.floor(min(ys) * _SCALE) - 1
    right, bottom = math.ceil(max(xs) * _SCALE) + 1, math.ceil(max(ys) * _SCALE) + 1
    size = (right - left, bottom - top)
    if math.prod(size) > 30_000_000:
        raise ValueError(f"{shape.name or shape.kind} is too large to print. Resize it on the page.")
    mask = Image.new("1", size, 0)
    for ring in rings:
        single = Image.new("1", size, 0)
        ImageDraw.Draw(single).polygon([(x * _SCALE - left, y * _SCALE - top) for x, y in ring], fill=1)
        mask = ImageChops.logical_xor(mask, single)
    pixels = fill_paint(shape, size, (left / _SCALE, top / _SCALE))
    coverage = mask.convert("L").point(lambda value: 255 if value else 0)
    pixels.putalpha(ImageChops.multiply(pixels.getchannel("A"), coverage))
    return pixels, left / _SCALE, top / _SCALE, _SCALE


def stamp_shadow(placed, shadow):
    """Studio's Shadow for a printed object: its coverage in the shadow's
    colour and opacity, offset under it."""
    pixels, x, y, scale = placed
    dx, dy, colour, opacity = shadow
    rgb = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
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
    hidden = editor_model.hidden_layers(project)
    shapes = tuple(shape for shape in project.shapes if shape.layer.strip() not in hidden)
    printed = tuple(shape for shape in shapes if prints(shape))
    if not printed:
        return printed, None, "Place an image or fill a shape before exporting Print & Cut."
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
                     pattern=registration.pattern, mark_inset_mm=registration.inset_mm,
                     mark_insets_mm=registration.insets_mm,
                     mark_length_mm=registration.length_mm, mark_thickness_mm=registration.thickness_mm,
                     offset_mm=(0, 0))
    if plan.blocked:
        raise ValueError("Fix these cut checks before exporting.\n" + "\n".join(plan.blocked[:4]))
    marks = plan.marks
    orientation = "portrait" if project.width <= project.height else "landscape"
    size = dict(width=project.width, height=project.height, orientation=orientation)
    # Version 2 carries separate insets: a release that reads only `inset` must refuse it, not mis-cut.
    manifest = {"format": bundle.STICKER_FORMAT, "version": 2 if marks.insets_mm else 1,
                "units": "mm", "origin": "top left",
                "pdf": "print.pdf", "pdfPage": size, "mat": size, "cuttingMat": project.mat,
                "registration": dict(inset=marks.inset_mm, armLength=marks.length_mm,
                                     thickness=marks.thickness_mm, pattern=3 if marks.square else 4,
                                     **({"insets": dict(zip(regmarks.INSET_SIDES, marks.insets_mm))}
                                        if marks.insets_mm else {})),
                "sheets": [dict(sheet=1, frontPage=1, backPage=None, cards=len(drawing.paths), svg="sheet-1.svg")]}

    def print_images():
        # In stacking order, so a fill under an image prints under it.
        for shape in printed:
            placed = stamp(shape) if shape.sticker else stamp_fill(shape)
            name = shape.sticker.name if shape.sticker else shape.name or shape.kind
            if shape.shadow:
                shade = stamp_shadow(placed, shape.shadow)
                check_print_area(f"The shadow of {name}", shade, marks)
                yield shade
            check_print_area(name, placed, marks)
            yield placed

    target = Path(path)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        folder = Path(folder)
        pdf = folder / manifest["pdf"]
        sticker_pdf.write(pdf, marks, print_images())
        cut_svg = template.write_svg(None, plan.grid, drawing.paths)
        archive = folder / "matched.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
            output.writestr("registration.json", json.dumps(manifest, indent=2) + "\n")
            output.write(pdf, manifest["pdf"])
            output.writestr("sheet-1.svg", cut_svg)
        # Check the written geometry through the same entry point used in Send.
        loaded = bundle.load(archive)
        loaded.artwork(loaded.row())
        archive.replace(target)
    return target
