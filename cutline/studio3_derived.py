"""Sections Silhouette Studio 5.0.414 derives from a document's geometry, recomputed from shapes.

Sample numbers below refer to tests/fixtures/studio3/studio5/.

Input: shapes = [shape, ...]; shape = [subpath, ...];
subpath = (closed, [(x, y, handle_in | None, handle_out | None), ...]) in page mm, y down,
handles relative to their point. page = (width_mm, height_mm). Every function also takes the
shapes as the Flat that flatten() makes, which is what the native library reads.
Studio reads the f32 values stored in the file, so the library first rounds every input to f32.
"""
import array
import itertools
import ctypes
import math
import struct
import zlib

from . import _native

KEY = 0xA9            # XOR key of sections 0x38 / 0x40
UNITS = 20            # cutter units per mm
MARGIN = 30           # \30,30 lower-left; Z = page - 30 units


def f32(v):
    return struct.unpack('<f', struct.pack('<f', v))[0]


def cu(v):
    """mm -> cutter units: f32 multiply, then round half up (02: 283.92499*20 -> 5678.5 -> 5679)."""
    return math.floor(f32(f32(v) * UNITS) + 0.5)


class Flat:
    """Shapes as the arrays the native library reads: vertices per subpath, closed flags, one flag byte per
    vertex (bit 0: incoming handle, bit 1: outgoing), and the coordinates in vertex order (point, incoming,
    outgoing)."""
    __slots__ = ("counts", "closed", "flags", "coords")

    def __init__(self):
        self.counts, self.closed = array.array("Q"), array.array("B")
        self.flags, self.coords = array.array("B"), array.array("d")

    def extend(self, other):
        self.counts += other.counts
        self.closed += other.closed
        self.flags += other.flags
        self.coords += other.coords


def flatten(shapes):
    """The shapes as one Flat. TypeError, ValueError or OverflowError when a value is not a number or a point or
    handle is not two values; the native library refuses values that are not finite f32 numbers."""
    if type(shapes) is Flat:
        return shapes
    out = Flat()
    flags, coords = [], []
    for closed, verts in itertools.chain.from_iterable(shapes):
        out.counts.append(len(verts))
        out.closed.append(1 if closed else 0)
        for x, y, incoming, outgoing in verts:
            coords += (x, y)
            if incoming is None and outgoing is None:
                flags.append(0)
                continue
            flags.append((incoming is not None) | (outgoing is not None) << 1)
            for handle in (incoming, outgoing):
                if handle is not None:
                    hx, hy = handle
                    coords += (hx, hy)
    out.flags.extend(flags)
    out.coords.extend(coords)
    return out


def _address(values):
    return values.buffer_info()[0] if len(values) else None


_STATUS = {
    -1: "a required pointer was null",
    -2: "the shape data was invalid",
    -3: "a coordinate is not a finite f32 number",
    -4: "the shape exceeds a size limit",
    -5: "the native library hit an internal error",
}
_bound_lib = None


def native_lib():
    """The native library with the functions that take shapes typed."""
    global _bound_lib
    lib = _native.require()
    if _bound_lib is not lib:
        size, ptr, f64 = ctypes.c_size_t, ctypes.c_void_p, ctypes.c_double
        shape = [size, ptr, ptr, size, ptr, size, ptr]
        buffer = [ctypes.POINTER(ptr), ctypes.POINTER(size)]
        try:
            for name, args in (
                ("doc_pack_local_geometry", shape + [ctypes.c_uint8] + buffer),
                ("doc_pack_page_path", shape + buffer),
                ("doc_bounds", shape + [ptr, ctypes.POINTER(ctypes.c_uint8)]),
                ("doc_pack_transform", [f64] * 4 + [ptr, size]),
                ("doc_pack_root_bbox", [ctypes.c_uint8] + [f64] * 4 + [ptr, size]),
                ("cut_order", shape + [ptr, ptr, ctypes.POINTER(size)]),
                ("cut_commands", shape + buffer),
                ("image", shape + [ctypes.c_uint8, size, size, ptr, size]),
            ):
                fn = getattr(lib, "cutline_core_studio3_" + name)
                fn.argtypes, fn.restype = args, ctypes.c_int32
            lib.cutline_core_studio3_hypot.argtypes = [f64, f64]
            lib.cutline_core_studio3_hypot.restype = f64
        except AttributeError:
            raise _native.NativeMissing(_native.MISSING_MESSAGE) from None
        _bound_lib = lib
    return lib


