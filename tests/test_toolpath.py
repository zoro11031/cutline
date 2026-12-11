import math
import random
import tempfile
import unittest
from unittest import mock

from cutline import graphtec, importer, job, template, toolpath, verify

SQUARE = template.CutPath(((20, 20), (30, 20), (30, 30), (20, 30)), closed=True)
LINE = template.CutPath(((50, 25), (65, 26), (55, 31)), closed=False)


class TestToolpathSchedule(unittest.TestCase):
    def test_seam_overlap_follows_both_sides_of_the_original_contour(self):
        settings = graphtec.CutSettings(overcut_mm=2, software_overcut=False)
        (source, points), = toolpath.schedule([SQUARE], settings)
        self.assertEqual(source, 0)
        self.assertEqual(points, ((20, 22), *SQUARE.points, (20, 20), (22, 20)))
        self.assertAlmostEqual(sum(math.dist(a, b) for a, b in zip(points, points[1:])), 44)

    def test_software_overcut_extends_each_closed_contour_as_studio_does(self):
        # Studio 5.0.556.1 capture: M400,418 BE(0,+2) square BE(-2,0), in (y, x) plotter units of 0.05 mm.
        settings = graphtec.CutSettings(software_overcut=True)
        (_, points), (_, line) = toolpath.schedule([SQUARE, LINE], settings)
        self.assertEqual(points[1:-1], SQUARE.points + (SQUARE.points[0],))
        self.assertAlmostEqual(points[0][0], 19.9)
        self.assertEqual(points[0][1], 20)
        self.assertEqual(points[-1][0], 20)
        self.assertAlmostEqual(points[-1][1], 19.9)
        self.assertEqual(line, LINE.points)
        self.assertTrue(settings.custom_toolpath)
        self.assertTrue(graphtec.CutSettings().software_overcut)

    def test_large_overcut_stops_after_one_lap_and_ignores_open_paths(self):
        settings = graphtec.CutSettings(overcut_mm=1000, software_overcut=False)
        (_, points), (_, line) = toolpath.schedule([SQUARE, LINE], settings)
        self.assertEqual(len(points), 13)
        self.assertEqual(points[::4], ((20, 20),) * 4)
        self.assertEqual(line, LINE.points)

    def test_path_order_groups_closed_and_open_passes_in_place(self):
        settings = graphtec.CutSettings(passes=2, pass_order="path", software_overcut=False)
        paths = toolpath.schedule([SQUARE, LINE], settings)
        self.assertEqual([index for index, _ in paths], [0, 1, 1])
        self.assertEqual(paths[0][1], SQUARE.points + SQUARE.points + (SQUARE.points[0],))
        self.assertEqual(paths[1][1], LINE.points)
        self.assertEqual(paths[2][1], LINE.points)

    def test_reverse_pass_can_continue_open_path_without_a_lift(self):
        settings = graphtec.CutSettings(passes=2, pass_order="path", alternate_direction=True)
        (_, points), = toolpath.schedule([LINE], settings)
        self.assertEqual(points, LINE.points + tuple(reversed(LINE.points[:-1])))

    def test_sheet_order_reverses_every_other_pass_at_the_authored_entry(self):
        settings = graphtec.CutSettings(passes=2, alternate_direction=True, software_overcut=False)
        paths = toolpath.schedule([SQUARE, LINE], settings)
        self.assertEqual([index for index, _ in paths], [0, 1, 0, 1])
        self.assertEqual(paths[2][1], ((20, 20), (20, 30), (30, 30), (30, 20), (20, 20)))
        self.assertEqual(paths[3][1], tuple(reversed(LINE.points)))

    def test_nearest_uses_current_endpoint_without_reversing_the_path(self):
        near = template.CutPath(((21, 20), (49, 25)), closed=False)
        settings = graphtec.CutSettings(path_order="nearest")
        paths = toolpath.schedule([SQUARE, LINE, near], settings, start=(21, 21))
        self.assertEqual([index for index, _ in paths], [2, 1, 0])
        self.assertEqual(paths[0][1], near.points)
        self.assertEqual(paths[1][1], LINE.points)

    def test_schedule_is_validated_and_geometric_changes_are_detected(self):
        checked = job.build(offset_mm=(0.15, -0.2), passes=2,
                            blade_options=dict(overcut_mm=0.5, alternate_direction=True,
                                               pass_order="path", path_order="nearest"))
        self.assertFalse(checked.blocked)
        self.assertEqual(len(verify.decode(checked.stream).paths), len(checked.paths))
        self.assertTrue(any(row.label == "scheduled path geometry" for row in checked.rows))
        corrupted = verify._corrupt_imported_vertex(checked.stream)
        ok, rows = verify.expectations_met(
            corrupted, checked.grid, checked.marks, checked.settings, checked.device,
            mode=checked.mode, offset_mm=checked.offset_mm, source_paths=checked.paths)
        self.assertFalse(ok)
        self.assertIn("scheduled path geometry", {row.label for row in rows if not row.ok})

    def test_invalid_overcut_is_refused(self):
        for invalid in (-1, float("nan"), float("inf")):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "Overcut"):
                job.build(blade_options={"overcut_mm": invalid})


