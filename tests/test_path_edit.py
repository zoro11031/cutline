"""Point editing (Studio user manual chapter 04): nodes, handles and the toolbar actions."""

import json
import math
import pathlib
import tempfile
import unittest
from dataclasses import replace

from cutline import editor_model as model, path_edit, stencilcraft, studio3_export, transforms


def outline(shape):
    return [p for path in shape.paths() for p in path.points]


def segments(shape):
    for path in shape.paths():
        pts = list(path.points) + ([path.points[0]] if path.closed else [])
        yield from zip(pts, pts[1:])


def to_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0 if not length else max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return math.dist(p, (a[0] + dx * t, a[1] + dy * t))


def near(points, target, tolerance):
    return min(math.dist(p, target) for p in points) <= tolerance


def same_outline(test, first, second, tolerance=0.05):
    """Every vertex of each outline lies on the other's line segments."""
    for here, there in ((first, second), (second, first)):
        edges = list(segments(there))
        for p in outline(here):
            test.assertLessEqual(min(to_segment(p, a, b) for a, b in edges), tolerance,
                                 f"{p} is not on the other outline")


class TestNodes(unittest.TestCase):
    def test_an_ellipse_becomes_four_smooth_points_on_the_same_circle(self):
        circle = model.Shape("Ellipse", 10, 10, 40, 40)
        nodes = path_edit.nodes(circle)
        self.assertEqual(len(nodes.points), 4)
        self.assertTrue(all(entry[2] for entry in nodes.handles))
        path = path_edit.to_shape(nodes, circle)
        for p in outline(path):
            self.assertAlmostEqual(math.dist(p, (30, 30)), 20, delta=0.02)

    def test_rotated_rectangles_and_rounded_rectangles_keep_their_outline(self):
        for shape in (model.Shape("Rectangle", 10, 20, 50, 30, rotation=30),
                      model.Shape("Rounded rectangle", 10, 20, 50, 30, radius=6, flip_x=True),
                      model.Shape("Line", 5, 5, 40, 10)):
            with self.subTest(kind=shape.kind):
                path = path_edit.to_shape(path_edit.nodes(shape), shape)
                self.assertEqual((path.kind, path.rotation), ("Path", 0))
                same_outline(self, shape, path, tolerance=0.05)

    def test_style_action_and_group_survive_conversion(self):
        shape = model.Shape("Rectangle", 0, 0, 10, 10, action="Score", stroke="#ff0000", group=3, holder=2)
        path = path_edit.to_shape(path_edit.nodes(shape), shape)
        self.assertEqual((path.action, path.stroke, path.group, path.holder), ("Score", "#ff0000", 3, 2))


