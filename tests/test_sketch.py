"""Sketch fills: the lines a design sends for one, and how it is saved."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import design_tiles, editor_model as em, importer, job, kerf, pattern_fill, presets, sketch, stipple, twomf, verify

BOX = em.Shape("Rectangle", 20, 20, 40, 30, stroke="#ff0000", sketch=(5, 0, False, True))


def ring(x, y, size):
    return ((x, y), (x + size, y), (x + size, y + size), (x, y + size))


class TestSketchLines(unittest.TestCase):
    def test_a_design_sends_the_lines_and_the_outline(self):
        paths = em.Project(216, 279, (BOX,)).artwork().paths
        lines = [path for path in paths if not path.closed]
        self.assertEqual((len(lines), len(paths) - len(lines)), (6, 1))
        self.assertEqual([round(path.points[0][1], 6) for path in lines], [22.5, 27.5, 32.5, 37.5, 42.5, 47.5])
        self.assertTrue(all(abs(path.length_mm() - 40) < 1e-9 for path in lines))
        # Send groups by line color and layer, so the lines go wherever their outline does.
        self.assertEqual({(path.stroke, path.layer) for path in paths}, {("#ff0000", ("Cut",))})

    def test_the_outline_is_left_out_when_asked(self):
        shape = replace(BOX, sketch=(5, 0, False, False))
        self.assertEqual([path.closed for path in em.artwork((shape,), 216, 279).paths], [False] * 6)
        layers = (em.Layer("Layer 1", cut_edge=True),)
        self.assertEqual([path.closed for path in em.artwork((shape,), 216, 279, layers=layers).paths], [False] * 6)
        self.assertEqual(sum(path.closed for path in em.artwork((BOX,), 216, 279, layers=layers).paths), 1)

    def test_crosshatch_lines_stay_out_of_a_hole(self):
        shape = replace(em.compound_shape((ring(10, 10, 40), ring(20, 20, 20))), sketch=(3, 30, True, True))
        lines = em.sketch_lines(shape)
        self.assertGreater(len(lines), 20)
        for path in lines:
            (x0, y0), (x1, y1) = path.points
            x, y = (x0 + x1) / 2, (y0 + y1) / 2
            self.assertTrue(10 < x < 50 and 10 < y < 50 and not (20 < x < 40 and 20 < y < 40), (x, y))

    def test_the_lines_follow_a_move_a_turn_and_a_resize(self):
        lines = em.sketch_lines(BOX)
        moved, = em.move((BOX,), (0,), 7, -3)
        with mock.patch.object(pattern_fill, "hatch_contours", side_effect=AssertionError("hatched again")):
            shifted = em.sketch_lines(moved)
        for before, after in zip(lines, shifted, strict=True):
            for (x0, y0), (x1, y1) in zip(before.points, after.points):
                self.assertAlmostEqual(x1 - x0, 7)
                self.assertAlmostEqual(y1 - y0, -3)
        self.assertEqual(len(em.sketch_lines(replace(BOX, height=60))), 12)
        self.assertEqual(len(em.sketch_lines(replace(BOX, rotation=90))), 8, "lines stay level as the box turns")

    def test_a_copied_cache_is_not_used_somewhere_else(self):
        lines = em.sketch_lines(BOX)
        moved = replace(BOX, x=100)
        moved.__dict__["_sketch_lines"] = BOX.__dict__["_sketch_lines"]
        self.assertAlmostEqual(em.sketch_lines(moved)[0].points[0][0], lines[0].points[0][0] + 80)

    def test_shapes_with_no_inside_take_no_sketch(self):
        line = em.Shape("Line", 10, 10, 20, 20)
        opened = em.Shape("Path", 10, 10, 20, 20, points=((0, 0), (1, 0), (1, 1)), closed=False)
        shapes = em.set_sketch((line, opened, replace(BOX, sketch=())), (0, 1, 2), sketch.DEFAULT)
        self.assertEqual([shape.sketch for shape in shapes], [(), (), sketch.DEFAULT])
        self.assertEqual(len(em.artwork((replace(opened, sketch=sketch.DEFAULT),), 216, 279).paths), 1)
        self.assertEqual(em.set_sketch(shapes, (0, 1, 2), ())[2].sketch, ())

    def test_path_operations_keep_the_sketch(self):
        other = em.Shape("Rectangle", 50, 30, 30, 30)
        (welded,), _selected = em.modify_selection((BOX, other), (0, 1), "Weld")
        self.assertEqual(welded.sketch, BOX.sketch)
        self.assertTrue(em.sketch_lines(welded))

    def test_detach_lines_gives_the_sketch_and_the_outline_an_object_each(self):
        shapes, made = em.detach_lines((replace(BOX, fill="#00ff00"),), (0,))
        self.assertEqual([(s.action, s.fill, s.sketch) for s in shapes],
                         [("None", "#00ff00", ()), ("Cut", "", (5, 0, False, False)), ("Cut", "", ())])
        self.assertEqual(made, (1, 2))
        before = em.artwork((replace(BOX, fill=""),), 216, 279).paths
        self.assertCountEqual([p.points for p in em.artwork(shapes, 216, 279).paths], [p.points for p in before])
        with self.assertRaises(ValueError):
            em.detach_lines((replace(BOX, sketch=(5, 0, False, False)),), (0,))


STAR = tuple((0.5 + r * math.sin(math.tau * i / 10), 0.5 - r * math.cos(math.tau * i / 10))
             for i in range(10) for r in ((0.5, 0.22)[i % 2],))


def turned(points, angle):
    s, c = math.sin(math.radians(angle)), math.cos(math.radians(angle))
    return [(x * c + y * s, y * c - x * s) for x, y in points]


class TestSketchPatterns(unittest.TestCase):
    def marks(self, kind, spacing=2, angle=0, **changes):
        return em.sketch_lines(replace(BOX, sketch=(kind, spacing, angle, True), **changes))

    def test_every_pattern_stays_inside_the_shape_and_out_of_its_holes(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline ed97093; it loops over the patterns there are,
        and the fork's three already stayed inside."""
        star = replace(BOX, kind="Path", points=STAR, width=60, height=60)
        holed = em.compound_shape((ring(10, 10, 50), ring(25, 25, 20)))
        for kind in sketch.PATTERNS:
            fill = sketch.make(kind, 2, 30, 20, 0.8, False)
            self.assertTrue(em.valid_sketch(fill))
            for shape in (star, holed):
                with self.subTest(kind=kind, shape=shape.kind):
                    found = em.sketch_lines(replace(shape, sketch=fill))
                    self.assertTrue(found)
                    middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for path in found
                               for a, b in zip(path.points, path.points[1:])]
                    rings = [path.points for path in shape.paths()]
                    for x, y in middles:
                        crossed = sum((a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
                                      for points in rings for a, b in zip(points, (*points[1:], points[0])))
                        self.assertTrue(crossed % 2, (x, y))

    def test_dashes_are_twice_the_spacing_and_leave_a_gap_of_one(self):
        rows = {}
        for path in self.marks("dashes"):
            rows.setdefault(round(path.points[0][1], 6), []).append(sorted(x for x, _ in path.points))
        self.assertEqual(len(rows), 15)
        first, second, *_ = (sorted(rows[y]) for y in sorted(rows))
        for row in (first, second):
            self.assertTrue(all(abs(b[0] - a[1] - 2) < 1e-9 for a, b in zip(row, row[1:])))
            self.assertTrue(all(abs(right - left - 4) < 1e-9 for left, right in row[1:-1]))
        self.assertAlmostEqual(second[1][0] - first[1][0], -3, msg="each row starts half a step along")

    def test_waves_are_one_line_a_row_as_high_as_half_the_spacing(self):
        for kind in ("waves", "zigzag"):
            for angle in (0, 90):
                with self.subTest(kind=kind, angle=angle):
                    found = [turned(path.points, angle) for path in self.marks(kind, 2, angle)]
                    self.assertEqual(len(found), 15 if angle == 0 else 20)
                    middles = sorted((min(y for _, y in line) + max(y for _, y in line)) / 2 for line in found)
                    self.assertTrue(all(abs(b - a - 2) < 0.05 for a, b in zip(middles, middles[1:])))
                    self.assertTrue(all(abs(max(y for _, y in line) - min(y for _, y in line) - 1) < 0.05
                                        for line in found))

    def test_concentric_lines_step_in_and_a_spiral_joins_them(self):
        rings = self.marks("concentric", 5)
        self.assertEqual([path.closed for path in rings], [True, True])
        self.assertEqual([round(min(x for x, _ in path.points)) for path in rings], [25, 30])
        spiral, = self.marks("spiral", 5)
        self.assertFalse(spiral.closed)
        self.assertGreater(spiral.length_mm(), sum(path.length_mm() for path in rings))

    def test_grid_dots_line_up_and_staggered_ones_alternate(self):
        for kind, places in (("grid", 1), ("staggered", 2)):
            with self.subTest(kind=kind):
                rows = {}
                for path in em.sketch_lines(replace(BOX, sketch=(kind, 25, 0.5, True))):
                    x, y = (sum(v) / len(path.points) for v in zip(*path.points))
                    rows.setdefault(round(y, 3), []).append(x)
                gap = stipple.spacing_mm(25, kind)
                self.assertEqual(len({round(min(row) % gap, 3) % round(gap, 3) for row in rows.values()}), places)
                self.assertAlmostEqual(sum(map(len, rows.values())), 300, delta=30)


class TestSketchJob(unittest.TestCase):
    def test_a_sketched_design_builds_a_job_that_passes_its_checks(self):
        shapes = (BOX, em.Shape("Ellipse", 90, 30, 40, 40, sketch=(2, 45, True, False)),
                  *(em.Shape("Ellipse", 10 + 28 * i, 100, 25, 25, sketch=sketch.make(kind, 2, 30, 20, 0.8, i % 2 == 0))
                    for i, kind in enumerate((*sketch.NAMED, "grid", "staggered"))))
        drawing = em.Project(215.9, 279.4, shapes).artwork()
        built = job.build(imported=drawing, use_document_page=True, registration=False, preset_name="Plain paper test")
        self.assertEqual(built.blocked, [])
        self.assertEqual(len(verify.decode(built.stream).path_bboxes()), len(drawing.paths))

    def test_a_package_opened_in_send_carries_the_lines(self):
        project = em.Project(215.9, 279.4, (BOX,))
        with TemporaryDirectory() as folder:
            path = Path(folder, "sketch.2mf")
            twomf.write(path, None, (presets.get("Plain paper test"),), "Plain paper test", project)
            self.assertEqual(importer.load(path).paths, project.artwork().paths)

    def test_tiled_cut_files_carry_the_fills_once(self):
        shapes = (em.Shape("Rectangle", 20, 20, 300, 200, sketch=(10, 45, False, True)),
                  em.Shape("Ellipse", 40, 40, 50, 50, sketch=("stipple", 10, 1, True)))
        project = em.Project(400, 300, shapes)
        plan = design_tiles.plan(project, design_tiles.Options(215.9, 279.4, overlap=0, registration=False))
        self.assertGreater(len(plan.sheets), 1)
        sent = sum(path.length_mm() for sheet in plan.sheets
                   for path in design_tiles.sheet_project(plan, sheet).artwork().paths)
        self.assertAlmostEqual(sent, sum(path.length_mm() for path in project.artwork().paths), delta=1)

    def test_a_kerf_moves_the_outline_and_not_the_lines(self):
        paths = em.artwork((BOX,), 216, 279).paths
        moved, _origins, objects = kerf.compensate_paths(paths, kerf.Setting(0.5))
        self.assertEqual(objects, 1)
        self.assertEqual([path for path in moved if not path.closed], [path for path in paths if not path.closed])
        self.assertNotEqual([path for path in moved if path.closed], [path for path in paths if path.closed])


class TestSketchFiles(unittest.TestCase):
    def test_a_sketch_is_saved_and_opened(self):
        project = em.Project(216, 279, (replace(BOX, sketch=(1.25, -30, True, False)),))
        self.assertEqual(em.project_document(project)["version"], 15)
        with TemporaryDirectory() as folder:
            path = Path(folder, "sketch.scc-template")
            em.save_project(path, project)
            self.assertEqual(em.load_project(path), project)

    def test_the_newer_patterns_need_version_21(self):
        for fill in (("waves", 2, 30, True), ("spiral", 1.5, 0, False), ("grid", 20, 0.8, True)):
            with self.subTest(fill=fill):
                project = em.Project(216, 279, (replace(BOX, sketch=fill),))
                document = json.loads(json.dumps(em.project_document(project)))
                self.assertEqual(document["version"], 21)
                self.assertEqual(em.project_from_document(document), project)
                with self.assertRaises(ValueError):
                    em.project_from_document(dict(document, version=20))

    def test_a_design_without_one_keeps_its_version(self):
        document = em.project_document(em.Project(216, 279, (replace(BOX, sketch=()),)))
        self.assertEqual(document["version"], 2)
        self.assertNotIn("sketch", document["objects"][0])

    def test_a_bad_sketch_is_refused_on_open(self):
        document = json.loads(json.dumps(em.project_document(em.Project(216, 279, (BOX,)))))
        em.project_from_document(document)
        for bad in ([0, 0, False, True], [5, 400, False, True], [5, 0, 1, True], [5, 0, False], "5", ["waves", 0, 0, True], ["loops", 5, 0, True],
                    ["dashes", 5, 0, 1], ["grid", 400, 5, True], [math.nan, 0, True, True]):
            document["objects"][0]["sketch"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                em.project_from_document(document)
        document["objects"][0]["sketch"] = [5, 0, False, True]
        with self.assertRaises(ValueError):
            em.project_from_document(dict(document, version=14))


if __name__ == "__main__":
    unittest.main()