class TestStudioSorting(unittest.TestCase):
    def test_interior_sort_understands_open_lines_and_concave_boundaries(self):
        outer = template.CutPath(((10, 10), (70, 10), (70, 70), (50, 70),
                                  (50, 30), (30, 30), (30, 70), (10, 70)), True)
        crossing = template.CutPath(((20, 55), (60, 55)), False)
        inside = template.CutPath(((14, 21), (25, 21)), False)
        settings = graphtec.CutSettings(interior_first=True)
        self.assertEqual([i for i, _ in toolpath.schedule([outer, crossing, inside], settings)],
                         [2, 0, 1])
        self.assertEqual([i for i, _ in toolpath.schedule([outer, crossing, inside],
                                                        graphtec.CutSettings())], [0, 1, 2])

    def test_roller_sort_orders_entries_along_feed_axis_then_across(self):
        paths = [template.CutPath(((x, y), (x + 5, y)), False)
                 for x, y in ((10, 40), (20, 20), (10, 20), (10, 60))]
        settings = graphtec.CutSettings(path_order="rollers")
        self.assertEqual([i for i, _ in toolpath.schedule(paths, settings, start=(10, 40))],
                         [2, 1, 0, 3])

    def test_delicate_media_alternates_winding_and_keeps_contour_starts(self):
        paths = [template.CutPath(tuple((x + offset, y) for x, y in SQUARE.points), True)
                 for offset in (0, 20, 40)]
        scheduled = toolpath.schedule(paths, graphtec.CutSettings(delicate_media=True, software_overcut=False))
        self.assertEqual([points[0] for _, points in scheduled], [p.points[0] for p in paths])
        self.assertEqual([points[1] for _, points in scheduled],
                         [paths[0].points[1], paths[1].points[-1], paths[2].points[1]])


class TestWeedSettings(unittest.TestCase):
    def artwork(self):
        moved = template.CutPath(tuple((x + 40, y + 50) for x, y in SQUARE.points), True)
        return importer.Imported((SQUARE, moved), 279.4, 215.9, "test", "mm",
                                 page_size_mm=(279.4, 215.9))

    def test_border_and_dividers_go_after_the_art_without_entering_its_bounds(self):
        checked = job.build(imported=self.artwork(), registration=False, offset_mm=(0, 0),
                            weed_border_mm=3, weed_lines="grid",
                            blade_options={"path_order": "rollers"})
        self.assertEqual(checked.blocked, [])
        self.assertEqual([p.label for p in checked.paths[-3:]], ["Weed line", "Weed line", "Weed border"])
        # Software Overcut (on by default) adds 0.1 mm leads to the closed border; take them off to compare.
        actual = verify.decode(checked.stream).trimmed().paths
        self.assertEqual(actual[2], [(17, 50), (73, 50)])
        self.assertEqual(actual[3], [(45, 17), (45, 83)])
        self.assertEqual(actual[4], [(17, 17), (73, 17), (73, 83), (17, 83), (17, 17)])

    def test_weed_geometry_survives_svg_and_dxf_exports(self):
        checked = job.build(imported=self.artwork(), registration=False, offset_mm=(0, 0),
                            weed_border_mm=3, weed_lines="grid")
        with tempfile.TemporaryDirectory() as folder:
            exports = job.write_templates(checked, "weed", folder, proof=False)
            for kind in ("svg", "dxf"):
                with self.subTest(kind=kind):
                    restored = importer.load(exports[kind])
                    self.assertEqual(len(restored.paths), len(checked.paths))
                    self.assertEqual(restored.bounds, (17, 17, 73, 83))

    def test_out_of_bounds_weed_border_is_refused(self):
        checked = job.build(imported=self.artwork(), registration=False, offset_mm=(0, 0),
                            weed_border_mm=25)
        self.assertTrue(any("cuts inside the sheet" in error for error in checked.blocked))

    def test_weed_lines_require_a_border(self):
        with self.assertRaisesRegex(ValueError, "positive Weed Border padding"):
            job.build(imported=self.artwork(), weed_lines="horizontal")