class TestToolbar(unittest.TestCase):
    square = model.Shape("Rectangle", 0, 0, 40, 40)

    def test_adding_a_point_leaves_the_outline_where_it_was(self):
        for shape in (self.square, model.Shape("Ellipse", 0, 0, 40, 30)):
            with self.subTest(kind=shape.kind):
                nodes = path_edit.nodes(shape)
                target = outline(shape)[3]
                added, index = path_edit.insert_point(nodes, (target[0] + 0.3, target[1]), 1.0)
                self.assertEqual(len(added.points), len(nodes.points) + 1)
                self.assertLess(math.dist(added.points[index], target), 1.0)
                same_outline(self, path_edit.to_shape(nodes, shape), path_edit.to_shape(added, shape))

    def test_a_point_is_only_added_on_the_outline(self):
        with self.assertRaisesRegex(ValueError, "on the outline"):
            path_edit.insert_point(path_edit.nodes(self.square), (20, 20), 1.0)

    def test_deleting_a_point_joins_its_neighbors_down_to_the_minimum(self):
        nodes = path_edit.nodes(self.square)
        three = path_edit.delete_point(nodes, 2)
        self.assertEqual(three.points, ((0, 0), (40, 0), (0, 40)))
        with self.assertRaisesRegex(ValueError, "at least"):
            path_edit.delete_point(three, 0)

    def test_breaking_a_closed_path_opens_it_and_breaking_an_open_one_splits_it(self):
        nodes = path_edit.nodes(self.square)
        opened, = path_edit.break_path(nodes, 1)
        self.assertFalse(opened.closed)
        self.assertEqual(opened.points[0], opened.points[-1])
        self.assertEqual(opened.points[0], (40, 0))
        same_outline(self, self.square, path_edit.to_shape(opened, self.square))
        first, second = path_edit.break_path(opened, 2)
        self.assertEqual(first.points[-1], second.points[0])
        self.assertEqual(len(first.points) + len(second.points), len(opened.points) + 1)
        with self.assertRaisesRegex(ValueError, "already an end"):
            path_edit.break_path(opened, 0)

    def test_dragging_one_end_onto_the_other_closes_the_path(self):
        opened, = path_edit.break_path(path_edit.nodes(self.square), 0)
        moved = path_edit.move_point(opened, len(opened.points) - 1, (0.4, 0.2))
        joined = path_edit.join_ends(moved, 1.0)
        self.assertTrue(joined.closed)
        self.assertEqual(len(joined.points), 4)
        self.assertIsNone(path_edit.join_ends(path_edit.move_point(opened, 4, (5, 5)), 1.0))

    def test_make_curve_bends_only_once_a_handle_moves_and_make_flat_undoes_it(self):
        nodes = path_edit.nodes(self.square)
        curved = path_edit.make_curve(nodes, 0)
        same_outline(self, path_edit.to_shape(nodes, self.square), path_edit.to_shape(curved, self.square))
        bent = path_edit.move_handle(curved, 0, 1, (13, -12))
        top = [p for p in outline(path_edit.to_shape(bent, self.square)) if 1 < p[0] < 39 and p[1] < 1]
        self.assertTrue(any(p[1] < -3 for p in top), "the top edge bows outward")
        flat = path_edit.make_flat(bent, 0)
        same_outline(self, self.square, path_edit.to_shape(flat, self.square))
        self.assertEqual(flat.handles, ())

    def test_make_curve_leaves_a_segment_that_is_already_curved_alone(self):
        circle = model.Shape("Ellipse", 0, 0, 40, 40)
        nodes = path_edit.nodes(circle)
        self.assertEqual(path_edit.make_curve(nodes, 1), nodes)
        same_outline(self, circle, path_edit.to_shape(path_edit.make_curve(nodes, 1), circle))

    def test_smooth_lines_handles_up_and_a_smooth_handle_drags_its_partner(self):
        nodes = path_edit.smooth(path_edit.nodes(self.square), 1)
        a, b, smooth = nodes.handles[1]
        p = nodes.points[1]
        self.assertTrue(smooth)
        cross = (a[0] - p[0]) * (b[1] - p[1]) - (a[1] - p[1]) * (b[0] - p[0])
        self.assertAlmostEqual(cross, 0, places=6)
        moved = path_edit.move_handle(nodes, 1, 1, (p[0] + 10, p[1]))
        a2 = moved.handles[1][0]
        self.assertAlmostEqual(a2[1], p[1])
        self.assertLess(a2[0], p[0], "the in handle swings to the opposite side")
        cornered = path_edit.move_handle(path_edit.corner(nodes, 1), 1, 1, (p[0] + 10, p[1]))
        self.assertEqual(cornered.handles[1][0], a, "a corner's handles move independently")

    def test_curve_clicks_become_smooth_points_the_outline_passes_through(self):
        clicks = ((0, 0), (30, -10), (50, 20), (10, 30))
        nodes = path_edit.from_clicks(clicks, closed=True)
        shape = path_edit.to_shape(nodes, model.Shape("Path"))
        self.assertEqual(len(shape.points), 4)
        flattened = outline(shape)
        self.assertGreater(len(flattened), 20)
        for click in clicks:
            self.assertTrue(near(flattened, click, 1e-6))


