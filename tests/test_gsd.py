"""Graphtec GSD import. The files are built here: the real ones the reader was checked against may not be shared
(docs/file-formats.md)."""

import math
import pathlib
import struct
import tempfile
import unittest
import unittest.mock

from cutline import gsd, importer

PAGE = (297.0, 210.0)
CODES = {1: "B", 2: "H", 3: "i", 4: "d"}


def record(tag, kind, *values):
    if kind == 0:
        return struct.pack("<HBB", tag, 0, values[0])
    if kind == 5:
        return struct.pack("<HBB", tag, 5, len(values[0])) + values[0]
    return struct.pack(f"<HBB{len(values)}{CODES[kind]}", tag, kind, len(values), *values)


def shape(kind, box, *fields, color=0):
    (x0, y0), (x1, y1) = box
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return b"".join([record(0x0400, 0, 24), record(0x0401, 3, kind), record(0x0404, 3, color),
                     *(record(0x0440 + i, 4, *corner) for i, corner in enumerate(corners)),
                     record(0x0444, 4, 0.0), *fields])


def box_of(points):
    xs, ys = zip(*points)
    return (min(xs), min(ys)), (max(xs), max(ys))


def points(*rows):
    return [record(0x040A, 4, *row) for row in rows]


def line(a, b, color=0):
    return shape(0, box_of((a, b)), *points(a, b), color=color)


def polyline(vertices, closed, third=0.0):
    return shape(1, box_of(vertices), record(0x0416, 3, int(closed)), record(0x040B, 3, len(vertices)),
                 *(record(0x040C, 4, *v, third) for v in vertices))


def arc(center, major, ratio, start, end, closed=0, box=None, extra=()):
    reach = math.hypot(*major)
    box = box or ((center[0] - reach, center[1] - reach), (center[0] + reach, center[1] + reach))
    return shape(4, box, *points(center, major), record(0x0415, 4, ratio), record(0x0414, 4, start),
                 record(0x0414, 4, end), record(0x0416, 3, closed), *points(*extra))


def curve(control, knots, degree=3):
    return shape(5, box_of(control), record(0x0416, 3, 8), record(0x0417, 3, degree),
                 *(record(0x040E, 4, *p) for p in control), *(record(0x0412, 4, float(k)) for k in knots))


def text():
    return shape(6, ((0, 0), (10, 5)), *points((0, 0)), record(0x0422, 5, b"Hello"), record(0x0423, 5, b"Arial"))


def rounded(x0, y0, x1, y1, rx, ry, corners=4):
    """As the program stores it: the box, then arcs from bottom right on, with a radius that is slightly off."""
    ends = [((x1 - rx, y0 + ry), (x1 - rx, y0), (x1, y0 + ry)), ((x0 + rx, y0 + ry), (x0, y0 + ry), (x0 + rx, y0)),
            ((x0 + rx, y1 - ry), (x0 + rx, y1), (x0, y1 - ry)), ((x1 - rx, y1 - ry), (x1, y1 - ry), (x1 - rx, y1))]
    body = shape(9, ((x0, y0), (x1, y1)), *points((x0, y1), (x1, y1), (x1, y0), (x0, y0)), record(0x0416, 1, 1),
                 record(0x0415, 4, 2.0), record(0x0415, 4, 2.0), record(0x0416, 1, 0))
    return body + b"".join(arc(c, (rx * 0.98, 0.0), 1.0, -math.pi / 2 * (i + 1), -math.pi / 2 * i, extra=(a, b))
                           for i, (c, a, b) in enumerate(ends[:corners]))


def document(*shapes, count=None, page=PAGE, origin=(0.0, 0.0), tail=b"\x00\x06\x00\x06anything at all"):
    return (b"GRAPHTEC PRT&CUT" + struct.pack("<II", 6, 1)).ljust(0x80, b"\0") + b"".join([
        record(0x0100, 0, 1), record(0x0201, 5, b"0"), record(0x0300, 0, 5),
        record(0x0301, 3, len(shapes) if count is None else count),
        record(0x0302, 4, *origin), record(0x0303, 4, *page), *shapes]) + tail


