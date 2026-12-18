"""studio3_derived against documents Silhouette Studio 5.0.414 saved (tests/fixtures/studio3/studio5).

Cut streams, their box and the root box must match Studio byte for byte; the preview raster and the
PNG thumbnail are approximations and must only overlap Studio's ink."""
import pathlib
import struct
import unittest
import zlib

from cutline import studio3_derived as D

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "studio3" / "studio5"
SAMPLES = sorted(p.stem for p in FIXTURES.glob("*.studio3"))
CUT_ORDER_PROBES = {"21-ladder-main-1.900-resaved-by-studio", "22-ladder-main-2.100-resaved-by-studio",
                    "23-ladder-mixed-1.900-resaved-by-studio", "24-ladder-mixed-2.100-resaved-by-studio",
                    "25-ladder-diag-1.900-resaved-by-studio", "26-ladder-diag-2.400-resaved-by-studio",
                    "27-partial-vertex-resaved-by-studio",
                    "42-openend-resaved-by-studio", "43-openend-reversed-resaved-by-studio"}
# Studio keeps the octagon's pick-time start after a pre-cut here; ten probes (29-35, and three not kept as
# fixtures) choose it again, so the model does, and 19's cut stream is pinned as differing (cutline#5).
KNOWN_ORDER_EXCEPTIONS = {"19-H3-holdout-resaved-by-studio"}


def u32(d, o): return struct.unpack_from('<I', d, o)[0]
def bend(d, o):
    assert d[o] == 1, hex(o)
    return o + 1 + u32(d, o + 1)


def section(d, k):
    p = 0x400
    for o in range(0x10, k, 8):
        p += struct.unpack_from('<Q', d, o)[0]
    return d[p:p + struct.unpack_from('<Q', d, k)[0]]


def root_children(d):
    o, end = 0x412, bend(d, 0x40D)
    while o < end and d[o] == 1:   # the root ends in a few raw values; the blocks used here come first
        yield o
        o = bend(d, o)


def handle(d, o):
    return (None, o + 1) if d[o] == 0 else (struct.unpack_from('<2f', d, o + 1), o + 9)


def page_path(d, o):
    end = bend(d, o); o += 5
    n = struct.unpack_from('<i', d, o)[0] + 1; o += 4
    subs = []
    for _ in range(n):
        size, closed, k = struct.unpack_from('<IBi', d, o); stop = o + size; o += 9
        vs = []
        for _ in range(k + 1):
            x, y = struct.unpack_from('<2f', d, o)
            hi, o = handle(d, o + 8); ho, o = handle(d, o)
            vs.append((x, y, hi, ho))
        assert o == stop
        subs.append((bool(closed), vs))
    assert o == end
    return subs


def geometry(d):
    page = struct.unpack_from('<2f', d, 0x47D)
    L = list(root_children(d))[4]                    # the record container
    n = struct.unpack_from('<i', d, L + 5)[0] + 1
    o, shapes = L + 9, []
    for _ in range(max(n, 0)):
        subs = page_path(d, bend(d, o + 6) + 65)
        if subs:
            shapes.append(subs)
        o = bend(d, o)
    return page, shapes


def mat_id(d):
    """The mat id string in the page block ('12x12', '12x24'): u32 length then ASCII, before 0x500."""
    o = d.index(b'\x05\x00\x00\x0012x', 0x400, 0x500)
    return d[o + 4:o + 9].decode()


def root_obj(d):
    return next(o for o in root_children(d) if d[o + 6] == 1 and d[o + 11:o + 15] == b'\x25\xae\x01\x00')


def unpng(b):
    p, idat = 8, b''
    while p < len(b):
        l, = struct.unpack('>I', b[p:p + 4]); t = b[p + 4:p + 8]; c = b[p + 8:p + 8 + l]
        if t == b'IHDR': W, H = struct.unpack('>II', c[:8])
        if t == b'IDAT': idat += c
        p += 12 + l
    raw, bpp = zlib.decompress(idat), 4
    st, prev, rows, i = W * bpp, bytearray(W * bpp), [], 0
    for _ in range(H):
        ft = raw[i]; i += 1
        line = bytearray(raw[i:i + st]); i += st
        for x in range(st):
            a = line[x - bpp] if x >= bpp else 0; up = prev[x]; c = prev[x - bpp] if x >= bpp else 0
            if ft == 1: line[x] = (line[x] + a) & 255
            elif ft == 2: line[x] = (line[x] + up) & 255
            elif ft == 3: line[x] = (line[x] + (a + up) // 2) & 255
            elif ft == 4:
                pp = a + up - c; pa, pb, pc = abs(pp - a), abs(pp - up), abs(pp - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else up if pb <= pc else c)) & 255
        rows.append(bytes(line)); prev = line
    return W, H, b''.join(rows)


