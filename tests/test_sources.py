"""Send's sources: named alike in both frontends, and one Open… that routes by type."""

import unittest

from cutline import sources


class TestSources(unittest.TestCase):
    def test_each_source_has_one_plain_headline(self):
        self.assertEqual(sources.headline(sources.CARD), "Card layout")
        self.assertEqual(sources.headline(sources.CUT_FILE, "deck.svg"), "Cut file: deck.svg")
        self.assertEqual(sources.headline(sources.PRINT_AND_CUT, "stickers.zip"), "Print & Cut file: stickers.zip")
        self.assertEqual(sources.headline(sources.TEMPLATE, "Letter · 8"), "Card Maker template: Letter · 8")
        self.assertEqual(sources.headline(sources.DESIGN), "Design")
        self.assertEqual(sources.headline(sources.DESIGN, "Cut"), "Design: Cut")

    def test_open_routes_each_file_by_type(self):
        for name, target in (("a.scc-template", "design"), ("a.SVG", "cut"), ("a.dxf", "cut"),
                             ("a.studio3", "cut"), ("a.PDF", "print"), ("a.zip", "print"), ("a.txt", None)):
            with self.subTest(name=name):
                self.assertEqual(sources.open_target(name), target)
        self.assertIn("*.zip", sources.OPEN_PATTERNS)


if __name__ == "__main__":
    unittest.main()