def check(what, status):
    if status:
        _native.raise_status(what, status, _STATUS)


def _call(what, name, shapes, *args):
    """Call a native function whose leading arguments are the shapes. `flat` must stay referenced until the
    function returns: the library reads its arrays by address."""
    flat = flatten(shapes)
    check(what, getattr(native_lib(), "cutline_core_studio3_" + name)(
        len(flat.counts), _address(flat.counts), _address(flat.closed), len(flat.flags), _address(flat.flags),
        len(flat.coords), _address(flat.coords), *args))


def native_buffer(what, name, shapes, *args):
    """The bytes a native function that takes shapes returns in a buffer of its own."""
    lib = native_lib()
    ptr, size = ctypes.c_void_p(), ctypes.c_size_t()
    _call(what, name, shapes, *args, ctypes.byref(ptr), ctypes.byref(size))
    try:
        return ctypes.string_at(ptr.value, size.value) if size.value else b""
    finally:
        if ptr.value:
            lib.cutline_core_free_buffer(ptr, size.value)


def cut_order(shapes):
    """[(subpath, start)] in Studio's cut order: the subpath's index over all shapes, and the vertex a closed one
    starts at; for an open one 0, or -1 when it is cut from its last vertex. Zero-length subpaths are left out.
    The rules and the samples behind them are in rust/cutline_core/src/studio3_order.rs."""
    flat = flatten(shapes)
    n = len(flat.counts)
    index, start, count = (ctypes.c_uint32 * n)(), (ctypes.c_int32 * n)(), ctypes.c_size_t()
    _call("cut order", "cut_order", flat, index, start, ctypes.byref(count))
    return list(zip(index[:count.value], start[:count.value]))


def _z(page):
    w, h = page
    return cu(h) - MARGIN, cu(w) - MARGIN


_XOR = bytes(c ^ KEY for c in range(256))


def _enc(cmds):
    return b''.join(c.encode('ascii') + b'\x03' for c in cmds)


# The mat's id string as the page block stores it -> the number in TG<n> (0x40) and in 0x30[96] (= n + 1).
# 14, 16: 12x24 -> TG2, 3; every 12x12 sample, whatever its page size -> TG1, 2. Other mats are unsampled.
MAT_CODE = {'12x12': 1, '12x24': 2}


def _mat(mat):
    if mat not in MAT_CODE:
        raise ValueError('no sample for the %r mat; known: %s' % (mat, ', '.join(MAT_CODE)))
    return MAT_CODE[mat]


def cut_streams(shapes, page, mat='12x12'):
    tg = 'TG%d' % _mat(mat)
    zh, zw = _z(page)
    head = ['FN0', 'TB50,0', '\\%d,%d' % (MARGIN, MARGIN), 'Z%d,%d' % (zh, zw)]
    tail = ['\\0,0', 'M0,0']
    end = ['FN0', 'TB50,0']
    paths = native_buffer("cut commands", "cut_commands", shapes)
    if paths:
        s38 = _enc(head + ['FC0', 'FC0', 'FE0,0', 'FF0,0,0', 'FF0,0,0']) + paths + _enc(['L0'] + tail + end)
        s40 = _enc([tg] + head + ['J1']) + paths + _enc(tail + ['J0'] + end)
    else:
        s38 = _enc(head + tail + end)
        s40 = _enc([tg] + head + tail + end)
    return s38.translate(_XOR), s40.translate(_XOR)


def bounds(shapes):
    """Tight bounds of the drawn outline (curve extrema, not handle tips), f32 inputs, or None."""
    box, found = array.array("d", bytes(32)), ctypes.c_uint8()
    _call("Studio3 bounds", "doc_bounds", shapes, _address(box), ctypes.byref(found))
    return tuple(box) if found.value else None


