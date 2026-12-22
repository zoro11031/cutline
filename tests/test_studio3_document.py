import base64
import dataclasses
import math
import pathlib
import re
import struct
import unittest
from collections import Counter

from cutline import studio3_derived as D
from cutline import studio3_document as W
from cutline.studio3 import Studio3Error
from cutline.studio3_document import read_document, write_document
from cutline.studio3_paths import Outline, Vertex


def V(x, y, handle_in=None, handle_out=None):
    return Vertex((x, y), handle_in, handle_out)


def Sub(vertices, closed=True):
    return Outline("Polygon", closed, tuple(vertices))

K = 0.5522847498


def rect(x, y, w, h):
    return tuple((Sub(tuple(V(*p) for p in [(x, y), (x + w, y), (x + w, y + h), (x, y + h)])),))


def circle(cx, cy, r):
    k = K * r
    return tuple((Sub((V(cx + r, cy, (0, -k), (0, k)), V(cx, cy + r, (k, 0), (-k, 0)),
                           V(cx - r, cy, (0, k), (0, -k)), V(cx, cy - r, (-k, 0), (k, 0)))),))


SHAPES = [rect(20, 20, 60, 30), circle(150, 60, 35),
          tuple((Sub((V(30, 150), V(110, 150), V(70, 90))),
                 Sub(tuple(V(200 + 45 * math.cos(a), 170 + 45 * math.sin(a))
                               for a in [-math.pi / 2 + 2 * math.pi * i / 5 for i in range(5)])))),
          tuple((Sub((V(30, 250), V(120, 270, None, (20, -40)), V(180, 230, (-30, 0), None)),
                         closed=False),))]


def f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