class TestCurvesInProjects(unittest.TestCase):
    def test_curves_save_as_version_six_and_reopen_unchanged(self):
        shape = path_edit.to_shape(path_edit.nodes(model.Shape("Ellipse", 0, 0, 30, 20)), model.Shape("Path"))
        project = model.Project(279.4, 215.9, (shape,))
        self.assertEqual(model.project_version(project), 6)
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "curve.scc-template"
            model.save_project(path, project)
            self.assertEqual(model.load_project(path), project)
            document = json.loads(path.read_text())
            document["version"] = 5
            path.write_text(json.dumps(document))
            with self.assertRaisesRegex(ValueError, "Invalid template shape"):
                model.load_project(path)

    def test_malformed_handles_are_refused(self):
        shape = path_edit.to_shape(path_edit.nodes(model.Shape("Ellipse", 0, 0, 30, 20)), model.Shape("Path"))
        document = model.project_document(model.Project(279.4, 215.9, (shape,)))
        for broken in (document["objects"][0]["handles"][:2], [[[0, 0], [1, 1], "yes"]] * 4,
                       [[[0, 0], [99, 0], True]] * 4):
            with self.subTest(broken=str(broken)[:40]), tempfile.TemporaryDirectory() as folder:
                document["objects"][0]["handles"] = broken
                path = pathlib.Path(folder) / "bad.scc-template"
                path.write_text(json.dumps(document))
                with self.assertRaisesRegex(ValueError, "Invalid template shape"):
                    model.load_project(path)

    def test_a_straight_path_still_saves_in_the_older_format(self):
        path = path_edit.to_shape(path_edit.nodes(model.Shape("Rectangle", 0, 0, 10, 10)), model.Shape("Path"))
        self.assertEqual(path.handles, ())
        self.assertEqual(model.project_version(model.Project(279.4, 215.9, (path,))), 2)


