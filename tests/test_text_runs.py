"""Letters of one text object in styles of their own."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from cutline import design_text, editor_model as model, text_runs
from tests.test_text_style import FAMILY, _font_or_skip

PLAIN = model.TextSpec("Hello you", FAMILY, 10)


def bold(spec, start, end):
    return text_runs.restyled(spec, replace(text_runs.shown(spec, (start, end)), bold=True), (start, end))


def bolded(spec):
    return "".join(c for c, style in zip(spec.value, text_runs.letters(spec)) if style[2])


class TestStyles(unittest.TestCase):
    def test_a_change_reaches_the_selected_letters_only(self):
        spec = bold(PLAIN, 6, 9)
        self.assertEqual(bolded(spec), "you")
        self.assertEqual((spec.bold, len(spec.runs)), (False, 1))
        self.assertFalse(text_runs.shown(spec).bold)
        self.assertTrue(text_runs.shown(spec, (6, 9)).bold)
        self.assertTrue(model.valid_text(spec))

    def test_styling_every_letter_alike_leaves_no_runs(self):
        spec = bold(bold(PLAIN, 0, 4), 4, 9)
        self.assertEqual(spec, replace(PLAIN, bold=True))

    def test_a_change_to_the_whole_text_keeps_the_other_differences(self):
        spec = bold(PLAIN, 0, 5)
        larger = text_runs.restyled(spec, replace(text_runs.shown(spec), size_mm=20, align="center"))
        self.assertEqual(bolded(larger), "Hello")
        self.assertEqual({style[1] for style in text_runs.letters(larger)}, {20})
        self.assertEqual(larger.align, "center")

    def test_a_size_as_a_field_shows_it_is_no_change(self):
        shown = replace(text_runs.shown(PLAIN), size_mm=round(28.3 * 25.4 / 72, 3), bold=True)
        self.assertEqual(text_runs.restyled(PLAIN, shown).size_mm, 10)

    def test_typing_keeps_the_letters_styles(self):
        spec = bold(PLAIN, 6, 9)
        self.assertEqual(bolded(text_runs.retyped(spec, "Hello, you")), "you")
        self.assertEqual(bolded(text_runs.retyped(spec, "Hello yours")), "yours")
        self.assertEqual(bolded(text_runs.retyped(spec, "you")), "you")
        self.assertEqual(text_runs.retyped(spec, "").value, "")
        # "ab" with a bold b: another b typed before it is not the same edit as one typed after it.
        spec = bold(replace(PLAIN, value="ab"), 1, 2)
        self.assertEqual([s[2] for s in text_runs.letters(text_runs.retyped(spec, "abb", 2))], [False, False, True])
        self.assertEqual([s[2] for s in text_runs.letters(text_runs.retyped(spec, "abb", 3))], [False, True, True])

    def test_runs_outside_the_text_or_out_of_order_are_refused(self):
        style = (FAMILY, 10, True, False, False)
        self.assertTrue(model.valid_text(replace(PLAIN, runs=((0, 2, *style), (2, 9, *style)))))
        for bad in (((0, 10, *style),), ((3, 3, *style),), ((-1, 2, *style),), ((3, 5, *style), (4, 6, *style)),
                    ((0, 2, FAMILY, 0, True, False, False),), ((0, 2, FAMILY, 10, 1, False, False),),
                    ((0, 2, "", 10, True, False, False),), ((0.0, 2, *style),), ((0, 2),), [[0, 2, *style]]):
            self.assertFalse(model.valid_text(replace(PLAIN, runs=bad)), bad)


class TestOutlines(unittest.TestCase):
    def setUp(self):
        _font_or_skip(self)

    def boxes(self, spec):
        out = []
        for path in design_text.shape(spec, 0, 0).paths():
            xs, ys = zip(*path.points)
            out.append((min(xs), max(xs) - min(xs), max(ys) - min(ys)))
        return sorted(out)

    def styled(self, value, start, end, **style):
        spec = replace(PLAIN, value=value)
        return text_runs.restyled(spec, replace(text_runs.shown(spec, (start, end)), **style), (start, end))

    def test_a_larger_letter_is_the_one_chosen_after_accented_text(self):
        # Pango counts bytes, and é is two of them.
        heights = [box[2] for box in self.boxes(self.styled("éIIII", 2, 3, size_mm=20))][-4:]
        for height, scale in zip(heights, (1, 2, 1, 1)):
            self.assertAlmostEqual(height, heights[0] * scale, delta=0.05)

    def test_an_underline_starting_inside_a_word_leaves_the_letters_where_they_were(self):
        for path in ((), ((0, 50), (100, 50))):
            plain = self.boxes(replace(PLAIN, value="AVAH", path=path))
            spec = replace(self.styled("AVAH", 3, 4, underline=True), path=path)
            with self.subTest(path=bool(path)):
                lined = self.boxes(spec)
                self.assertEqual(len(lined), len(plain) + 1)
                for box in plain:
                    self.assertTrue(any(max(abs(a - b) for a, b in zip(box, other)) < 0.01 for other in lined), box)

    def test_mixed_sizes_share_a_baseline_on_a_path(self):
        spec = replace(self.styled("II", 1, 2, size_mm=20), path=((0, 50), (100, 50)))
        bottoms = [max(y for _, y in path.points) for path in design_text.shape(spec, 0, 0).paths()]
        self.assertAlmostEqual(bottoms[0], bottoms[1], delta=0.05)

    def test_a_missing_font_in_one_letter_is_named(self):
        spec = self.styled("Hi", 1, 2, family="No Such Font")
        with self.assertRaisesRegex(ValueError, "Install No Such Font"):
            design_text.shape(spec, 0, 0)
        shape = replace(design_text.shape(replace(PLAIN, value="Hi"), 0, 0), text=spec)
        self.assertIn("No Such Font", design_text.unavailable_fonts(model.Project(200, 200, (shape,))))

    def test_mixed_styles_need_version_18_and_other_text_is_written_without_the_field(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "text.scc-template"
            shape = design_text.shape(self.styled("Hi", 1, 2, bold=True), 20, 30)
            model.save_project(target, model.Project(200, 200, (shape,)))
            document = json.loads(target.read_text())
            self.assertEqual(document["version"], 18)
            self.assertEqual(model.load_project(target).shapes[0].text, shape.text)
            with self.assertRaises(ValueError):
                model.project_from_document({**document, "version": 17})
            plain = model.project_document(model.Project(200, 200, (design_text.shape(PLAIN, 20, 30),)))
            self.assertNotIn("runs", plain["objects"][0]["text"])
            self.assertLess(plain["version"], 6)


if __name__ == "__main__":
    unittest.main()
