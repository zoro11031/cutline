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

    def test_every_text_colour_each_theme_introduces_reads_at_4_5_to_1(self):
        for theme, colors in appearance.THEME_COLORS.items():
            for text, background in appearance.TEXT_PAIRS:
                with self.subTest(theme=theme, text=text, background=background):
                    ratio = appearance.contrast(colors[text], colors[background])
                    self.assertGreaterEqual(ratio, 4.5, f"{theme}: {text} on {background} is only {ratio:.2f}:1")

    def test_every_control_edge_each_theme_introduces_reads_at_3_to_1(self):
        for theme, colors in appearance.THEME_COLORS.items():
            for edge, background in appearance.BOUNDARY_PAIRS:
                with self.subTest(theme=theme, edge=edge, background=background):
                    ratio = appearance.contrast(colors[edge], colors[background])
                    self.assertGreaterEqual(ratio, 3.0, f"{theme}: {edge} on {background} is only {ratio:.2f}:1")

    def test_the_pairs_cover_every_text_colour(self):
        for colors in appearance.THEME_COLORS.values():
            texts = {name for name in colors if "text" in name or name == "accent_link"}
            self.assertEqual(texts, {text for text, _background in appearance.TEXT_PAIRS})
            self.assertEqual(set(colors), set(appearance.DARK), "both themes name the same colours")

    def test_accent_text_is_paired_with_every_surface_and_reads_on_the_header_bar(self):
        # Adwaita's accent colour and Qt's link colour are drawn on any surface,
        # the header and menu bars included.
        for background in ("panel", "ground", "header", "raised"):
            self.assertIn(("accent_link", background), appearance.TEXT_PAIRS)
        for theme, colors in appearance.THEME_COLORS.items():
            with self.subTest(theme=theme):
                self.assertGreaterEqual(appearance.contrast(colors["accent_link"], colors["header"]), 4.5)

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

    def test_light_is_built_from_stencilcrafts_light_tokens_with_a_blue_accent(self):
        # StencilCraft's light theme file: panel F3F5F8 on background E6E9EE, raised and
        # sunken surfaces white, text 1B1F27, muted text 58606E.
        light = appearance.LIGHT
        self.assertEqual((light["panel"], light["header"], light["ground"], light["raised"]),
                         ("#f3f5f8", "#e6e9ee", "#ffffff", "#ffffff"))
        self.assertEqual((light["text"], light["dim_text"]), ("#1b1f27", "#58606e"))
        red, green, blue = appearance.rgb(light["accent"])
        self.assertGreater(blue, max(red, green), "a blue accent, as Dark's, not their coral")

    def test_the_metrics_are_compact_and_their_pills_fit_their_controls(self):
        metrics = appearance.METRICS
        self.assertLessEqual(metrics["control"], 28)
        self.assertLess(metrics["pill"], metrics["control"] / 2, "Qt drops a radius over half the height")
        self.assertLess(metrics["control_small"], metrics["control"])
        self.assertLess(metrics["rail"], 48)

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