# cutline.toolpath._interior_depths and its helpers as they were before the edge
# grid (fork main 06115c3), kept here as the reference the fast version must
# match answer for answer.
def _ref_orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _ref_touches(a, b, p):
    return (abs(_ref_orient(a, b, p)) <= 1e-9
            and all(min(x, y) - 1e-9 <= z <= max(x, y) + 1e-9
                    for x, y, z in zip(a, b, p)))


def _ref_intersects(a, b, c, d):
    return ((_ref_orient(a, b, c) * _ref_orient(a, b, d) < 0
             and _ref_orient(c, d, a) * _ref_orient(c, d, b) < 0)
            or _ref_touches(a, b, c) or _ref_touches(a, b, d)
            or _ref_touches(c, d, a) or _ref_touches(c, d, b))


def _ref_edges(points, closed):
    next_vertices = points[1:] + (points[:1] if closed else ())
    return tuple(zip(points, next_vertices))


def _ref_inside(point, edges):
    x, y = point
    return sum((a[1] > y) != (b[1] > y)
               and x < a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1])
               for a, b in edges) % 2 == 1


def _ref_interior_depths(contours):
    prepared = []
    for i, points, closed in contours:
        xs, ys = zip(*points)
        prepared.append((i, points, closed, (min(xs), min(ys), max(xs), max(ys)),
                         _ref_edges(points, closed)))
    depths = {}
    for i, points, _closed, (x, y, x2, y2), edges in prepared:
        depths[i] = sum(
            closed and j != i and a < x <= x2 < c and b < y <= y2 < d
            and _ref_inside(points[0], border)
            and not any(_ref_intersects(*left, *right) for left in edges for right in border)
            for j, _, closed, (a, b, c, d), border in prepared)
    return depths


def _ref_candidates(contours):
    """Pairs that nest by bounds and start inside: the ones the edge test decides."""
    boxes = {i: (min(p[0] for p in pts), min(p[1] for p in pts),
                 max(p[0] for p in pts), max(p[1] for p in pts)) for i, pts, _ in contours}
    return sum(closed and j != i and a < boxes[i][0] <= boxes[i][2] < c
               and b < boxes[i][1] <= boxes[i][3] < d
               and _ref_inside(points[0], _ref_edges(border, True))
               for i, points, _ in contours
               for j, border, closed in contours
               for a, b, c, d in (boxes[j],))


def _polygon(rng, cx, cy, radius, count, jitter=0.0):
    turn = rng.uniform(0, 2 * math.pi)
    return tuple((cx + radius * (1 + rng.uniform(-jitter, jitter)) * math.cos(turn + 2 * math.pi * k / count),
                  cy + radius * (1 + rng.uniform(-jitter, jitter)) * math.sin(turn + 2 * math.pi * k / count))
                 for k in range(count))


# The notch border of the tolerance cases: its edge (1, 0)-(0, 0) gives
# _orient(edge, (x, y)) == -y exactly, so a point 1e-9 below it lands exactly on
# _touches' tolerance.
_NOTCH = ((-10, -10), (10, -10), (10, 10), (1, 10), (1, 0), (0, 0), (0, 10), (-10, 10))


def _tolerance_scenes():
    """(contours, depth of contour 1) worked out by hand from _touches' 1e-9 bounds."""
    below = -1e-9
    beyond = 1 + 1e-9        # the float _touches computes for max(1, 0) + 1e-9
    scenes = []
    for y, depth in ((below, 0), (math.nextafter(below, -math.inf), 1)):
        scenes.append(((0.5, y), (3, -5), (-2, -5), True, depth))      # a vertex under the notch edge
        scenes.append(((-0.5, y), (0.5, y), None, False, depth))        # an open line under a border corner
    for x, depth in ((beyond, 0), (math.nextafter(beyond, math.inf), 1)):
        scenes.append(((x, 0.0), (5, -5), (2, -5), True, depth))        # a vertex just past the edge's end
    return [([(0, _NOTCH, True), (1, tuple(p for p in (a, b, c) if p is not None), closed)], depth)
            for a, b, c, closed, depth in scenes]