class Studio3DocumentTest(unittest.TestCase):
    def setUp(self):
        with open(W.TEMPLATE, "rb") as fh:
            self.tpl = fh.read()

    def test_round_trip_geometry(self):
        page, got = read_document(write_document(SHAPES))
        self.assertEqual(page, (f32(304.8), f32(304.8)))
        self.assertEqual(len(got), len(SHAPES))
        for want, have in zip(SHAPES, got):
            self.assertEqual(len(want), len(have))
            for ws, hs in zip(want, have):
                self.assertEqual(ws.closed, hs.closed)
                for wv, hv in zip(ws.vertices, hs.vertices):
                    self.assertEqual((f32(wv.point[0]), f32(wv.point[1])), hv.point)
                    for wh, hh in ((wv.incoming, hv.incoming), (wv.outgoing, hv.outgoing)):
                        self.assertEqual(wh is None, hh is None)
                        if wh is not None:
                            self.assertEqual((f32(wh[0]), f32(wh[1])), hh)

    def test_lengths_and_count(self):
        d = write_document(SHAPES)
        lens = [struct.unpack_from("<Q", d, 0x10 + 8 * i)[0] for i in range(14)]
        self.assertEqual(0x400 + sum(lens), len(d))
        doc_end = 0x400 + lens[0]
        self.assertLessEqual(W._block_end(d, W.ROOT), doc_end)
        self.assertEqual(struct.unpack_from("<i", d, W.LAYERS + 5)[0], len(SHAPES) + 1)
        # the root block still ends where the template's did, relative to the document end
        t_doc_end = 0x400 + struct.unpack_from("<Q", self.tpl, 0x10)[0]
        self.assertEqual(doc_end - W._block_end(d, W.ROOT), t_doc_end - W._block_end(self.tpl, W.ROOT))

    def test_fresh_ids_everywhere(self):
        d = write_document(SHAPES)
        for old in W.TEMPLATE_IDS + (W.TEMPLATE_ROOT_UUID,):
            self.assertNotIn(old, d)
        self.assertNotIn(base64.b64encode(b'{"root_uuid":"' + W.TEMPLATE_ROOT_UUID)[:40], d)
        shape_ids = re.findall(rb"\x07\x00\x00\x00Polygon.{0,40}?\x20\x00\x00\x00([0-9a-f]{32})", d, re.S)
        self.assertEqual(len(set(shape_ids)), len(SHAPES))
        # each per-save id became one new id with as many copies as the template had, and the
        # new ids are distinct from each other and from the shape ids
        hexes = Counter(re.findall(rb"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", d))
        new = Counter({i: n for i, n in hexes.items() if i not in self.tpl and i not in shape_ids})
        want = [self.tpl.count(i) for i in W.TEMPLATE_IDS + (W.TEMPLATE_ROOT_UUID,)]
        self.assertEqual(sorted(new.values()), sorted(want))

    def test_two_documents_differ_in_ids(self):
        a, b = write_document(SHAPES), write_document(SHAPES)
        self.assertNotEqual(a, b)
        self.assertEqual(len(a), len(b))

    def test_serials_unique(self):
        d = write_document(SHAPES)
        serials = []
        end = W._block_end(d, W.LAYERS)
        o = W.LAYERS + 9
        while o < end:
            pe = W._block_end(d, W._block_end(d, o + 6) + 65)
            self.assertEqual(d[pe], 1)
            serials.append(struct.unpack_from("<Q", d, pe + 1)[0])
            o = W._block_end(d, o)
        self.assertEqual(len(serials), len(SHAPES) + 2)
        self.assertEqual(len(set(serials)), len(serials))

    def test_root_bbox(self):
        d = write_document([rect(10, 20, 30, 40)])
        # find it again: the 877-byte block after the record container
        o = W._block_end(d, W.LAYERS)
        idx = d.index(b"\x01\x6d\x03\x00\x00", o)
        for off, want in ((0x2CA, 30), (0x2D2, 10), (0x2DA, 40), (0x2DE, 20), (0x2EE, 25), (0x2F2, 40),
                          (0x2F6, 15), (0x302, 20)):
            self.assertAlmostEqual(struct.unpack_from("<f", d, idx + off)[0], want, places=4, msg=hex(off))

    def test_page_size(self):
        d = write_document([rect(10, 10, 20, 20)], page_mm=(215.9, 279.4))
        self.assertEqual(struct.unpack_from("<2f", d, W.PAGE_WH), (f32(215.9), f32(279.4)))
        self.assertEqual(struct.unpack_from("<2f", d, W.PAGE_ON_MAT), (f32((304.8 - 215.9) / 2), f32((304.8 - 279.4) / 2)))
        self.assertEqual(struct.unpack_from("<I", d, W.MEDIA_ID)[0], 0)
        margin = W.MEDIA_ID + 4
        self.assertEqual(d[margin:margin + 2], b"\x01\xa4")
        self.assertEqual(struct.unpack_from("<2f", d, margin + 0x27), (f32(205.9), f32(269.4)))
        page, shapes = read_document(d)
        self.assertEqual(len(shapes), 1)
        with self.assertRaises(Studio3Error):
            write_document([rect(0, 0, 1, 1)], page_mm=(400, 100))

    def test_local_geometry_maps_to_page_path(self):
        """Studio draws from the local copy and its transform; both copies must agree."""
        d = write_document(SHAPES)
        _, got = read_document(d)
        end = W._block_end(d, W.LAYERS)
        o, n = W.LAYERS + 9, 0
        while o < end:
            props_end = W._block_end(d, o + 6)
            if W._block_end(d, props_end + 65) - (props_end + 65) > 9:   # skip layer records
                g = next(p for p in range(o + 12, props_end)
                         if d[p] == 1 and W._block_end(d, p) == props_end)
                m = struct.unpack_from("<9f", d, props_end)
                q = g + 5
                n_sub = struct.unpack_from("<i", d, q)[0] + 1
                self.assertEqual(n_sub, len(got[n]))
                q += 4
                page_shape = got[n]
                n += 1
                for sp in page_shape:
                    q += 5
                    closed, cnt = struct.unpack_from("<Bi", d, q)
                    q += 5
                    self.assertEqual(bool(closed), sp.closed)
                    for v in sp.vertices:
                        x, y = struct.unpack_from("<2f", d, q + 5)
                        px, py = m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5]
                        self.assertAlmostEqual(px, v.point[0], places=3)
                        self.assertAlmostEqual(py, v.point[1], places=3)
                        r = q + 13
                        for h in (v.incoming, v.outgoing):
                            if d[r] == 0:
                                self.assertIsNone(h)
                                r += 1
                            else:
                                hx, hy = struct.unpack_from("<2f", d, r + 1)
                                self.assertAlmostEqual(m[0] * hx + m[1] * hy, h[0], places=3)
                                self.assertAlmostEqual(m[3] * hx + m[4] * hy, h[1], places=3)
                                r += 9
                        q = r + 3
                del n_sub
            o = W._block_end(d, o)
        self.assertEqual(n, len(SHAPES))

    def test_page_copies_and_mat(self):
        for page, mat in (((215.9, 279.4), "12x12"), ((215.9, 609.6), "12x24"), (None, "12x24"), (None, "12x12")):
            d = write_document([rect(10, 10, 20, 20)], page_mm=page, mat=mat)
            mw, mh = W.MATS[mat]
            w, h = page or (mw, mh)
            copies = W._page_copies(d)
            for k, n in enumerate(copies):
                pw, ph = (w, h) if k < 2 else (mw, mh)
                self.assertEqual(struct.unpack_from("<2f", d, n - 0x31), (f32(pw), f32(ph)), (mat, k))
                self.assertEqual(struct.unpack_from("<2f", d, n - 0x15), (f32((mw - pw) / 2), f32((mh - ph) / 2)))
                self.assertEqual(d[n:n + 5], mat.encode()); self.assertEqual(d[n + 0x3A:n + 0x3F], mat.encode())
                self.assertEqual(struct.unpack_from("<2f", d, n + 5), (f32(mw + 20), f32(mh + 40)))
                media = d[n + 0x71:n + 0x71 + struct.unpack_from("<I", d, n + 0x6D)[0]]
                self.assertEqual(media, b"auto:auto" if (k > 0 or (page is None and mat == "12x12")) else b"")
                m = n + 0x71 + len(media)
                self.assertEqual(struct.unpack_from("<2f", d, m + 0x27), (f32(w - 10), f32(h - 10)))
            self.assertEqual(read_document(d)[0], (f32(w), f32(h)))
        with self.assertRaises(Studio3Error):
            write_document([rect(0, 0, 1, 1)], page_mm=(100, 400), mat="12x12")
        with self.assertRaises(Studio3Error):
            write_document([rect(0, 0, 1, 1)], mat="24x24")

    def test_derived_sections_follow_the_geometry(self):
        page = (215.9, 279.4)
        d = write_document(SHAPES[:3], page_mm=page)
        secs = W._sections(d)
        plain = W._plain(read_document(d)[1])
        s38, s40 = D.cut_streams(plain, page)
        self.assertEqual(secs[(0x38 - 0x10) // 8], s38)
        self.assertEqual(secs[(0x40 - 0x10) // 8], s40)
        self.assertEqual(secs[(0x30 - 0x10) // 8], D.bbox_array(plain, page))
        self.assertTrue(secs[(0x20 - 0x10) // 8].startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(len(secs[(0x28 - 0x10) // 8]), 124 * 172 * 2)
        self.assertNotEqual(secs[(0x28 - 0x10) // 8], b"\xff" * (124 * 172 * 2))
        decoded = bytes(c ^ 0xA9 for c in s38).split(b"\x03")
        self.assertEqual(decoded[:4], [b"FN0", b"TB50,0", b"\\30,30", b"Z5558,4288"])

    def test_rejects_bad_input(self):
        for bad in ([], [tuple(())], [tuple((Sub((V(0, 0),)),))],
                    [tuple((Sub((V(0, 0), V(float("nan"), 1))),))],
                    [rect(-5, 10, 20, 20)], [rect(10, -0.001, 20, 20)],          # above or left of the page
                    [rect(-300, -300, 300.001, 300.001)],                        # once ran out of memory
                    [rect(1e39, 0, 1, 1)], [rect(3e8, 0, 1, 1)],                 # past f32, past u32 units
                    [tuple((Sub((V(0, 0), V("x", 1))),))],
                    [tuple((Sub((V(0, 0), V(1, 1, (1, 2, 3)))),))]):
            with self.subTest(bad=repr(bad)[:60]), self.assertRaises(Studio3Error):
                write_document(bad)
        for page in ((100, 100, 1), (100,), ("a", 100), 5):
            with self.subTest(page=page), self.assertRaises(Studio3Error):
                write_document([rect(10, 10, 20, 20)], page_mm=page)

    def test_content_on_the_page_edges(self):
        for shape in (tuple((Sub((V(0, 10), V(0, 100)), closed=False),)),     # left edge: max x = 0
                      tuple((Sub((V(10, 0), V(100, 0)), closed=False),)),     # top edge: max y = 0
                      tuple((Sub((V(0, 0), V(0, 0)), closed=False),))):      # zero length at the origin
            with self.subTest(shape=shape):
                self.assertEqual(len(read_document(write_document([shape]))[1]), 1)

    def test_computed_12x12_page_is_the_mat(self):
        media = lambda d: d[W.MEDIA_ID + 4:W.MEDIA_ID + 4 + struct.unpack_from("<I", d, W.MEDIA_ID)[0]]
        self.assertEqual(media(write_document([rect(10, 10, 20, 20)], page_mm=(12 * 25.4, 12 * 25.4))), b"auto:auto")

    def test_read_refuses_truncated_documents(self):
        d = write_document(SHAPES)
        for n in (100, 0x800, len(d) // 2, len(d) - 1):
            with self.subTest(n=n), self.assertRaises(Studio3Error):
                read_document(d[:n])
        # full size, but one record's page path claims 10**6 subpaths
        o, end = W.LAYERS + 9, W._block_end(d, W.LAYERS)
        while o < end:
            bad = bytearray(d)
            struct.pack_into("<i", bad, W._block_end(d, o + 6) + 65 + 5, 10 ** 6)
            with self.subTest(record=hex(o)), self.assertRaises(Studio3Error):
                read_document(bytes(bad))
            o = W._block_end(d, o)


STYLE_FIXTURE = (pathlib.Path(__file__).parent / "fixtures" / "studio3" / "studio5-style"
                 / "two-styled-rects-resaved-by-studio.studio3")
# What tests/fixtures/studio3/studio5-style was written with before Studio 5.0.414 opened and re-saved it (cutline#6).
STYLES = [W.Style(line_rgba=(0.1, 0.4, 0.7, 1.0), line_width_mm=2 * 25.4 / 72, fill_rgba=(0.0, 1.0, 0.0, 1.0)),
          W.Style(line_rgba=(1.0, 0.0, 0.0, 1.0))]


def style_fields(d, n):
    """(line rgba, line width, fill, lengths of the properties block and the blocks enclosing the fill) bytes of
    the first n shape records."""
    o, out = W.RECORD, []
    for _ in range(n):
        p = o + 6
        fill = p + W.FILL
        out.append((d[p + W.LINE_RGBA:p + W.LINE_RGBA + 16], d[p + W.LINE_WIDTH:p + W.LINE_WIDTH + 4],
                    d[fill:fill + (17 if d[fill] else 1)], [d[b + 1:b + 5] for b in (p, *(p + x for x in W.FILL_BLOCKS))]))
        o = W._block_end(d, o)
    return out


class StyleTest(unittest.TestCase):
    def test_styles_are_written_as_studio_keeps_them(self):
        studio = style_fields(STYLE_FIXTURE.read_bytes(), 2)
        self.assertEqual(studio[0][2][:1], b"\x01", "the fixture's first shape must be filled, or this checks nothing")
        self.assertNotEqual(studio[1][0], studio[0][0])
        got = style_fields(write_document([rect(20, 20, 60, 40), rect(120, 20, 40, 40)], styles=STYLES), 2)
        self.assertEqual(got, studio)

    def test_a_fill_adds_its_16_bytes_and_the_document_still_reads(self):
        shapes = [rect(20, 20, 60, 40)]
        plain, filled = write_document(shapes), write_document(shapes, styles=[W.Style(fill_rgba=(0, 1, 0, 1))])
        self.assertEqual(len(filled) - len(plain), 16)
        self.assertEqual(read_document(filled), read_document(plain))

    def test_no_styles_is_studios_default(self):
        d = write_document([rect(20, 20, 60, 40)])
        self.assertEqual([f[:3] for f in style_fields(d, 1)], [(struct.pack("<4f", 0, 0, 0, 1), struct.pack("<f", 0), b"\x00")])

    def test_bad_styles_are_refused(self):
        one = [rect(20, 20, 60, 40)]
        for bad in ([W.Style(line_rgba=(1, 0, 0))], [W.Style(line_rgba=(2, 0, 0, 1))], [W.Style(line_width_mm=-1)],
                    [W.Style(line_width_mm=float("nan"))], [W.Style(line_width_mm="1")], [W.Style(fill_rgba=(0, 0, 0))],
                    [W.Style(line_width_mm=True)], [W.Style(line_width_mm=1e300)], [W.Style(line_rgba="0001")],
                    [W.Style(line_rgba=(True, 0, 0, 1))], [None], [{"line_rgba": (0, 0, 0, 1)}], [W.Style(), W.Style()],
                    [W.Style(cut=0)], [W.Style(cut=None)]):
            with self.subTest(bad=bad), self.assertRaises(Studio3Error):
                write_document(one, styles=bad)


# Studio 5.0.414's saves of STYLE_FIXTURE after Send > "Cut by Line Color", with one color's cut switched off (cutline#6).
CUT_OFF_FIXTURES = {i: STYLE_FIXTURE.with_name(f"two-styled-rects-{c}-cut-off-by-studio.studio3")
                    for i, c in ((0, "blue"), (1, "red"))}
# One black square through Send, its cut switched off (the predecessor's sample; cutline#6).
SQUARE_CUT_OFF = STYLE_FIXTURE.with_name("one-square-cut-off-by-studio.studio3")
# write_document([rect(30, 30, 50, 50)], styles=[Style(cut=False)]), opened and re-saved by Studio 5.0.414 in Design.
SQUARE_WRITTEN_RESAVED = STYLE_FIXTURE.with_name("one-square-written-cut-off-resaved-by-studio.studio3")


def cut_fields(d, n=2):
    """What a cut setting changes: the cut-settings map's mode and count, its line-color entries and current
    key, each shape's cut mode, the root object's cached box and the sections Studio derives from what it cuts."""
    o = d.index(b"layer_@cnon:") - 18
    m = d[o:W._block_end(d, o)]
    lines = m[m.index(b"\x12\x00\x00\x00layer_@line:"):]
    root = d.index(bytes.fromhex("25ae0100")) - 0xB + D.ROOT_BBOX_OFFSET
    modes, r = [], W.RECORD
    for _ in range(n):
        modes.append(d[W._block_end(d, r + 6) + 60])     # the byte after the record's transform
        r = W._block_end(d, r)
    sec = W._sections(bytearray(d))
    return (m[5], m[10], lines, modes, d[root:root + 60], sec[4], sec[5], sec[6])


class CutTest(unittest.TestCase):
    shapes = [rect(20, 20, 60, 40), rect(120, 20, 40, 40)]

    def test_cut_off_is_written_as_studio_keeps_it(self):
        for i, path in CUT_OFF_FIXTURES.items():
            with self.subTest(off=path.name):
                styles = list(STYLES)
                styles[i] = dataclasses.replace(styles[i], cut=False)
                studio = cut_fields(path.read_bytes())
                self.assertEqual(studio[2].count(b"layer_@line:"), 2)
                self.assertEqual(cut_fields(write_document(self.shapes, styles=styles)), studio)

    def test_one_black_square_cut_off_is_written_as_studio_keeps_it(self):
        studio = SQUARE_CUT_OFF.read_bytes()
        page, shapes = read_document(studio)
        self.assertEqual(len(shapes), 1)
        self.assertEqual(cut_fields(studio, 1)[2].count(b"layer_@line:"), 2, "Studio keeps an FF0000 entry too")
        self.assertEqual(cut_fields(write_document(shapes, page, styles=[W.Style(cut=False)]), 1), cut_fields(studio, 1))

    def test_the_fixtures_differ_in_what_is_cut(self):
        blue, red = (cut_fields(p.read_bytes()) for p in CUT_OFF_FIXTURES.values())
        self.assertNotEqual(blue[2], red[2])
        self.assertNotEqual(blue[6], red[6])

    def test_everything_cut_leaves_the_template_standard_mode(self):
        d = write_document(self.shapes, styles=STYLES)
        self.assertNotIn(b"layer_@line:", d)
        tpl = W.TEMPLATE.read_bytes()
        cut_map = lambda b, o: b[o:W._block_end(b, o)]
        self.assertEqual(cut_map(d, d.index(b"layer_@cnon:") - 18), cut_map(tpl, W.CUT_MAP))
        r = W.RECORD
        for _ in self.shapes:
            self.assertEqual(d[W._block_end(d, r + 6) + 60], 2)
            r = W._block_end(d, r)

    def test_cut_off_keeps_the_root_block_and_sections_consistent(self):
        d = write_document(SHAPES, styles=[W.Style(), W.Style(line_rgba=(0, 0, 1, 1), cut=False), W.Style(), W.Style()])
        tpl = W.TEMPLATE.read_bytes()
        doc_end, t_doc_end = (0x400 + struct.unpack_from("<Q", b, 0x10)[0] for b in (d, tpl))
        self.assertEqual(doc_end - W._block_end(d, W.ROOT), t_doc_end - W._block_end(tpl, W.ROOT))
        self.assertEqual(0x400 + sum(len(s) for s in W._sections(bytearray(d))), len(d))
        self.assertEqual(read_document(d)[1], read_document(write_document(SHAPES))[1])

    def test_studio_keeps_a_written_cut_off(self):
        d = SQUARE_WRITTEN_RESAVED.read_bytes()
        flags = [(m.group(1), d[m.start() - 4 + W.LINE_ENTRY_CUT]) for m in re.finditer(rb"layer_@line:([0-9A-F]{6})", d)]
        self.assertEqual(flags, [(b"000000", 0), (b"FF0000", 1)], "Studio appends the FF0000 entry a table lacks")
        sec = W._sections(bytearray(d))
        self.assertEqual((sec[4], sec[5], sec[6]), (D.bbox_array([], (304.8, 304.8)), *D.cut_streams([], (304.8, 304.8))))
        self.assertEqual(d[W._block_end(d, W.RECORD + 6) + 60], 2, "a Design save puts the shape's cut mode back to 02")

    def test_nothing_cut_leaves_empty_cut_data_and_the_drawing(self):
        styles = [dataclasses.replace(s, cut=False) for s in STYLES]
        d = write_document(self.shapes, styles=styles)
        sec = W._sections(bytearray(d))
        plain = W._plain(self.shapes)
        self.assertEqual((sec[5], sec[6]), D.cut_streams([], (304.8, 304.8)))
        self.assertEqual(sec[4], D.bbox_array([], (304.8, 304.8)))
        self.assertEqual(sec[2], D.thumbnail_png(plain))
        self.assertEqual(read_document(d), read_document(write_document(self.shapes, styles=STYLES)))

    def test_shapes_sharing_a_line_color_must_agree_on_cut(self):
        red = W.Style(line_rgba=(1, 0, 0, 1))
        with self.assertRaises(Studio3Error):
            write_document(self.shapes, styles=[red, dataclasses.replace(red, cut=False)])
        d = write_document(self.shapes, styles=[dataclasses.replace(red, cut=False)] * 2)
        self.assertEqual(d.count(b"layer_@line:FF0000"), 1)

    def test_line_key_is_studios_hex(self):
        self.assertEqual(W._line_key(STYLES[0].line_rgba), "1A66B2")      # Studio shows RGB(26, 102, 178)
        self.assertEqual(W._line_key((1, 0, 0, 0.5)), "FF0000")


class TestTemplateChecks(unittest.TestCase):
    def test_a_changed_template_is_a_format_error(self):
        import pathlib
        import tempfile
        from cutline import studio3_document as sd
        from cutline.studio3 import Studio3Error
        data = bytearray(pathlib.Path(sd.TEMPLATE).read_bytes())
        data[sd.ROOT_OBJ] ^= 0xFF
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "changed.studio3"
            path.write_bytes(bytes(data))
            with self.assertRaisesRegex(Studio3Error, "root object"):
                sd._Template(path)


class BatchedGeometry(unittest.TestCase):
    def test_fast_geometry_matches_per_value(self):
        from cutline import studio3_document as doc
        from cutline.studio3_paths import Outline, Vertex
        shape = (Outline("Path", True, (Vertex((1.5, 2.5), (0.25, -1.0), None), Vertex((3.0, 0.0), None, (2.0, 1.0)),
                                        Vertex((4.0, 5.5), (1.0, 1.0), (-1.0, 0.5)))),
                 Outline("Path", False, (Vertex((0.0, 0.0), None, None), Vertex((9.0, 8.0), None, None))))
        self.assertEqual(doc._local_geometry_fast(shape), doc._local_geometry_slow(shape))

    def test_native_packing_bounds_and_transforms_match_reference(self):
        from cutline.studio3_paths import encode_path

        for shape in SHAPES:
            with self.subTest(shape=len(shape)):
                self.assertEqual(W._local_geometry_fast(shape), W._local_geometry_slow(shape))
                self.assertEqual(W._page_path(shape), encode_path(shape))
                ref_box = D.bounds(W._plain([shape]))
                self.assertEqual(W._bounds(shape), ref_box)
                x0, y0, x1, y1 = ref_box
                ref_xf = (struct.pack("<9f", 1, 0, 0, 0, -1, 0, 0, 0, 1)
                          + struct.pack("<6f", (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, 0, 0, -(y1 - y0) / 2))
                self.assertEqual(W._transform(shape), ref_xf)

        # Root bbox matches studio3_derived.root_bbox for both populated and empty cut lists
        for cut_shapes in (SHAPES, []):
            buf = bytearray(W.ROOT_OBJ + D.ROOT_BBOX_OFFSET + 60)
            W._root_bbox(buf, cut_shapes)
            got = bytes(buf[W.ROOT_OBJ + D.ROOT_BBOX_OFFSET:W.ROOT_OBJ + D.ROOT_BBOX_OFFSET + 60])
            self.assertEqual(got, D.root_bbox(W._plain(cut_shapes)))

        # Float32 packing matches struct.pack and rejects non-finite / f32-overflow inputs
        self.assertEqual(W._packed([0.0, -0.0, 1.5, -279.4]), struct.pack("<4f", 0.0, -0.0, 1.5, -279.4))
        self.assertIsNone(W._packed([1.0, float("nan")]))
        self.assertIsNone(W._packed([1.0, 1e39]))
