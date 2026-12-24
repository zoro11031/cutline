"""Emboss lines: inside their shape, pressed by the embossing tool after any scoring, and mirrored when asked."""

from dataclasses import replace
import itertools
import math
import unittest

from cutline import actions, design_tiles, editor_model as em, emboss, job, presets, verify

BOX = em.Shape("Rectangle", 20, 20, 60, 40)
ELLIPSE = em.Shape("Ellipse", 30, 30, 50, 70)


def ring(x, y, size):
    return ((x, y), (x + size, y), (x + size, y + size), (x, y + size))


FRAME = em.compound_shape((ring(10, 10, 60), ring(25, 30, 20)))
WAIST = em.compound_shape((((0, 0), (40, 0), (40, 18), (60, 18), (60, 0), (100, 0), (100, 40), (60, 40), (60, 22),
                            (40, 22), (40, 40), (0, 40)),))


def lines(shapes, selection=None, **settings):
    """(the shapes, the paths of the emboss lines added)."""
    out, made = emboss.add_lines(tuple(shapes), range(len(shapes)) if selection is None else selection,
                                 emboss.Settings(**settings))
    return out, [path for i in made for path in (*out[i].paths(), *em.sketch_lines(out[i]))]


def inside(rings, x, y):
    """Within a hundredth of a millimeter of being inside, by the even-odd rule."""
    odd = near = False
    for points in rings:
        for (ax, ay), (bx, by) in zip(points, (*points[1:], points[0])):
            if (ay > y) != (by > y) and x < ax + (y - ay) / (by - ay) * (bx - ax):
                odd = not odd
            near = near or to_segment((x, y), (ax, ay), (bx, by)) < 0.01
    return odd or near