def bbox_array(shapes, page, mat='12x12', stream_length=None):
    """Section 0x30: 98 u32. [0] len(0x38), [1..4] floor(xmin, ymin, xmax, ymax in units),
    [5] Z height, [6] Z width, [7] 1, [8] Z height, [21] 1 if any shape, [96] mat code + 1; rest 0."""
    a = [0] * 98
    a[0] = len(cut_streams(shapes, page, mat)[0]) if stream_length is None else stream_length
    b = bounds(shapes)
    if b:
        a[1:5] = [math.floor(f32(f32(v) * UNITS)) for v in b]
        a[21] = 1
    zh, zw = _z(page)
    a[5], a[6], a[7], a[8] = zh, zw, 1, zh
    a[96] = _mat(mat) + 1
    return struct.pack('<98I', *a)


ROOT_BBOX_OFFSET = 0x2CA   # from the 01 marker of the root object block (tag 25 ae 01 00)


def root_bbox(shapes):
    """15 f32 at ROOT_BBOX_OFFSET: 3x3 row-major matrix mapping the unit square onto the content
    box [w,0,xmin, 0,h,ymin, 0,0,1], then center (cx, cy) and half-axes (w/2, 0), (0, h/2).
    No shapes: identity and (0.5, 0.5, 0.5, 0, 0, 0.5), as in the blank samples."""
    b = bounds(shapes)
    out = ctypes.create_string_buffer(60)
    status = native_lib().cutline_core_studio3_doc_pack_root_bbox(1 if b else 0, *(b or (0.0,) * 4), out, 60)
    check("Studio3 root bbox", status)
    return out.raw


def _native_raster_lib():
    lib = _native.require()
    fn = lib.cutline_core_line_coverage
    fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t,
                   ctypes.c_size_t, ctypes.c_double, ctypes.c_void_p, ctypes.c_size_t]
    fn.restype = ctypes.c_int32
    return lib


def _coverage(W, H, lines, width):
    """Per-pixel coverage (0..1) of polylines drawn with a box-filtered line of this width."""
    lib = _native_raster_lib()
    coords = array.array('d', itertools.chain.from_iterable(itertools.chain.from_iterable(lines)))
    counts = array.array('Q', map(len, lines))
    out = array.array('d', [0.0]) * (W * H)
    rc = lib.cutline_core_line_coverage(
        coords.buffer_info()[0] if len(coords) else None,
        len(coords),
        counts.buffer_info()[0] if len(counts) else None,
        len(counts),
        W,
        H,
        width,
        out.buffer_info()[0] if W * H else None,
        W * H,
    )
    if rc != 0:
        _native.raise_status("Drawing the preview", rc, _native.NEGATIVE_STATUS_MESSAGES)
    return out.tolist()


THUMBNAIL, PREVIEW = 0, 1   # image kinds of the native library


def _image(shapes, kind, W, H):
    """Pixels of the shapes drawn in the native library; white when there is no geometry."""
    size = W * H * (4 if kind == THUMBNAIL else 2)
    out = ctypes.create_string_buffer(size)
    _call("Drawing the preview", "image", shapes, kind, W, H, out, size)
    return out.raw


PREVIEW_W, PREVIEW_H = 124, 172


def preview_rgb565(shapes, page):
    """Section 0x28. Partial: geometry mapping solved (rotated content fit); pixel values are an
    approximation: Studio's two bytes per pixel are (gray5<<3 | gray5>>2, k<<5 | gray5) with a
    3-bit k whose rule is not solved. Core line pixels are written as Studio's most common c6 f8."""
    return _image(shapes, PREVIEW, PREVIEW_W, PREVIEW_H)


def _png(W, H, rgba):
    raw = b''.join(b'\x00' + rgba[y * W * 4:(y + 1) * W * 4] for y in range(H))

    def chunk(t, c):
        return struct.pack('>I', len(c)) + t + c + struct.pack('>I', zlib.crc32(t + c))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 8, 6, 0, 0, 0))
            + chunk(b'pHYs', struct.pack('>IIB', 2835, 2835, 1))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def _native_thumbnail_rgba(shapes, W, H):
    """RGBA pixels. Studio's ink pixels: alpha = 255 * (1 - coverage), gray = about 254 - alpha."""
    return _image(shapes, THUMBNAIL, W, H)


def thumbnail_png(shapes, size=512):
    """512x512 RGBA, content-fitted (not pixel-exact). Background opaque white; outline pixels as
    Studio writes them: a 1.5 px box-filtered stroke where alpha = 255*(1-coverage) and gray = 254-alpha."""
    return _png(size, size, _native_thumbnail_rgba(shapes, size, size))