# Edges a-b and c-d in order along one line, a quarter of their span apart,
# where rounding in _orient makes _ref_intersects(a, b, c, d) report a
# crossing. Found by a seeded search (random.Random(1797)) over points
# placed along random lines.
_ROUNDING_CROSSINGS = (
    ((-17.466745003083773, 124.88517278872766), (29.050435680929688, 99.34364291908071),
     (114.11008305436437, 52.63931793326188), (149.03532880701425, 33.46265686999508)),
    ((75.32160506705881, 34.6580010558767), (28.710716601702632, 95.01501803895566),
     (-8.97414499997975, 143.81361224271757), (-28.948022346535517, 169.67803349527628)),
    ((41.453014379061834, 139.42676055300433), (29.595420998491246, 85.05553946808821),
     (13.253099999217637, 10.12027060078831), (1.5340654265736298, -43.61560979253495)),
    ((35.9658064100122, 14.341441381714795), (15.223258136126482, 46.39367741623713),
     (-4.015239883530441, 76.12179333206521), (-22.377299425554625, 104.49560057839443)),
)


# The same, with a-b and c-d in neighboring direction buckets of _EdgeIndex:
# found by a search for rounding crossings whose direction lies on a boundary.
_STRADDLING_CROSSINGS = (
    ((-1361.49743030034, -407.9747852482304), (-695.3545438252145, -948.3839318664462),
     (-633.6049407467203, -998.478365029636), (-302.3801929943612, -1267.1848046027471)),
    ((-80.06563348346657, 40.0319978760738), (-45.85835537892003, -0.07771936341005414),
     (-11.503922957166584, -40.35998228266707), (21.963183911596623, -79.60181231740654)),
    ((-276.2467253536944, -1047.7806528914819), (-149.19022497054982, -943.9635200275848),
     (271.32647445174206, -600.3617529101024), (841.0620341130846, -134.8341166515562)),
)


def _noise_scenes(crossings=_ROUNDING_CROSSINGS):
    """A triangle on edge a-b inside a border with edge c-d, for each rounding crossing.

    Nothing touches the triangle, yet the old test calls it separate. The
    border is built around the two edges in the line's frame, its other sides
    cut into many edges so a spatial index has small cells and the two edges
    land in different ones.
    """
    scenes = []
    for a, b, c, d in crossings:
        length = math.dist(a, d)
        dx, dy = (d[0] - a[0]) / length, (d[1] - a[1]) / length
        ts = [(p[0] - a[0]) * dx + (p[1] - a[1]) * dy for p in (a, b, c, d)]
        span = ts[3] - ts[0]

        def at(t, n):
            return (a[0] + t * dx - n * dy, a[1] + t * dy + n * dx)
        triangle = (a, b, at((ts[0] + ts[1]) / 2, -(ts[1] - ts[0]) / 2))
        corners = [(ts[3], -span), (ts[0] - span / 2, -span), (ts[0] - span / 2, span),
                   ((ts[1] + ts[2]) / 2, span)]
        border = [c, d]
        for (t, n), (t2, n2) in zip([(ts[3], 0)] + corners, corners + [(ts[2], 0)]):
            border.extend(at(t + (t2 - t) * k / 200, n + (n2 - n) * k / 200) for k in range(1, 201))
        border.pop()            # that last point is c again
        scenes.append([(0, tuple(border), True), (1, triangle, True)])
    return scenes


def _boundary(grid, axis, low, high):
    """A cell boundary of grid between low and high."""
    k = math.ceil((low - grid.origin[axis]) / grid.size)
    edge = grid.origin[axis] + k * grid.size
    assert low < edge < high, (low, edge, high)
    return edge


