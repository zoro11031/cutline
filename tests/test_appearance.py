"""The themes' colours: the values the Craft apps' dark look names, and text that stays legible."""

import unittest

from cutline import appearance


class TestContrast(unittest.TestCase):
    def test_the_ratio_matches_wcags_own_reference_values(self):
        # WCAG 2: black on white is 21:1, a colour on itself 1:1, and #767676 is the
        # lightest grey that still reaches 4.5:1 on white (#777777 does not).
        self.assertAlmostEqual(appearance.contrast("#000000", "#ffffff"), 21.0, places=6)
        self.assertAlmostEqual(appearance.contrast("#378ef0", "#378ef0"), 1.0, places=6)
        self.assertGreaterEqual(appearance.contrast("#767676", "#ffffff"), 4.5)
        self.assertLess(appearance.contrast("#777777", "#ffffff"), 4.5)

    def test_every_text_colour_the_dark_theme_introduces_reads_at_4_5_to_1(self):
        for text, background in appearance.DARK_TEXT_PAIRS:
            with self.subTest(text=text, background=background):
                ratio = appearance.contrast(appearance.DARK[text], appearance.DARK[background])
                self.assertGreaterEqual(ratio, 4.5, f"{text} on {background} is only {ratio:.2f}:1")

    def test_every_control_edge_the_dark_theme_introduces_reads_at_3_to_1(self):
        for edge, background in appearance.DARK_BOUNDARY_PAIRS:
            with self.subTest(edge=edge, background=background):
                ratio = appearance.contrast(appearance.DARK[edge], appearance.DARK[background])
                self.assertGreaterEqual(ratio, 3.0, f"{edge} on {background} is only {ratio:.2f}:1")

    def test_the_pairs_cover_every_text_colour(self):
        texts = {name for name in appearance.DARK if "text" in name or name == "accent_link"}
        self.assertEqual(texts, {text for text, _background in appearance.DARK_TEXT_PAIRS})

    def test_text_on_the_blue_accent_is_black_because_white_falls_short(self):
        accent = appearance.DARK["accent"]
        self.assertLess(appearance.contrast("#ffffff", accent), 4.5)
        self.assertEqual(appearance.DARK["accent_text"], "#000000")
        self.assertEqual(appearance.legible_on(accent), "#000000")


class TestThemeColours(unittest.TestCase):
    def test_dark_uses_the_craft_apps_charcoal_and_blue(self):
        # StencilCraft's UI notes: charcoal 323232 panels on 1E1E1E, blue accent 378EF0.
        self.assertEqual(appearance.DARK["panel"], "#323232")
        self.assertEqual(appearance.DARK["ground"], "#1e1e1e")
        self.assertEqual(appearance.DARK["accent"], "#378ef0")

    def test_the_canvas_surroundings_follow_the_theme(self):
        # The same notes: a 646464 pasteboard and E0E0E0 mat in dark, DFE3E9 and F3F5F8 in light.
        self.assertEqual(appearance.canvas_colors(True)["pasteboard"], "#646464")
        self.assertEqual(appearance.canvas_colors(True)["mat"], "#e0e0e0")
        self.assertEqual(appearance.canvas_colors(False)["pasteboard"], "#dfe3e9")
        self.assertEqual(appearance.canvas_colors(False)["mat"], "#f3f5f8")

    def test_rgb_reads_hex_as_fractions(self):
        self.assertEqual(appearance.rgb("#ff0080"), (1.0, 0.0, 128 / 255))


if __name__ == "__main__":
    unittest.main()
