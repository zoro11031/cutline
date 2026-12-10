"""Read page-space vectors in the silhouette05 document section.

Binary layout reference: zaydmulani09/studio3svg, SPEC.md sections 2–5.
The rounded-card template writer lives separately in studio3.py.
"""

from __future__ import annotations

import dataclasses
import math
import struct

from .studio3 import MAGIC, Studio3Error


@dataclasses.dataclass(frozen=True)
class Vertex:
    point: tuple[float, float]
    incoming: tuple[float, float] | None
    outgoing: tuple[float, float] | None


@dataclasses.dataclass(frozen=True)
class Outline:
    name: str
    closed: bool
    vertices: tuple[Vertex, ...]
    stroke: str = ""   # "#rrggbb" line color, or "" where the record's style was not recognized
    fill: str = ""     # "#rrggbb", or "" for none


# Style offsets from a shape's properties block, as studio3_document writes them (docs/studio3-format.md).
LINE_RGBA, FILL = 0x12, 0x6C


def _hex(rgba):
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in rgba):
        return ""
    return "#" + "".join(f"{round(v * 255):02x}" for v in rgba[:3])


IMAGE_FILL = 5   # the fill marker of a placed image: u32 length and the image table key follow


def _image_key(data, properties, limit):
    """The image table key of a placed image's record, or None for a vector shape. The marker sits earlier in an
    image's properties block than a vector shape's fill (+0x32 in the samples), so it is searched for."""
    block = _block(data, properties, limit)
    if block is None:
        return None
    found = data.find(b"rounded" + bytes((IMAGE_FILL,)), properties, block[1])
    if found == -1 or found + 12 > block[1]:
        return None
    size = _integer(data, found + 8)
    start = found + 12
    if not 0 < size <= 1024 or start + size > block[1]:
        return None
    try:
        return data[start:start + size].decode("utf-8")
    except UnicodeDecodeError:
        return None


def _style(data, properties, limit):
    """(stroke, fill) from a shape's properties block, or ("", "") unless the fill marker is where Studio puts it."""
    if properties + FILL + 17 > limit or data[properties + FILL - 7:properties + FILL] != b"rounded":
        return "", ""
    stroke = _hex(struct.unpack_from("<4f", data, properties + LINE_RGBA))
    fill = _hex(struct.unpack_from("<4f", data, properties + FILL + 1)) if data[properties + FILL] == 1 else ""
    return stroke, fill


def _integer(data, offset, signed=False):
    return struct.unpack_from("<i" if signed else "<I", data, offset)[0]


def _block(data, offset, limit):
    if offset + 5 > limit or data[offset] != 1:
        return None
    end = offset + 1 + _integer(data, offset + 1)
    if offset + 5 <= end <= limit:
        return offset + 5, end
    return None


def _require_block(data, offset, limit):
    block = _block(data, offset, limit)
    if block is None:
        raise Studio3Error("Invalid Studio3 document block.")
    return block


def _vector(data, offset, limit):
    if offset + 8 > limit:
        raise Studio3Error("Truncated Studio3 vector.")
    pair = struct.unpack_from("<ff", data, offset)
    if not all(math.isfinite(coord) for coord in pair):
        raise Studio3Error("Invalid Studio3 vector coordinate.")
    return pair


def _handle(data, offset, limit):
    if offset >= limit or data[offset] not in (0, 1):
        raise Studio3Error("Invalid Studio3 Bézier handle.")
    if data[offset] == 0:
        return None, offset + 1
    return _vector(data, offset + 1, limit), offset + 9