def _random_scene(rng):
    kind = rng.choice(("nested", "deep", "siblings", "point", "edge", "cross", "open", "ints"))
    cx, cy = rng.uniform(40, 200), rng.uniform(40, 150)
    if kind == "nested":
        return [(0, _polygon(rng, cx, cy, 30, rng.randint(3, 60), 0.2), True),
                (1, _polygon(rng, cx, cy, rng.uniform(5, 20), rng.randint(3, 60), 0.2), True)]
    if kind == "deep":
        return [(k, _polygon(rng, cx, cy, 35 - 6 * k, rng.randint(3, 40), 0.05), True)
                for k in range(rng.randint(2, 6))]
    if kind == "siblings":
        scene = [(0, _polygon(rng, cx, cy, 35, rng.randint(4, 40)), True)]
        for k in range(1, rng.randint(2, 6)):
            scene.append((k, _polygon(rng, cx + rng.uniform(-15, 15), cy + rng.uniform(-15, 15),
                                      rng.uniform(1, 8), rng.randint(3, 12)), True))
        return scene
    if kind == "point":           # an inner vertex placed on a border edge
        outer = _polygon(rng, cx, cy, 30, rng.randint(3, 20))
        k = rng.randrange(len(outer))
        a, b = outer[k], outer[(k + 1) % len(outer)]
        f = rng.choice((0.5, 0.25, rng.random()))
        on = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        inner = (on, (cx + rng.uniform(-3, 3), cy + 5), (cx - 5, cy - 5))
        return [(0, outer, True), (1, inner, True)]
    if kind == "edge":            # an inner square sharing the line of the notch edge
        s = rng.choice((1, 2.5, 0.1))
        lift = rng.choice((0, 1e-9, -1e-9, 2e-9, 1e-12))
        border = tuple((cx + s * x, cy + s * y) for x, y in _NOTCH)
        inner = tuple((cx + s * x, cy + s * y + lift)
                      for x, y in ((rng.uniform(-0.5, 0.2), 0), (rng.uniform(0.8, 1.5), 0),
                                   (1.2, -3), (-0.4, -3)))
        return [(0, border, True), (1, inner, True)]
    if kind == "cross":           # a square poking out of a diamond, bounds still nested
        r = rng.uniform(20, 30)
        diamond = ((cx + r, cy), (cx, cy + r), (cx - r, cy), (cx, cy - r))
        h = rng.uniform(0.4, 0.6) * r
        square = ((cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h))
        return [(0, diamond, True), (1, square, True), (2, _polygon(rng, cx, cy, 3, 8), True)]
    if kind == "open":
        border = _polygon(rng, cx, cy, 30, rng.randint(3, 30))
        lines = [(k, tuple((cx + rng.uniform(-25, 25), cy + rng.uniform(-25, 25))
                           for _ in range(rng.randint(1, 5))), False) for k in range(1, 4)]
        return [(0, border, rng.random() < 0.8)] + lines
    x, y = int(cx), int(cy)       # ints, duplicate vertices and a one-point path
    return [(0, ((x, y), (x + 40, y), (x + 40, y), (x + 40, y + 40), (x, y + 40)), True),
            (1, ((x + 10, y + 10), (x + 20, y + 10), (x + 20, y + 20)), True),
            (2, ((x + 25, y + 25),), rng.random() < 0.5),
            (3, ((x + 40, y + 20), (x + 30, y + 30), (x + 30, y + 30)), True)]


def _scaled(scene, scale, shift):
    return [(i, tuple((x * scale + shift, y * scale + shift) for x, y in points), closed)
            for i, points, closed in scene]


def _generated_scenes():
    rng = random.Random(20261209)
    scenes = [_random_scene(rng) for _ in range(150)]
    for scale, shift in ((1e-6, 0), (1e-9, 0), (1e6, 0), (1e3, 1e9), (1e-120, 0), (1e120, 0),
                         (1e-160, 0), (1e155, 0)):
        scenes.extend(_scaled(_random_scene(rng), scale, shift) for _ in range(8))
    return scenes


