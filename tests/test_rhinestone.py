"""Rhinestone templates: holes that never touch, stay on their shape and are all that cuts."""

from dataclasses import replace
import itertools
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cutline import design_tools, editor_model as em, geometry, job, rhinestone, verify

BOX = em.Shape("Rectangle", 20, 20, 50, 40)
FRAME = em.compound_shape([[(10, 10), (90, 10), (90, 60), (10, 60)], [(30, 25), (70, 25), (70, 45), (30, 45)]])
HEART = replace(design_tools.basic_shape("Heart", 216, 279), x=20, y=20, width=60, height=54)
OVAL = em.Shape("Ellipse", 20, 20, 45, 30, rotation=30)
SHAPES = (BOX, FRAME, HEART, OVAL)


def stones(shapes, selection=None, **settings):
    settings = rhinestone.Settings(**settings)
    out, made = rhinestone.add_stones(shapes, range(len(shapes)) if selection is None else selection, settings)
    return out, [hole for i in made for hole in rhinestone.holes(out[i])]


def least_gap(holes):
    return min(math.dist(a[:2], b[:2]) - (a[2] + b[2]) / 2 for a, b in itertools.combinations(holes, 2))


class TestPlacement(unittest.TestCase):
    def test_holes_keep_their_size_and_spacing(self):
        for shape, place in itertools.product(SHAPES, rhinestone.PLACES):
            with self.subTest(shape=shape.kind, place=place):
                _out, holes = stones((shape,), hole_mm=2.6, spacing_mm=0.7, place=place)
                self.assertGreater(len(holes), 20)
                self.assertGreaterEqual(least_gap(holes), 0.7 - 1e-4)
                for hole in holes:
                    self.assertAlmostEqual(hole[2], 2.6, places=4)

    def test_edge_stones_are_centered_on_the_outline(self):
        for shape in (*SHAPES, em.Shape("Line", 10, 10, 60, 30)):
            _out, holes = stones((shape,))
            for x, y, _d in holes:
                off = min(geometry.point_to_polyline_distance((x, y), path.points, path.closed)
                          for path in shape.paths())
                self.assertLess(off, 0.01)

    def test_an_edge_has_a_stone_on_each_corner_and_end(self):
        for shape, ends in ((BOX, ((20, 20), (70, 20), (70, 60), (20, 60))),
                            (em.Shape("Line", 10, 10, 60, 30), ((10, 10), (70, 40)))):
            _out, holes = stones((shape,))
            for end in ends:
                self.assertLess(min(math.dist(end, hole[:2]) for hole in holes), 1e-3)

    def test_edge_stones_leave_no_gap_a_stone_would_fit(self):
        # Along a straight side the stones are spread evenly, less than two pitches apart.
        _out, holes = stones((BOX,))
        top = sorted(x for x, y, _d in holes if abs(y - 20) < 0.01)
        gaps = [b - a for a, b in zip(top, top[1:])]
        self.assertAlmostEqual(min(gaps), max(gaps), places=3)
        self.assertLess(max(gaps), 2 * rhinestone.Settings().pitch)

    def test_fills_stay_inside_the_outline_and_out_of_its_holes(self):
        for shape, place in itertools.product(SHAPES, ("linear", "radial")):
            with self.subTest(shape=shape.kind, place=place):
                _out, holes = stones((shape,), place=place)
                for x, y, d in holes:
                    rings = [path.points for path in shape.paths()]
                    self.assertEqual(sum(geometry.point_in_polygon((x, y), ring) for ring in rings) % 2, 1)
                    self.assertGreater(min(geometry.point_to_polyline_distance((x, y), ring, True)
                                           for ring in rings), d / 2 - 0.02)

    def test_a_shape_with_room_for_one_stone_gets_it_in_the_middle(self):
        dot = em.Shape("Ellipse", 50, 50, 3.5, 3.5)
        for place in rhinestone.PLACES:
            _out, holes = stones((dot,), place=place)
            self.assertEqual(len(holes), 1)
            self.assertLess(math.dist(holes[0][:2], (51.75, 51.75)), 0.05)

    def test_a_second_size_fills_round_the_first(self):
        out, edge = stones((BOX,), size="SS16", hole_mm=4.5)
        out, fill = stones(out, (0,), size="SS6", hole_mm=2.6, place="linear")
        self.assertTrue(fill)
        self.assertGreaterEqual(least_gap(edge + fill), 0.5 - 1e-4)
        self.assertEqual(rhinestone.count(out), {("SS6", 2.6): len(fill), ("SS16", 4.5): len(edge)})

    def test_a_long_thin_shape_across_the_page_is_filled(self):
        # Its box holds far more stones than the shape does; only the shape counts.
        strip = em.Shape("Rectangle", 50, 450, 900, 2.5, rotation=45)
        for place in ("linear", "radial"):
            _out, holes = stones((strip,), hole_mm=1, spacing_mm=0.3, place=place)
            self.assertGreater(len(holes), 600)
            self.assertGreaterEqual(least_gap(holes[:400]), 0.3 - 1e-4)

    def test_overlapping_shapes_share_the_room(self):
        _out, holes = stones((BOX, replace(BOX, x=45, y=35)))
        self.assertGreaterEqual(least_gap(holes), 0.5 - 1e-4)


class TestStonesInADesign(unittest.TestCase):
    def test_only_the_holes_cut(self):
        source = replace(BOX, holder=2, layer="Stones", stroke="#123456")
        out, holes = stones((source,), place="linear")
        paths = em.artwork(out, 216, 279, em.ALL_ACTIONS).paths
        self.assertEqual(len(paths), len(holes))
        self.assertTrue(all(path.closed for path in paths))
        self.assertEqual((out[1].holder, out[1].layer, out[1].stroke), (2, "Stones", "#123456"))
        self.assertEqual(replace(out[0], action="Cut"), source)

    def test_the_count_survives_moves_releases_and_a_saved_file(self):
        out, holes = stones((BOX,))
        self.assertEqual(rhinestone.count(em.move(out, (1,), 7, 3)), {("SS10", 3.3): len(holes)})
        released, _made = em.modify_selection(out, (1,), "Release Compound Path")
        self.assertEqual(rhinestone.count(released), {("SS10", 3.3): len(holes)})
        project = em.Project(216, 279, out)
        with TemporaryDirectory() as folder:
            path = Path(folder, "stones.scc-template")
            em.save_project(path, project)
            self.assertEqual(rhinestone.count(em.load_project(path).shapes), {("SS10", 3.3): len(holes)})

    def test_other_objects_are_not_counted(self):
        out, _holes = stones((BOX,))
        squashed = replace(out[1], height=out[1].height / 2)
        # Circles whose outline has every number of points Design gives one this size.
        circles = [em.convert_path(em.Shape("Ellipse", 10, 10, size / 2, size / 2)) for size in range(4, 80)]
        for shape in (*SHAPES, *circles, squashed, em.Shape("Line")):
            self.assertEqual(rhinestone.holes(shape), ())

    def test_a_job_decodes_to_holes_of_the_right_width(self):
        for place in rhinestone.PLACES:
            out, holes = stones((HEART,), place=place)
            built = job.build(imported=em.artwork(out, 216, 279), use_document_page=True, registration=False,
                              preset_name="Plain paper test")
            self.assertFalse(built.blocked)
            boxes = verify.decode(built.stream).path_bboxes()
            self.assertEqual(len(boxes), len(holes))
            for box in boxes:
                self.assertAlmostEqual(box.w, 3.3, delta=0.11)
                self.assertAlmostEqual(box.h, 3.3, delta=0.11)


if __name__ == "__main__":
    unittest.main()
