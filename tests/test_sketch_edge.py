"""Sketch and stipple edges: what a design sends for one in place of the outline, and how it is saved."""

from dataclasses import replace
import json
import math
import unittest

from cutline import design_tiles, editor_model as em, job, sketch_edge, studio3_export, verify

BOX = em.Shape("Rectangle", 20, 20, 40, 30, stroke="#ff0000", edge=("sketch", 3, 0.5))
STAR = tuple((0.5 + r * math.sin(math.tau * i / 10), 0.5 - r * math.cos(math.tau * i / 10))
             for i in range(10) for r in ((0.5, 0.22)[i % 2],))


def middle(path):
    return tuple(sum(values) / len(values) for values in zip(*path.points))


def off_box(x, y):
    """How far a point is from the outline of BOX."""
    dx, dy = max(20 - x, x - 60), max(20 - y, y - 50)
    return math.hypot(max(dx, 0), max(dy, 0)) if max(dx, dy) > 0 else -max(dx, dy)


class TestSketchEdges(unittest.TestCase):
    def test_strokes_replace_the_outline_and_stay_near_it(self):
        paths = em.Project(216, 279, (BOX,)).artwork().paths
        self.assertEqual([path.closed for path in paths], [True] * 3)
        self.assertEqual(len({path.points for path in paths}), 3, "no two strokes are the same")
        self.assertEqual({(path.stroke, path.layer, path.kerf) for path in paths}, {("#ff0000", ("Cut",), False)})
        far = max(off_box(x, y) for path in paths for x, y in path.points)
        self.assertTrue(0.2 < far <= 0.5 + 1e-9, far)

    def test_an_open_line_keeps_its_ends_open(self):
        line = em.Shape("Line", 10, 10, 50, 0, edge=("sketch", 2, 0.3))
        paths = em.artwork((line,), 216, 279).paths
        self.assertEqual([path.closed for path in paths], [False, False])
        for path in paths:
            self.assertAlmostEqual(path.points[0][0], 10, delta=0.3)
            self.assertAlmostEqual(path.points[-1][0], 60, delta=0.3)

    def test_dots_are_evenly_spaced_on_the_outline(self):
        dots = em.sketch_lines(replace(BOX, edge=("dots", 2, 0.8)))
        self.assertEqual(len(dots), 70)
        self.assertTrue(all(abs(off_box(*middle(path))) < 1e-6 for path in dots))
        ends = em.sketch_lines(em.Shape("Line", 10, 10, 50, 0, edge=("dots", 5, 0.8)))
        self.assertEqual([round(middle(path)[0], 6) for path in ends], list(range(10, 61, 5)))

    def test_no_two_dots_touch(self):
        star = replace(BOX, kind="Path", points=STAR, width=60, height=60)
        for kind in sketch_edge.DOTTED:
            for spacing, size in ((2, 0.8), (1, 1)):
                with self.subTest(kind=kind, size=size):
                    places = [middle(path) for path in em.sketch_lines(replace(star, edge=(kind, spacing, size)))]
                    self.assertGreater(len(places), 60)
                    self.assertGreater(min(math.dist(a, b) for i, a in enumerate(places) for b in places[:i]),
                                       size - 0.05)

    def test_a_move_takes_the_edge_along(self):
        moved, = em.move((BOX,), (0,), 12, 5)
        for path, other in zip(em.sketch_lines(BOX), em.sketch_lines(moved), strict=True):
            self.assertAlmostEqual(other.points[3][0] - path.points[3][0], 12)

    def test_a_fill_and_an_edge_go_together_and_detach(self):
        both = replace(BOX, sketch=(5, 0, False, False))
        self.assertEqual(len(em.artwork((both,), 216, 279).paths), 6 + 3, "the edge is sent without the outline too")
        shapes, _made = em.detach_lines((both,), (0,))
        self.assertEqual([(shape.sketch, shape.edge) for shape in shapes], [((5, 0, False, False), ()), ((), BOX.edge)])
        self.assertCountEqual([path.points for path in em.artwork(shapes, 216, 279).paths],
                              [path.points for path in em.artwork((both,), 216, 279).paths])

    def test_a_job_with_edges_passes_its_checks(self):
        shapes = tuple(em.Shape("Ellipse", 20 + 60 * i, 40, 50, 50, edge=edge)
                       for i, edge in enumerate((BOX.edge, ("dots", 2, 0.8), ("stipple", 1.5, 0.8))))
        drawing = em.Project(215.9, 279.4, shapes).artwork()
        built = job.build(imported=drawing, use_document_page=True, registration=False, preset_name="Plain paper test")
        self.assertEqual(built.blocked, [])
        self.assertEqual(len(verify.decode(built.stream).path_bboxes()), len(drawing.paths))

    def test_a_tiled_edge_that_leaves_its_sheet_is_split(self):
        # The outline ends 0.5 mm before the sheet does, and the strokes wander past it.
        shapes = (em.Shape("Rectangle", 20, 20, 194.9, 100, edge=("sketch", 3, 4)), em.Shape("Rectangle", 300, 20, 90, 200))
        project = em.Project(400, 230, shapes)
        plan = design_tiles.plan(project, design_tiles.Options(215.9, 279.4, overlap=0, registration=False))
        self.assertGreater(len(plan.sheets), 1)
        sheets = [design_tiles.sheet_project(plan, sheet).artwork().paths for sheet in plan.sheets]
        self.assertAlmostEqual(sum(path.length_mm() for paths in sheets for path in paths),
                               sum(path.length_mm() for path in project.artwork().paths), delta=1)
        self.assertTrue(all(0 <= x <= 215.9 for paths in sheets for path in paths for x, _ in path.points))

    def test_exports_say_the_edge_is_left_out(self):
        _data, notes = studio3_export.document(em.Project(216, 279, (BOX, replace(BOX, edge=(), stroke="#0000ff"))))
        self.assertTrue(any("edges are left out" in note for note in notes), notes)


class TestSketchEdgeFiles(unittest.TestCase):
    def test_an_edge_is_saved_and_opened(self):
        for edge in (BOX.edge, ("dots", 2, 0.8), ("stipple", 1.5, 0.5)):
            with self.subTest(edge=edge):
                project = em.Project(216, 279, (replace(BOX, edge=edge),))
                document = json.loads(json.dumps(em.project_document(project)))
                self.assertEqual(document["version"], 22)
                self.assertEqual(em.project_from_document(document), project)
                with self.assertRaises(ValueError):
                    em.project_from_document(dict(document, version=21))
        self.assertNotIn("edge", em.project_document(em.Project(216, 279, (replace(BOX, edge=()),)))["objects"][0])

    def test_a_bad_edge_is_refused_on_open(self):
        document = json.loads(json.dumps(em.project_document(em.Project(216, 279, (BOX,)))))
        for bad in (["sketch", 0, 1], ["sketch", 2.5, 1], ["sketch", 2, 50], ["dots", 1, 2], ["loops", 2, 1], [[], 2, 1],
                    {"bad": 1}, "abc", ["dots", 2]):
            document["objects"][0]["edge"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                em.project_from_document(document)


if __name__ == "__main__":
    unittest.main()