class TestInteriorSortMatchesReference(unittest.TestCase):
    SETTINGS = (graphtec.CutSettings(interior_first=True),
                graphtec.CutSettings(interior_first=True, path_order="nearest"),
                graphtec.CutSettings(interior_first=True, path_order="rollers"),
                graphtec.CutSettings(delicate_media=True, passes=2))

    def assert_matches(self, scene):
        expected = _ref_interior_depths(scene)
        self.assertEqual(toolpath._interior_depths(scene), expected)

        def reference(contours):    # the old depths, worked out once per scene
            self.assertEqual(contours, scene)
            return dict(expected)
        paths = [template.CutPath(points, closed) for _, points, closed in scene]
        for settings in self.SETTINGS:
            fast = toolpath.schedule(paths, settings, start=(3, 4))
            with mock.patch.object(toolpath, "_interior_depths", reference):
                slow = toolpath.schedule(paths, settings, start=(3, 4))
            self.assertEqual(fast, slow)

    def test_generated_contours_get_the_same_depths_and_order(self):
        """PASSES ON BASE: the base is the reference. It pins the old depths and order,
        and fails when the edge grid stops offering the edges of a shared cell."""
        scenes = _generated_scenes()
        nested = separate = 0
        for n, scene in enumerate(scenes):
            with self.subTest(scene=n):
                self.assert_matches(scene)
            depths = _ref_interior_depths(scene)
            nested += any(depths.values())
            separate += _ref_candidates(scene) - sum(depths.values())
        # Both answers occur, so a match is not agreement on one constant.
        self.assertGreater(nested, 60)
        self.assertGreater(separate, 20)

    def test_contours_exactly_on_the_touch_tolerance(self):
        """PASSES ON BASE: the base is the reference. It pins the old answers at 1e-9,
        and fails when the edge grid stops offering the edges of a shared cell."""
        for n, (scene, depth) in enumerate(_tolerance_scenes()):
            for scale in (1, 1e-3):
                with self.subTest(scene=n, scale=scale):
                    scene = _scaled(scene, scale, 0) if scale != 1 else scene
                    self.assert_matches(scene)
                    if scale == 1:
                        self.assertEqual(toolpath._interior_depths(scene)[1], depth)

    def test_rounding_crossings_far_along_a_shared_line_are_kept(self):
        """PASSES ON BASE: the base is the reference. It pins the old rounding crossings,
        and fails when the edge grid stops offering edges that lie on one line."""
        for n, scene in enumerate(_noise_scenes()):
            with self.subTest(scene=n):
                a, b, c, d = _ROUNDING_CROSSINGS[n]
                self.assertTrue(_ref_intersects(a, b, c, d))
                self.assertGreater(math.dist(b, c), math.dist(a, d) / 4)
                self.assertEqual(_ref_candidates(scene), 1)
                self.assertEqual(_ref_interior_depths(scene)[1], 0)
                self.assert_matches(scene)

    def test_rounding_crossings_across_a_direction_bucket_boundary(self):
        for n, scene in enumerate(_noise_scenes(_STRADDLING_CROSSINGS)):
            with self.subTest(scene=n):
                a, b, c, d = _STRADDLING_CROSSINGS[n]
                grid = toolpath._EdgeIndex([(0, toolpath._edges(scene[0][1], True))])
                self.assertNotEqual(grid._line(a, b)[0], grid._line(c, d)[0])
                self.assertTrue(_ref_intersects(a, b, c, d))
                self.assertEqual(_ref_candidates(scene), 1)
                self.assertEqual(_ref_interior_depths(scene)[1], 0)
                self.assert_matches(scene)

    def test_touches_across_a_cell_boundary(self):
        # The grid depends only on the borders' bounds and edge count, so a notch
        # corner can be moved just short of a cell boundary without moving the
        # grid, and a path vertex put just past it, inside _touches' 1e-9.
        for scale in (1, 1e-5):
            def notch(x=60, y=50, half=10):
                return tuple((px * scale, py * scale) for px, py in
                             ((0, 0), (100, 0), (100, 100), (x, 100), (x, y),
                              (x - 2 * half, y), (x - 2 * half, 100), (0, 100)))
            grid = toolpath._EdgeIndex([(0, toolpath._edges(notch(), True))])
            x = _boundary(grid, 0, 45 * scale, 90 * scale) - 0.5e-9
            border = notch(x / scale)
            tip = (x + 1e-9, 50 * scale)          # the float _touches compares with
            inner = (tip, (x + 5 * scale, 45 * scale), (x + 2 * scale, 45 * scale))
            scenes = [[(0, border, True), (1, inner, True)]]
            if scale == 1:      # 1e-9 below a notch edge 1 long: _orient is 0.9e-9
                y = _boundary(grid, 1, 10, 90) + 0.45e-9
                border = notch(50.5, y, 0.5)
                inner = ((50, y - 0.9e-9), (55, y - 5), (45, y - 5))
                scenes.append([(0, border, True), (1, inner, True)])
            for n, scene in enumerate(scenes):
                with self.subTest(scale=scale, scene=n):
                    self.assertEqual(_ref_candidates(scene), 1)
                    self.assertEqual(_ref_interior_depths(scene)[1], 0)
                    self.assert_matches(scene)

    def test_equal_int_and_float_contours_are_each_worked_out(self):
        """PASSES ON BASE: the base is the reference. It works every call out, and this
        fails when the kept answer is reused for int coordinates."""
        # Ints multiply exactly and floats round, so equal values need not get
        # equal answers: the kept answer is only for float coordinates.
        square = ((0, 0), (40, 0), (40, 40), (0, 40))
        triangle = ((1, 10), (10, 10), (10, 20))
        ints = [(0, square, True), (1, triangle, True)]
        floats = [(i, tuple((float(x), float(y)) for x, y in points), closed)
                  for i, points, closed in ints]
        self.assertEqual(ints, floats)
        with mock.patch.object(toolpath, "_intersects", wraps=toolpath._intersects) as tested:
            self.assertEqual(toolpath._interior_depths(ints), {0: 0, 1: 1})
            self.assertGreater(tested.call_count, 0)
            tested.reset_mock()
            self.assertEqual(toolpath._interior_depths(floats), {0: 0, 1: 1})
            self.assertGreater(tested.call_count, 0)
            tested.reset_mock()     # the floats' answer is kept now, and the ints equal them
            self.assertEqual(toolpath._interior_depths(ints), {0: 0, 1: 1})
            self.assertGreater(tested.call_count, 0)

    def test_points_moved_in_place_are_worked_out_again(self):
        """PASSES ON BASE: the base is the reference. It works every call out, and this
        fails when the kept answer is reused for points held in lists."""
        border = (0, tuple([float(x), float(y)] for x, y in ((0, 0), (40, 0), (40, 40), (0, 40))), True)
        inner = (1, ([10.0, 10.0], [20.0, 10.0], [20.0, 20.0]), True)
        self.assertEqual(toolpath._interior_depths([border, inner]), {0: 0, 1: 1})
        inner[1][0][0] = 50.0       # the path now reaches outside the square
        self.assertEqual(toolpath._interior_depths([border, inner]),
                         _ref_interior_depths([border, inner]))
        self.assertEqual(_ref_interior_depths([border, inner]), {0: 0, 1: 0})


