"""Cutline's icons are the Craft apps' icons, carried as data and drawn as curves."""

import math
from pathlib import Path
import re
import unittest

from cutline import design_tools, icons

ROOT = Path(__file__).resolve().parent.parent


def every_tool():
    return (*design_tools.WORKSPACE_TOOLS, *design_tools.GTK_TOOLS, *design_tools.COMMAND_ICONS.values(),
            *design_tools.TRANSFORM_ICONS.values(), *design_tools.OBJECT_ICONS.values(),
            *(tool for row in design_tools.ALIGNMENT_ROWS for tool in row))


class TestIcons(unittest.TestCase):
    def test_every_icon_cutline_draws_comes_from_the_icon_data(self):
        drawn = {(icon.strokes, icon.fills) for icon in icons.ICONS.values()}
        for tool in every_tool():
            with self.subTest(tool=tool.name):
                self.assertIn((tool.strokes, tool.fills), drawn)
                self.assertTrue(tool.strokes or tool.fills)
        self.assertEqual(design_tools.TURN_RIGHT, icons.ICONS["turn_right"].strokes, "the canvas's rotation handle too")

    def test_the_notice_names_every_icons_source_and_keeps_both_licences(self):
        notice = (ROOT / "cutline" / "icons-NOTICE.txt").read_text(encoding="utf-8")
        for key, (source, *_rest) in icons.SOURCES.items():
            with self.subTest(icon=key):
                self.assertRegex(notice, rf"(?m)^{re.escape(key)} +{re.escape(source) if source.endswith('.svg') else '[(]drawn for Cutline[)]'}")
        self.assertIn("be3160a714fbedefa0febd01387f9361dfa71e2f", notice)
        self.assertIn("MIT OR Apache-2.0", notice)
        self.assertIn("ISC License", notice)
        self.assertIn("Copyright (c) 2026 Lucide Icons and Contributors", notice)
        self.assertIn("Copyright (c) 2013-present Cole Bemis", notice)

    def test_curves_stay_curves_at_icon_sizes(self):
        # Lucide's eye has a pupil: a circle of radius 3 about (12, 12). Flattened, its
        # points lie on that circle and no chord strays from it by a twentieth of a grid
        # unit (a tenth of a pixel even at 48 px), so at 16, 20 and 24 px it reads as round.
        pupil, = [stroke for stroke in icons.ICONS["visibility"].strokes
                  if all(abs(math.dist(point, (12, 12)) - 3) < 0.01 for point in stroke)]
        self.assertGreaterEqual(len(pupil), 16)
        for a, b in zip(pupil, pupil[1:]):
            middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            self.assertLess(3 - math.dist(middle, (12, 12)), 0.05)

    def test_every_point_lies_on_the_24_unit_grid(self):
        for key, icon in icons.ICONS.items():
            points = [p for stroke in icon.strokes for p in stroke] + [p for polygon, _a in icon.fills for p in polygon]
            with self.subTest(icon=key):
                self.assertTrue(points)
                self.assertTrue(all(-0.5 <= x <= 24.5 and -0.5 <= y <= 24.5 for x, y in points))
                self.assertEqual(len(icon.strokes), len(icon.widths))

    def test_a_viewbox_other_than_24_is_scaled_onto_the_grid(self):
        # VectorCraft's alignment icons are drawn on a 20-unit box from (2, 2); dc-al-left.svg's
        # edge line starts at (4.75, 3), so on the 24 grid at ((4.75 - 2) * 1.2, (3 - 2) * 1.2).
        edge = icons.ICONS["align_left"].strokes[0]
        self.assertAlmostEqual(edge[0][0], 3.3, places=3)
        self.assertAlmostEqual(edge[0][1], 1.2, places=3)

    def test_no_image_file_and_no_svg_renderer(self):
        package = ROOT / "cutline"
        images = [path.name for path in package.rglob("*") if path.suffix.lower() in (".svg", ".png", ".ico", ".ttf", ".otf")]
        self.assertEqual(images, [])
        for module in package.glob("*.py"):
            text = module.read_text(encoding="utf-8")
            with self.subTest(module=module.name):
                self.assertNotRegex(text, r"QtSvg|Rsvg|cairosvg")


if __name__ == "__main__":
    unittest.main()
