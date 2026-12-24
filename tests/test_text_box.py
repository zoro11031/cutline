"""Dragging a text box's edge to change where lines wrap."""

from dataclasses import replace
import unittest

from cutline import design_text, editor_model as model, text_box
from tests.test_text_style import FAMILY, _font_or_skip


class TestTextBox(unittest.TestCase):
    def setUp(self):
        _font_or_skip(self)
        self.text = design_text.shape(model.TextSpec("one two three", FAMILY, 10), 50, 60)

    def pull(self, shape, dx, dy=0):
        x, y = text_box.wrap_handle((shape,), (0,), 1).point
        return text_box.dragged(shape, (x, y), (x + dx, y + dy))


    def test_the_first_pull_starts_from_the_width_of_the_text(self):
        barely = self.pull(self.text, 5)
        self.assertAlmostEqual(barely.text.wrap_mm, self.text.width + 5, delta=2)
        self.assertAlmostEqual(barely.height, self.text.height, places=6)
        self.assertAlmostEqual(barely.x, 50, delta=0.01)
        self.assertGreater(self.pull(self.text, -40).height, self.text.height * 1.5)

    def test_the_box_keeps_its_corner_turned_flipped_stretched_or_aligned(self):
        for change in ({}, {"rotation": 90}, {"rotation": 30, "flip_x": True}, {"flip_y": True},
                       {"width": self.text.width * 2}):
            for align in model.TEXT_ALIGNMENTS:
                spec = replace(self.text.text, wrap_mm=60.0, align=align)
                shape = replace(design_text.shape(spec, 50, 60), **change)
                made = text_box.dragged(shape, (0, 0), shape.orienter()(*shape.local_point((0, 0))))
                self.assertAlmostEqual(made.x, shape.x, places=6)
                handle = text_box.wrap_handle((shape,), (0,), 1)
                (ax, ay), (bx, by) = handle.frame[:2]
                narrower = text_box.dragged(shape, (bx, by), ((ax + bx) / 2, (ay + by) / 2))
                with self.subTest(align=align, **change):
                    self.assertAlmostEqual(narrower.text.wrap_mm, 30, delta=0.1)
                    # The frame spans the letters' height, so compare the edge the corner lies on.
                    after = text_box.wrap_handle((narrower,), (0,), 1).frame
                    (cx, cy), (dx, dy) = after[:2]
                    length = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
                    self.assertAlmostEqual((cx - ax) * (bx - ax) / length + (cy - ay) * (by - ay) / length, 0, delta=0.01)
                    self.assertAlmostEqual(((dx - cx) ** 2 + (dy - cy) ** 2) ** 0.5, length / 2, delta=0.2)
                    self.assertAlmostEqual(narrower.width / design_text.outline(narrower.text).width,
                                           shape.width / design_text.outline(spec).width, places=6)

    def test_the_width_stays_in_range_and_never_turns_wrapping_off(self):
        self.assertEqual(self.pull(self.text, -500).text.wrap_mm, 1)
        self.assertEqual(self.pull(self.text, 5000).text.wrap_mm, 1000)
        self.assertTrue(model.valid_text(self.pull(self.text, -500).text))

    def test_only_one_visible_text_off_a_path_has_the_handle(self):
        on_path = design_text.shape(replace(self.text.text, path=((0, 50), (100, 50))), 0, 0)
        missing = replace(self.text, text=replace(self.text.text, family="No Such Font"))
        for shapes, selection in (((self.text, self.text), (0, 1)), ((model.Shape("Rectangle"),), (0,)),
                                  ((on_path,), (0,)), ((replace(self.text, visible=False),), (0,)),
                                  ((missing,), (0,))):
            self.assertIsNone(text_box.wrap_handle(shapes, selection, 1))


if __name__ == "__main__":
    unittest.main()