class TestInteriorSortSpeed(unittest.TestCase):
    def test_a_long_edge_beside_a_comb_meets_each_border_edge_once(self):
        # 400 slanted teeth and a thin path lying along one of them: the path's
        # long edges share many cells with each tooth they pass.
        step = 0.5
        comb = [(0.0, 0.0)]
        for k in range(400):
            comb += [(step * (k + 0.5) + 50, 50.0), (step * (k + 1), 0.0)]
        comb += [(300.0, 100.0), (100.0, 100.0)]
        path = ((100.9975, 1.0), (101.0025, 1.0), (180.2, 80.0), (179.8, 80.0))
        contours = [(0, tuple(comb), True), (1, path, True)]
        self.assertEqual(_ref_interior_depths(contours), {0: 0, 1: 1})
        with mock.patch.object(toolpath, "_intersects", wraps=toolpath._intersects) as tested:
            self.assertEqual(toolpath._interior_depths(contours), {0: 0, 1: 1})
        # Every edge against every edge is 4 * 803 tests; nothing touches, so none ends early.
        self.assertLess(tested.call_count, len(path) * len(comb))

    def test_two_800_point_rings_test_few_edge_pairs(self):
        def ring(radius):
            return tuple((100 + radius * math.cos(2 * math.pi * k / 800),
                          100 + radius * math.sin(2 * math.pi * k / 800)) for k in range(800))
        contours = [(0, ring(60), True), (1, ring(45), True)]
        with mock.patch.object(toolpath, "_intersects", wraps=toolpath._intersects) as tested:
            self.assertEqual(toolpath._interior_depths(contours), {0: 0, 1: 1})
        # Every edge against every edge was 800 * 800 = 640000 tests per build.
        self.assertLess(tested.call_count, 2000)
        # The verification probes schedule the same contours again.
        again = [(i, tuple((x + 0.0, y + 0.0) for x, y in points), closed)
                 for i, points, closed in contours]
        with mock.patch.object(toolpath, "_edges", wraps=toolpath._edges) as prepared:
            self.assertEqual(toolpath._interior_depths(again), {0: 0, 1: 1})
        self.assertEqual(prepared.call_count, 0)