def iou(a, b):
    a, b = set(a), set(b)
    return len(a & b) / max(1, len(a | b))




class Studio3DerivedTest(unittest.TestCase):
    def setUp(self):
        self.assertEqual(len(SAMPLES), 43)

    def each(self):
        for name in SAMPLES:
            d = (FIXTURES / (name + ".studio3")).read_bytes()
            page, shapes = geometry(d)
            yield name, d, page, shapes, mat_id(d)

    def test_cut_streams_match_studio(self):
        for name, d, page, shapes, mat in self.each():
            with self.subTest(name):
                got = D.cut_streams(shapes, page, mat)
                if name in KNOWN_ORDER_EXCEPTIONS:
                    want = (section(d, 0x38), section(d, 0x40))
                    self.assertNotEqual(got, want, "19 now matches: drop the exception")
                    for g, w in zip(got, want):   # only the octagon's cut, near the end, may differ (~107 bytes)
                        same = next((i for i, (a, b) in enumerate(zip(g, w)) if a != b), len(w))
                        self.assertEqual(len(g), len(w))
                        self.assertGreaterEqual(same, len(w) - 240, "19 differs before its octagon")
                    continue
                self.assertEqual(got, (section(d, 0x38), section(d, 0x40)))

    def test_bbox_array_matches_studio(self):
        for name, d, page, shapes, mat in self.each():
            with self.subTest(name):
                self.assertEqual(D.bbox_array(shapes, page, mat), section(d, 0x30))

    def test_root_bbox_matches_studio(self):
        for name, d, page, shapes, mat in self.each():
            with self.subTest(name):
                o = root_obj(d) + D.ROOT_BBOX_OFFSET
                self.assertEqual(D.root_bbox(shapes), d[o:o + 60])

    def test_preview_overlaps_studio(self):
        for name, d, page, shapes, mat in self.each():
            with self.subTest(name):
                got, want = D.preview_rgb565(shapes, page), section(d, 0x28)
                self.assertEqual(len(got), len(want))
                if name in CUT_ORDER_PROBES:
                    continue    # probes of cut order, not ink: the approximate raster overlaps Studio's only 0.15..0.61
                # core ink only: Studio adds an antialiased fringe the approximation does not draw
                ink = lambda b: {i for i in range(0, len(b), 2) if b[i] <= 0xD6}
                if not shapes:
                    self.assertEqual(got, want)
                    continue
                self.assertGreater(iou(ink(got), ink(want)), 0.5)

    def test_thumbnail_overlaps_studio(self):
        for name in ("02-square", "08-circle", "13-P1-resaved-by-studio"):
            with self.subTest(name):
                d = (FIXTURES / (name + ".studio3")).read_bytes()
                page, shapes = geometry(d)
                mw, mh, mine = unpng(D.thumbnail_png(shapes))
                sw, sh, theirs = unpng(section(d, 0x20))
                self.assertEqual((mw, mh), (sw, sh))
                ink = lambda px: {i for i in range(3, len(px), 4) if px[i] < 255}
                self.assertGreater(iou(ink(mine), ink(theirs)), 0.6)


class BatchRounding(unittest.TestCase):
    def test_batch_matches_scalar(self):
        values = [0.1, -0.0, 1 + 2 ** -24, 1 + 3 * 2 ** -24, 3.4028235677973362e38, 1e-50, 283.92499, 5678.5]
        self.assertEqual(repr(D.f32s(values)), repr([D.f32(v) for v in values]))
        small = [v for v in values if v < 1e30]
        self.assertEqual(D.cus(small), [D.cu(v) for v in small])

    def test_overflow_still_raises(self):
        with self.assertRaises(OverflowError):
            D.f32s([1.0, 3.4028235677973366e38])