class GsdCase(unittest.TestCase):
    def load(self, *shapes, data=None, **options):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "drawing.GSD")
            path.write_bytes(document(*shapes, **options) if data is None else data)
            return importer.load(path)

    def assertPoints(self, path, expected, places=6):
        self.assertEqual(len(path.points), len(expected))
        for got, want in zip(path.points, expected):
            for a, b in zip(got, want):
                self.assertAlmostEqual(a, b, places=places)


class TestShapes(GsdCase):
    def test_page_size_and_y_direction(self):
        drawing = self.load(line((10, 20), (30, 50)))
        self.assertEqual(drawing.page_size_mm, PAGE)
        self.assertPoints(drawing.paths[0], [(10, 190), (30, 160)])

    def test_a_page_that_does_not_start_at_zero(self):
        drawing = self.load(line((15, 20), (30, 50)), origin=(5.0, 10.0))
        self.assertEqual(drawing.page_size_mm, (292.0, 200.0))
        self.assertPoints(drawing.paths[0], [(10, 190), (25, 160)])

    def test_colors_have_red_in_the_low_byte(self):
        drawing = self.load(line((0, 0), (9, 9), color=0x0000FF), line((0, 20), (9, 29), color=0x804000))
        self.assertEqual([path.stroke for path in drawing.paths], ["#ff0000", "#004080"])

    def test_rectangles_and_polylines(self):
        corners = [(10, 50), (40, 50), (40, 20), (10, 20)]
        drawing = self.load(shape(7, ((10, 20), (40, 50)), *points(*corners)),
                            polyline([(1, 1), (5, 1), (5, 9)], True), polyline([(60, 1), (65, 1), (65, 9)], False))
        self.assertEqual([path.closed for path in drawing.paths], [True, True, False])
        self.assertPoints(drawing.paths[0], [(x, 210 - y) for x, y in corners])

    def test_an_arc_runs_counterclockwise_past_zero(self):
        # From the left end to the right end: with Y up, counterclockwise is through the bottom.
        path = self.load(arc((100, 100), (10, 0), 0.5, math.pi, 0.0)).paths[0]
        self.assertFalse(path.closed)
        self.assertAlmostEqual(path.points[0][0], 90)
        self.assertAlmostEqual(path.points[-1][0], 110)
        self.assertAlmostEqual(max(y for _, y in path.points), 115, delta=0.05)
        self.assertGreater(min(y for _, y in path.points), 109.99)

    def test_whole_ellipses_close(self):
        for start, end, flag in ((0.0, math.tau, 1), (-1.06, -1.06, 0)):
            with self.subTest(flag=flag):
                path = self.load(arc((100, 100), (0, 20), 0.25, start, end, flag)).paths[0]
                self.assertTrue(path.closed)
                xs, ys = zip(*path.points)
                self.assertAlmostEqual(max(xs) - min(xs), 10, delta=0.1)
                self.assertAlmostEqual(max(ys) - min(ys), 40, delta=0.1)

    def test_bezier_curves(self):
        control = [(0, 0), (0, 30), (40, 30), (40, 0)]
        path = self.load(curve(control, [0, 0, 0, 0, 1, 1, 1, 1])).paths[0]
        self.assertAlmostEqual(min(y for _, y in path.points), 210 - 22.5, places=2)
        self.assertPoints(path.__class__((path.points[0], path.points[-1]), False), [(0, 210), (40, 210)])

    def test_longer_splines_match_the_same_curve_split_in_two(self):
        # Inserting a knot at 0.5 changes the control points and not the curve.
        control = [(0, 0), (0, 30), (40, 30), (40, 0)]
        mid = [tuple((a + b) / 2 for a, b in zip(p, q)) for p, q in zip(control, control[1:])]
        whole = self.load(curve(control, [0] * 4 + [1] * 4)).paths[0].points
        split = self.load(curve([control[0], *mid, control[-1]], [0] * 4 + [0.5] + [1] * 4)).paths[0].points
        for point in split:
            self.assertLess(min(math.dist(point, other) for other in whole), 0.5)
        self.assertTrue(any(math.dist(point, (20, 210 - 22.5)) < 1e-6 for point in split))

    def test_rounded_rectangles_reach_their_sides(self):
        # Corners twice as tall as wide, as after stretching. The stored radius would leave gaps.
        drawing = self.load(rounded(10, 20, 50, 100, 5, 10), count=1)
        path, = drawing.paths
        self.assertTrue(path.closed)
        xs, ys = zip(*path.points)
        for got, want in zip((min(xs), max(xs), min(ys), max(ys)), (10, 50, 110, 190)):
            self.assertAlmostEqual(got, want)
        # The sides are straight: the longest steps are the four sides without their corners.
        steps = sorted((math.dist(a, b) for a, b in zip(path.points, path.points[1:] + path.points[:1])), reverse=True)
        for got, want in zip(steps, (60, 60, 30, 30)):
            self.assertAlmostEqual(got, want)
        self.assertLess(steps[4], 5)
        self.assertTrue(any("rounded rectangles" in warning for warning in drawing.warnings))


