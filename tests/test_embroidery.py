"""Embroidery import: the same applique design in each format, read back to the needle point."""

import math
import pathlib
import tempfile
import unittest

from cutline import design_tools, editor_model, importer, sources

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "embroidery"
NAMES = ("applique.pes", "applique-v1.pes", "applique.dst", "applique.exp", "applique.jef", "applique.xxx")

# The design in tests/fixtures/embroidery/README.txt, in 0.1 mm from the ring's top left corner.
RING = [(200 + round(200 * math.cos(k * math.pi / 20)), 200 + round(200 * math.sin(k * math.pi / 20)))
        for k in range(40)]
EXPECTED = [("Color 1", True, RING),
            ("Color 2", False, [(140 + 15 * k, 100) for k in range(8)]),
            ("Color 2", False, [(140 + 15 * k, 140) for k in range(8)]),
            ("Color 3", False, [(150 if k % 2 == 0 else 250, 250 + 4 * k) for k in range(12)])]


def steps(path):
    return [(round(x * 10), round(y * 10)) for x, y in path.points]


class TestEmbroideryImport(unittest.TestCase):
    def test_every_format_gives_the_same_lines_at_true_size(self):
        for name in NAMES:
            with self.subTest(name=name):
                art = importer.load(FIXTURES / name)
                self.assertEqual([(path.layer[0], path.closed, steps(path)) for path in art.paths], EXPECTED)
                self.assertAlmostEqual(art.width_mm, 40.0)
                self.assertAlmostEqual(art.height_mm, 40.0)

    def test_thread_colors_come_from_the_file_where_it_has_them(self):
        exact = ["#ff0000", "#0b2f84", "#0b2f84", "#237336"]
        for name, colors in (("applique.pes", exact), ("applique.xxx", exact), ("applique.jef", exact),
                             # Version 1 has only the nearest of Brother's 64 threads.
                             ("applique-v1.pes", ["#ed171f", "#0e1f7c", "#0e1f7c", "#2f7e20"])):
            with self.subTest(name=name):
                self.assertEqual([path.stroke for path in importer.load(FIXTURES / name).paths], colors)
        for name in ("applique.dst", "applique.exp"):
            with self.subTest(name=name):
                strokes = [path.stroke for path in importer.load(FIXTURES / name).paths]
                self.assertEqual(strokes[1], strokes[2])
                self.assertEqual(len(set(strokes)), 3)

    def test_design_gets_one_layer_per_thread_and_a_closed_placement_line(self):
        shapes, _notes = editor_model.import_shapes(FIXTURES / "applique.dst")
        self.assertEqual([(shape.layer, shape.closed) for shape in shapes],
                         [("Color 1", True), ("Color 2", False), ("Color 2", False), ("Color 3", False)])

    def test_a_retraced_line_stays_open_and_a_lone_needle_point_is_reported(self):
        # EXP: out and back over the same points, then a jump, one stitch, and a jump.
        data = bytes([0, 0, 10, 0, 10, 0, 0xF6, 0, 0xF6, 0, 0x80, 4, 50, 0, 1, 0, 0x80, 4, 5, 0])
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "RETRACED.EXP")
            path.write_bytes(data)
            art = importer.load(path)
        self.assertEqual([(p.closed, steps(p)) for p in art.paths],
                         [(False, [(0, 0), (10, 0), (20, 0), (10, 0), (0, 0)])])
        self.assertTrue(any(warning.startswith("1 single stitch") for warning in art.warnings))

    def test_open_and_drop_route_the_files(self):
        for suffix in sources.EMBROIDERY_SUFFIXES:
            with self.subTest(suffix=suffix):
                path = pathlib.Path("design" + suffix.upper())
                self.assertEqual(sources.open_target(path), "cut")
                self.assertEqual(design_tools.sort_drop([path]).artwork, (path,))


if __name__ == "__main__":
    unittest.main()