def to_segment(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = min(max(((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length, 0), 1) if length else 0
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def to_outline(rings, point):
    return min(to_segment(point, a, b) for points in rings for a, b in zip(points, (*points[1:], points[0])))


def samples(path):
    points = (*path.points, path.points[0]) if path.closed else path.points
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        steps = max(1, math.ceil(math.dist((ax, ay), (bx, by))))
        for i in range(steps + 1):
            yield ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps


class TestLines(unittest.TestCase):
    def test_every_line_stays_inside_its_shape(self):
        for shape, pattern, score in itertools.product((BOX, ELLIPSE, FRAME, WAIST), emboss.PATTERNS, (False, True)):
            with self.subTest(shape=shape.kind, pattern=pattern, score=score):
                rings = [path.points for path in shape.paths()]
                _out, paths = lines((shape,), pattern=pattern, spacing_mm=2, score=score, passes=2)
                self.assertTrue(paths)
                self.assertTrue(all(inside(rings, x, y) for path in paths for x, y in samples(path)))

    def test_a_fill_leaves_no_gap_wider_than_its_spacing(self):
        for shape, pattern in itertools.product((BOX, ELLIPSE, FRAME), ("lines", "crosshatch", "concentric", "spiral")):
            with self.subTest(shape=shape.kind, pattern=pattern):
                rings = [path.points for path in shape.paths()]
                _out, paths = lines((shape,), pattern=pattern, spacing_mm=4)
                drawn = [(a, b) for path in paths for a, b in
                         zip(path.points, (*path.points[1:], path.points[0]) if path.closed else path.points[1:])]
                for x, y in itertools.product(range(11, 100, 5), repeat=2):
                    if inside(rings, x, y):
                        # Halfway between lines, or further where insets meet in a corner.
                        self.assertLess(min(to_segment((x, y), a, b) for a, b in drawn), 4 * math.sqrt(2) + 0.01)

    def test_a_spiral_is_one_line_until_the_shape_splits(self):
        self.assertEqual(len(lines((BOX,), pattern="spiral", spacing_mm=2)[1]), 1)
        self.assertEqual(len(lines((WAIST,), pattern="spiral", spacing_mm=2)[1]), 2)

    def test_edge_lines_step_in_from_the_scored_edge_by_the_tip(self):
        rings = [path.points for path in BOX.paths()]
        for tip, half in (("fine", 0.5), ("wide", 1.5)):
            _out, paths = lines((BOX,), score=True, tip=tip, passes=3)
            depths = [to_outline(rings, path.points[0]) for path in paths]
            self.assertEqual([round(depth, 6) for depth in sorted(depths)], [half, 2 * half, 3 * half])

    def test_an_open_line_is_embossed_along_itself(self):
        line = em.Shape("Line", 10, 10, 20, 20, line_style="dashed")
        out, paths = lines((line,))
        self.assertEqual([path.points for path in paths], [line.path().points])
        self.assertEqual([(s.action, s.holder, s.line_style) for s in out],
                         [("None", None, "dashed"), ("Score", 2, "solid")])

    def test_lines_are_not_embossed_again(self):
        out, _paths = lines((BOX,), score=True, pattern="lines")
        again, made = emboss.add_lines(out, range(len(out)), emboss.Settings())
        self.assertEqual(len(made), 1)
        self.assertEqual(again[1:len(out)], out[1:])

    def test_lines_and_their_scored_edge_move_together(self):
        out, _paths = lines((BOX, replace(ELLIPSE, group=4)), score=True, pattern="lines", passes=2)
        groups = [shape.group for shape in out]
        self.assertNotIn(None, groups)
        self.assertEqual(groups[1], 4)
        self.assertEqual(sorted(map(groups.count, set(groups))), [3, 3])


class TestJobs(unittest.TestCase):
    def build(self, project):
        drawing = project.artwork(em.send_action(project.shapes))
        blade, pen = presets.get("Plain paper test"), presets.get("Pen, no blade")
        rows = em.send_defaults(project, drawing)
        return drawing, job.build(
            cutter="Silhouette Cameo 4", imported=drawing, use_document_page=True, registration=False, offset_mm=(0, 0),
            send_mode="layer", assignments=tuple(actions.Assignment(key, row[1]) for key, row in rows.items()),
            holder_profiles={1: (blade, replace(blade.cut_settings(), holder=1)),
                             2: (pen, replace(pen.cut_settings(), holder=2))})

    def test_the_edge_is_scored_before_the_tool_presses(self):
        for pattern in emboss.PATTERNS:
            with self.subTest(pattern=pattern):
                out, _paths = lines((BOX, ELLIPSE), pattern=pattern, spacing_mm=3, score=True, passes=2)
                drawing, built = self.build(em.Project(215.9, 279.4, out))
                self.assertEqual(built.blocked, [])
                self.assertEqual([(group.settings.holder, group.settings.blade_diameter_mm > 0)
                                  for group in built.action_groups], [(1, True), (2, False)])
                self.assertEqual(len(built.action_groups[0].paths), 2)
                self.assertEqual(len(verify.decode(built.stream).path_bboxes()), len(drawing.paths))

    def test_without_scoring_only_the_lines_are_sent(self):
        out, _paths = lines((BOX,), pattern="concentric", spacing_mm=5)
        drawing, built = self.build(em.Project(215.9, 279.4, out))
        self.assertEqual(built.blocked, [])
        self.assertEqual([group.settings.holder for group in built.action_groups], [2])
        self.assertEqual(len(drawing.paths), 4)


class TestMirror(unittest.TestCase):
    shapes = lines((BOX,), score=True, pattern="lines")[0]

    def test_the_whole_page_is_flipped_when_sent(self):
        plain = em.Project(200, 150, self.shapes)
        flipped = replace(plain, mirrored=True).artwork("Score")
        before = plain.artwork("Score")
        self.assertEqual([path.points for path in flipped.paths],
                         [tuple((200 - x, y) for x, y in path.points) for path in before.paths])
        self.assertEqual((before.warnings, flipped.warnings), ([], [emboss.MIRROR_NOTE]))

    def test_it_is_saved_only_when_on(self):
        plain = em.Project(200, 150, self.shapes)
        document = em.project_document(replace(plain, mirrored=True))
        self.assertEqual(document["version"], 19)
        self.assertTrue(em.project_from_document(document).mirrored)
        self.assertNotIn("mirrored", em.project_document(plain))
        for bad in (dict(document, version=18), dict(document, mirrored=1)):
            with self.assertRaises(ValueError):
                em.project_from_document(bad)

    def test_tiled_sheets_are_each_flipped_once(self):
        project = em.Project(500, 400, (em.Shape("Rectangle", 20, 20, 440, 350),), mirrored=True)
        options = design_tiles.Options(215.9, 279.4, overlap=0, registration=False)
        plan = design_tiles.plan(project, options)
        for sheet in plan.sheets:
            sent = design_tiles.sheet_project(plan, sheet).artwork().paths
            self.assertCountEqual([[(round(215.9 - x, 6), round(y, 6)) for x, y in path.points] for path in sent],
                                  [[(round(x, 6), round(y, 6)) for x, y in path.points] for path in sheet.paths])
        with self.assertRaisesRegex(ValueError, "registration marks"):
            design_tiles.plan(project, replace(options, registration=True))


if __name__ == "__main__":
    unittest.main()