class TestJoining(GsdCase):
    def test_touching_lines_become_one_outline_whatever_their_direction(self):
        a, b, c = (10, 10), (50, 10), (30, 40)
        drawing = self.load(line(a, b), line(c, b), line(c, a))
        path, = drawing.paths
        self.assertTrue(path.closed)
        self.assertPoints(path, [(x, 210 - y) for x, y in (a, b, c)])

    def test_a_chain_grows_from_both_ends(self):
        path, = self.load(line((20, 0), (30, 5)), line((30, 5), (40, 0)), line((10, 5), (20, 0))).paths
        self.assertFalse(path.closed)
        self.assertEqual(sorted(x for x, _ in path.points), [10, 20, 30, 40])
        self.assertAlmostEqual(path.length_mm(), 3 * math.dist((20, 0), (30, 5)))

    def test_lines_of_other_colors_or_with_a_gap_stay_apart(self):
        self.assertEqual(len(self.load(line((0, 0), (9, 0)), line((9, 0), (9, 9), color=255)).paths), 2)
        self.assertEqual(len(self.load(line((0, 0), (9, 0)), line((9.01, 0), (9, 9))).paths), 2)

    def test_slivers_are_dropped(self):
        a, b, c = (10, 10), (50, 10), (30, 40)
        drawing = self.load(line(a, b), line(b, c), line(c, a), line(a, (10.0005, 10)))
        self.assertEqual([path.closed for path in drawing.paths], [True])

    def test_every_line_at_a_crossing_is_kept_once(self):
        drawing = self.load(*(line((50, 50), (50 + 10 * math.cos(i), 50 + 10 * math.sin(i))) for i in range(5)))
        self.assertAlmostEqual(sum(path.length_mm() for path in drawing.paths), 50)