def _subpaths(data, offset, end, name, style=("", "")):
    if end - offset < 4:
        raise Studio3Error("Truncated Studio3 outline.")
    subpaths = _integer(data, offset, signed=True) + 1
    offset += 4
    if not 0 <= subpaths <= (end - offset) // 9:
        raise Studio3Error("Invalid Studio3 subpath count.")
    for _ in range(subpaths):
        if end - offset < 9:
            raise Studio3Error("Truncated Studio3 subpath.")
        stop = offset + _integer(data, offset)
        closed = data[offset + 4]
        count = _integer(data, offset + 5, signed=True) + 1
        offset += 9
        if (closed not in (0, 1) or stop > end
                or stop < offset or not 0 <= count <= (stop - offset) // 10):
            raise Studio3Error("Invalid Studio3 subpath.")
        vertices = []
        for _ in range(count):
            point = _vector(data, offset, stop)
            incoming, offset = _handle(data, offset + 8, stop)
            outgoing, offset = _handle(data, offset, stop)
            vertices.append(Vertex(point, incoming, outgoing))
        if offset != stop:
            raise Studio3Error("Studio3 subpath size does not match its points.")
        if len(vertices) >= 2:
            yield Outline(name, bool(closed), tuple(vertices), *style)
    if offset != end:
        raise Studio3Error("Studio3 outline size does not match its subpaths.")


def _shape_outline(data, offset, root_end):
    if data[offset - 1] != 0:
        return None
    properties = _block(data, offset, root_end)
    if properties is None:
        return None
    # A 65-byte transform separates the shape properties from page-space points.
    outline = _block(data, properties[1] + 65, root_end)
    if outline is None:
        return None
    _, end = outline
    if end + 9 >= root_end or data[end] != 1:
        return None
    tail = _block(data, end + 9, root_end)
    if tail is None:
        return None
    name_offset = tail[1]
    if name_offset + 4 > root_end:
        return None
    size = _integer(data, name_offset)
    start = name_offset + 4
    if start + size > root_end:
        return None
    try:
        name = data[start:start + size].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if name and not name.isprintable():
        return None
    return outline, name, _style(data, offset, root_end), properties[1]


@dataclasses.dataclass(frozen=True)
class Registration:
    """Print & Cut registration marks as a document stores them (all mm)."""
    insets_mm: tuple[float, float, float, float]   # left, top, right, bottom
    length_mm: float
    thickness_mm: float
    inverted: bool


# Offsets from the page block's content, read from Studio 5.0.556.1 saves with one Print & Cut setting changed
# at a time (2026-12-10). The page size is at +0x29.
REG_ENABLED, REG_INSETS, REG_KIND, REG_LENGTH, REG_THICKNESS, PAGE_INVERTED = 0x04, 0x05, 0x15, 0x1D, 0x21, 0x41


def _page_block(data):
    if len(data) < 0x400 or not data.startswith(MAGIC):
        raise Studio3Error("Expected a .studio3 document with the silhouette05 header.")
    document_end = 0x400 + struct.unpack_from("<Q", data, 0x10)[0]
    if document_end > len(data) or data[0x400:0x40D] != MAGIC:
        raise Studio3Error("Invalid or truncated Studio3 document section.")
    first, root_end = _require_block(data, 0x40D, document_end)
    _, first_end = _require_block(data, first, root_end)
    page_block, page_end = _require_block(data, first_end, root_end)
    return page_block, page_end, root_end


def load_registration(data):
    """The document's registration marks, or None when they are off.

    Raises Studio3Error for settings Cutline has not seen Studio write: a mark kind other than the one every
    sample carried, or values out of range."""
    page_block, page_end, _ = _page_block(data)
    if page_block + PAGE_INVERTED >= page_end:
        raise Studio3Error("Truncated Studio3 page settings.")
    if data[page_block + REG_ENABLED] not in (0, 1):
        raise Studio3Error("Unrecognized Studio3 registration setting.")
    if not data[page_block + REG_ENABLED]:
        return None
    insets = struct.unpack_from("<4f", data, page_block + REG_INSETS)
    length, thickness = struct.unpack_from("<2f", data, page_block + REG_LENGTH)
    if struct.unpack_from("<2I", data, page_block + REG_KIND) != (1, 1):
        raise Studio3Error("This file's registration marks can't be read. Choose the default marks in "
                           "Silhouette Studio and save the file again.")
    if not (all(math.isfinite(v) and 0 <= v <= 100 for v in insets) and math.isfinite(length)
            and 0 < length <= 100 and math.isfinite(thickness) and 0 < thickness <= 10):
        raise Studio3Error("Invalid Studio3 registration mark settings.")
    return Registration(tuple(round(v, 3) for v in insets), round(length, 3), round(thickness, 3),
                        data[page_block + PAGE_INVERTED] == 1)


def load_vectors(data):
    """Return the declared page size and vector outlines in document order."""
    page_block, page_end, root_end = _page_block(data)
    page = _vector(data, page_block + 0x29, page_end)
    if min(page) <= 0 or max(page) > 100_000:
        raise Studio3Error("Invalid Studio3 page dimensions.")

    # Child blocks can be inside properties or between raw values. Scan block
    # markers and deduplicate by the page-space block, which has one record tail.
    outlines, frames = {}, set()
    marker = data.find(b"\x01", page_end, root_end)
    while marker != -1:
        shape = _shape_outline(data, marker, root_end)
        if shape is not None:
            (start, end), name, style, _ = shape
            # A placed image's record carries its frame as a path; Studio does not cut it.
            if _image_key(data, marker, root_end) is not None:
                frames.add(start)
                outlines.pop(start, None)
            elif start not in outlines and start not in frames:
                outlines[start] = tuple(_subpaths(data, start, end, name, style))
        marker = data.find(b"\x01", marker + 1, root_end)
    paths = tuple(path for start in sorted(outlines) for path in outlines[start])
    if not paths and not load_images(data):
        raise Studio3Error("No supported vector outlines found in the Studio3 document.")
    return page, paths


def encode_path(outlines):
    """Encode a Studio3 page-space path block from its ordered subpaths."""
    def vector(pair):
        try:
            x, y = pair
            if math.isfinite(x) and math.isfinite(y):
                return struct.pack("<ff", x, y)
        except (TypeError, ValueError, OverflowError, struct.error):
            pass
        raise Studio3Error("Invalid or unrepresentable Studio3 vector coordinate.")

    def handle(pair):
        return b"\x00" if pair is None else b"\x01" + vector(pair)

    subpaths = []
    for outline in outlines:
        if type(outline.closed) is not bool or len(outline.vertices) < 2:
            raise Studio3Error("A Studio3 subpath needs an open or closed flag and at least two vertices.")
        vertices = b"".join(vector(vertex.point) + handle(vertex.incoming) + handle(vertex.outgoing)
                            for vertex in outline.vertices)
        subpaths.append(struct.pack("<IBi", 9 + len(vertices), outline.closed, len(outline.vertices) - 1)
                        + vertices)
    body = struct.pack("<i", len(subpaths) - 1) + b"".join(subpaths)
    return b"\x01" + struct.pack("<I", len(body) + 4) + body


@dataclasses.dataclass(frozen=True)
class PlacedImage:
    """A raster image on the page: its file bytes as Studio stores them, and where they go. `matrix` is
    (a, b, tx, c, d, ty), mapping the image's -1..1 square onto the page in mm."""
    name: str
    data: bytes
    matrix: tuple[float, float, float, float, float, float]


def _image_table(data):
    """{key: (file name, bytes)} from the section after the document (Studio 5.0.556.1 saves, 2026-12-10):
    01, u64 length, i64 entries - 1, then per entry u64 length, a u64-prefixed key, a u64, a u64-prefixed file
    name, the pixel size and resolution, and the image file itself after its u64 length."""
    sizes = struct.unpack_from("<14Q", data, 0x10)
    start = 0x400 + sizes[0]
    end = start + sizes[1]
    if end > len(data) or end - start < 17 or data[start] != 1:
        return {}
    count = struct.unpack_from("<q", data, start + 9)[0] + 1
    offset, table = start + 17, {}
    for _ in range(max(0, count)):
        if offset + 8 > end:
            break
        size = struct.unpack_from("<Q", data, offset)[0]   # counts its own 8 bytes
        entry, entry_end = offset + 8, offset + size
        if entry_end > end or entry + 8 > entry_end:
            break
        key_size = struct.unpack_from("<Q", data, entry)[0]
        key = data[entry + 8:entry + 8 + key_size].decode("utf-8", "replace")
        name_at = entry + 8 + key_size + 8
        name_size = struct.unpack_from("<Q", data, name_at)[0] if name_at + 8 <= entry_end else 0
        name = data[name_at + 8:name_at + 8 + name_size].decode("utf-8", "replace") or key
        for signature in (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"):
            found = data.find(signature, name_at, entry_end)
            if found >= 8:
                length = struct.unpack_from("<Q", data, found - 8)[0]
                if found + length <= entry_end:
                    table[key] = (name, data[found:found + length])
                    break
        offset = entry_end
    return table


def load_images(data):
    """The placed images in document order, each with its bytes from the image table."""
    page_block, page_end, root_end = _page_block(data)
    table = _image_table(data)
    images, seen = [], set()
    marker = data.find(b"\x01", page_end, root_end)
    while marker != -1:
        key = _image_key(data, marker, root_end)
        shape = _shape_outline(data, marker, root_end) if key is not None else None
        if shape is not None and key in table and shape[3] not in seen:
            seen.add(shape[3])
            matrix = struct.unpack_from("<9f", data, shape[3])
            if all(math.isfinite(v) for v in matrix) and matrix[6:] == (0.0, 0.0, 1.0):
                images.append(PlacedImage(table[key][0], table[key][1], tuple(matrix[:6])))
        marker = data.find(b"\x01", marker + 1, root_end)
    return tuple(images)