class TestCompoundPaths(unittest.TestCase):
    """A 40 mm square with a 10 mm square hole and a separate triangle, edited as one object."""

    shape = replace(model.compound_shape((((0, 0), (40, 0), (40, 40), (0, 40)),
                                          ((10, 10), (20, 10), (20, 20), (10, 20)),
                                          ((60, 0), (80, 0), (80, 20)))),
                    action="Score", stroke="#ff0000", shadow=(1, 1, "#000000", 50))

    def curved(self):
        """The hole's top side curved, by way of a new point in its middle."""
        nodes, index = path_edit.insert_point(path_edit.nodes(self.shape), (15, 10), 1)
        nodes = path_edit.smooth(path_edit.move_point(nodes, index, (15, 5)), index)
        return path_edit.to_shape(nodes, self.shape), index

    def test_points_go_on_the_contour_that_was_clicked(self):
        nodes = path_edit.nodes(self.shape)
        self.assertEqual((nodes.starts, len(nodes.points)), ((0, 4, 8), 11))
        for click, index, starts in (((20, 0), 1, (0, 5, 9)), ((10, 15), 8, (0, 4, 9)), ((70, 10), 11, (0, 4, 8))):
            with self.subTest(click=click):
                added, i = path_edit.insert_point(nodes, click, 1)
                self.assertEqual((i, added.starts), (index, starts))
                self.assertLess(math.dist(added.points[i], click), 1e-3)
                same_outline(self, self.shape, path_edit.to_shape(added, self.shape))

    def test_a_deleted_point_leaves_the_other_contours_alone(self):
        (edited,), chosen = path_edit.edit_point(self.shape, path_edit.nodes(self.shape), 4, "Delete Point")
        self.assertEqual(chosen, 4, "the selection stays on the hole")
        self.assertEqual([len(path.points) for path in edited.paths()], [4, 3, 3])
        self.assertEqual(edited.paths()[0], self.shape.paths()[0])
        self.assertEqual(edited.paths()[2], self.shape.paths()[2])
        self.assertEqual((edited.kind, edited.action, edited.stroke, edited.shadow),
                         ("Compound", "Score", "#ff0000", self.shape.shadow))
        with self.assertRaisesRegex(ValueError, "three points"):
            path_edit.delete_point(path_edit.nodes(edited), 4)

    def test_the_last_point_of_a_contour_leads_back_to_its_first(self):
        nodes = path_edit.nodes(self.shape)
        self.assertEqual(nodes.curve(7)[3], (10, 10))
        self.assertEqual(path_edit.adjacent_points(nodes, 4), (7, 4, 5))
        curve = path_edit.make_curve(nodes, 7)
        self.assertEqual([i for i, p in enumerate(curve.points) if curve.handle(i) != (p, p, False)], [4, 7])
        self.assertEqual(path_edit.make_flat(curve, 7), nodes)

    def test_break_path_is_refused_because_a_compound_contour_is_closed(self):
        with self.assertRaisesRegex(ValueError, "Release Compound Path"):
            path_edit.break_path(path_edit.nodes(self.shape), 5)

    def test_a_curved_hole_is_measured_hit_and_cut_as_drawn(self):
        shape, _ = self.curved()
        self.assertEqual([path.closed for path in shape.paths()], [True] * 3)
        for i in (0, 2):
            for p, q in zip(shape.paths()[i].points, self.shape.paths()[i].points, strict=True):
                self.assertLess(math.dist(p, q), 1e-9)
        hole = shape.paths()[1].points
        self.assertGreater(len(hole), 12)
        self.assertLess(min(math.dist(p, (15, 5)) for p in hole), 1e-9)
        self.assertFalse(model.hit(shape, (15, 7), 0), "the hole reaches up to the moved point")
        self.assertTrue(model.hit(self.shape, (15, 7), 0))
        box = model.bounds((shape,))
        self.assertEqual((round(box.w, 6), round(box.h, 6)), (80, 40))
        turned = model.rotate_selection((shape,), (0,), 90)[0]
        same_outline(self, turned, path_edit.to_shape(path_edit.nodes(turned), turned), 1e-6)
        self.assertEqual(model.Project(100, 100, (shape,)).artwork("Score").paths,
                         tuple(replace(path, layer=("Score",)) for path in shape.paths()))

    def test_long_contours_are_counted_before_they_are_flattened(self):
        ring = tuple((50 + 40 * math.cos(math.tau * k / 30), 50 + 40 * math.sin(math.tau * k / 30)) for k in range(30))
        shape = model.compound_shape((ring, tuple((x / 4 + 30, y / 4 + 30) for x, y in ring)))
        nodes = path_edit.nodes(shape)
        for i in range(60):
            nodes = path_edit.smooth(nodes, i)
        paths = path_edit.to_shape(nodes, shape).paths()
        self.assertEqual([len(path.points) for path in paths], [len(p.points) for part in nodes.split()
                                                               for p in path_edit.to_shape(part, shape).paths()])
        self.assertTrue(all(len(path.points) >= 240 for path in paths))

    def test_curves_survive_a_project_file_and_release(self):
        shape, index = self.curved()
        project = model.Project(100, 100, (shape,))
        document = json.loads(json.dumps(model.project_document(project)))
        self.assertEqual(document["version"], 19)
        self.assertEqual(model.project_from_document(document), project)
        self.assertEqual(model.project_version(model.Project(100, 100, (self.shape,))), 9, "straight ones are as before")
        for change in ({"version": 18}, {"objects": [{**document["objects"][0], "handles": [[]]}]}):
            with self.assertRaises(ValueError):
                model.project_from_document({**document, **change})
        released, _ = model.modify_selection((shape,), (0,), "Release Compound Path")
        self.assertEqual([part.kind for part in released], ["Path"] * 3)
        self.assertEqual(len(released[1].points), 5)
        self.assertTrue(released[1].handles[index - 4])
        for part, path in zip(released, shape.paths(), strict=True):
            for p, q in zip(part.path().points, path.points, strict=True):
                self.assertLess(math.dist(p, q), 1e-9)

    def test_shear_keeps_the_curves_of_a_hidden_compound_path(self):
        hidden = replace(self.curved()[0], visible=False)
        sheared, = transforms.shear((hidden,), (0,), 10, 0)
        self.assertEqual((sheared.visible, [len(ring) for ring in sheared.contours]), (False, [4, 5, 3]))
        self.assertTrue(sheared.handles)

    def test_curves_reach_studio3_and_stencilcraft_files(self):
        shape, index = self.curved()
        rings = studio3_export.outlines(shape)
        self.assertEqual([len(ring.vertices) for ring in rings], [4, 5, 3])
        self.assertIsNotNone(rings[1].vertices[index - 4].outgoing)
        verbs = [e if isinstance(e, str) else next(iter(e)) for e in stencilcraft.shape_path(shape)]
        self.assertEqual((verbs.count("MoveTo"), verbs.count("ClosePath"), verbs.count("CurveTo")), (3, 3, 2))



if __name__ == "__main__":
    unittest.main()