class TestRefusals(GsdCase):
    def refused(self, pattern, *shapes, **options):
        with self.assertRaisesRegex(importer.ImportError_, pattern):
            self.load(*shapes, **options)

    def test_text_is_left_out_and_reported(self):
        drawing = self.load(text(), line((0, 0), (9, 9)))
        self.assertEqual(len(drawing.paths), 1)
        self.assertTrue(any("1 text object was left out" in warning for warning in drawing.warnings))
        self.refused("only text", text())

    def test_what_is_not_understood_is_refused_by_name(self):
        good = line((0, 0), (9, 9))
        self.refused("type 11", good, shape(11, ((0, 0), (9, 9))))
        self.refused("0x0455", good + record(0x0455, 3, 1))
        self.refused("polyline Cutline cannot read", polyline([(0, 0), (9, 9)], False, third=0.5))
        self.refused("curve Cutline cannot read", curve([(0, 0)] * 4, [0] * 4 + [1] * 4, degree=2))

    def test_damaged_drawings(self):
        good = line((0, 0), (9, 9))
        self.refused("not a Graphtec", data=b"GRAPHTEC but not a drawing")
        self.refused("lists 3 shapes but holds 1", good, count=3)
        self.refused("no corners", rounded(10, 20, 50, 100, 5, 10, corners=3), count=1)
        self.refused("outside its stored bounds", shape(0, ((0, 0), (9, 9)), *points((0, 0), (90, 9))))
        self.refused("knots", curve([(0, 0), (1, 1), (2, 2), (3, 3)], [0, 0, 0, 0, 1, 1, 1, 0.5]))
        self.refused("not a number", shape(0, ((0, 0), (9, 9)), *points((0, 0), (math.nan, 9))))
        self.refused("too large", shape(0, ((0, 0), (1e308, 9)), *points((-1e308, 0), (1e308, 9))))
        self.refused("too large", curve([(0, 0), (1e308, 1), (-1e308, 2), (3, 3)], [0] * 4 + [1] * 4))
        for tag in (0x0415, 0x0414):   # an arc's ratio and angle
            data = document(arc((50, 50), (9, 0), 0.5, 0, 1))
            number = struct.pack("<HBB", tag, 4, 1)
            self.refused("text in place of a number", data=data.replace(number, struct.pack("<HBB", tag, 5, 8)))
        self.refused("page size", good, page=(0.0, 210.0))
        self.refused("page size", good, page=(1e9, 210.0))
        self.refused("radius or angle", arc((9, 9), (0, 0), 1.0, 0, 1))
        self.refused("line color", line((0, 0), (9, 9), color=-1))
        self.refused("no lines to cut", count=0)

    def test_every_truncation_is_refused(self):
        whole = document(line((70, 0), (79, 9)), rounded(10, 20, 50, 100, 5, 10),
                         curve([(0, 0), (1, 5), (5, 5), (6, 0)], [0] * 4 + [1] * 4), count=3, tail=b"")
        self.assertEqual(len(self.load(data=whole).paths), 3)
        for length in range(0, len(whole) - 1, 7):
            with self.subTest(length=length), self.assertRaises(importer.ImportError_):
                self.load(data=whole[:length])

    def test_changed_bytes_never_raise_anything_else(self):
        whole = document(line((0, 0), (9, 9)), rounded(10, 20, 50, 100, 5, 10), arc((50, 50), (9, 0), 1.0, 0, 3),
                         curve([(0, 0), (1, 5), (5, 5), (6, 0)], [0] * 4 + [1] * 4), text(), count=5)
        outcomes = set()
        for at in range(0x80, len(whole), 3):
            for value in (0, 0x7F, 0xFF):
                try:
                    drawing = self.load(data=whole[:at] + bytes([value]) + whole[at + 1:])
                except importer.ImportError_:
                    outcomes.add("refused")
                else:
                    outcomes.add("read")
                    self.assertTrue(all(math.isfinite(v) for path in drawing.paths for p in path.points for v in p))
        self.assertEqual(outcomes, {"refused", "read"})

    def test_one_long_curve_stops_at_the_point_limit(self):
        control = [(index % 2 * 200, 0) for index in range(3000)]
        data = document(curve(control, [0] * 4 + list(range(1, 2997)) + [2997] * 4))
        with unittest.mock.patch.object(importer, "MAX_IMPORT_POINTS", 1000), \
                unittest.mock.patch.object(gsd, "_steps_for", wraps=gsd._steps_for) as spans, \
                self.assertRaisesRegex(importer.ImportError_, "points"):
            self.load(data=data)
        self.assertLess(spans.call_count, 20)    # refused while drawing, not after 2,997 spans

    def test_size_limits(self):
        old = gsd.MAX_BYTES, gsd.MAX_SHAPES
        try:
            gsd.MAX_SHAPES = 2
            self.refused("more than 2 shapes", *[line((0, 0), (9, 9))] * 3)
            gsd.MAX_BYTES = 200
            self.refused("size limit", line((0, 0), (9, 9)))
        finally:
            gsd.MAX_BYTES, gsd.MAX_SHAPES = old


if __name__ == "__main__":
    unittest.main()
