"""The parity figure in docs/studio-parity.md must match its own tables."""
from pathlib import Path
import re
import unittest

PAGE = Path(__file__).resolve().parents[1] / "docs/studio-parity.md"
HEADLINE = re.compile(r"\*\*Parity: ([\d.]+)%\*\* \((\d+) ✅, (\d+) 🟡, (\d+) ❌ across (\d+) features; "
                      r"(\d+) ➖ not counted")


def feature_marks(text):
    """Every feature row's mark, from the first table after the headline to "Only in Cutline"."""
    tables = HEADLINE.split(text, 1)[-1].split("## Only in Cutline", 1)[0]
    rows = [line for line in tables.splitlines()
            if line.startswith("|") and not line.startswith(("|---", "| Silhouette Studio"))]
    return [line.rstrip(" |").rsplit("|", 1)[1].strip() for line in rows]


class TestStudioParity(unittest.TestCase):
    def test_headline_matches_the_tables(self):
        text = PAGE.read_text()
        headline = HEADLINE.search(text)
        self.assertIsNotNone(headline)
        marks = feature_marks(text)
        self.assertTrue(marks)
        self.assertLessEqual(set(marks), {"✅", "🟡", "❌", "➖"})
        works, partial, missing, excluded = (marks.count(m) for m in ("✅", "🟡", "❌", "➖"))
        counted = works + partial + missing
        self.assertEqual(tuple(map(int, headline.groups()[1:])), (works, partial, missing, counted, excluded))
        self.assertAlmostEqual(float(headline.group(1)), 100 * (works + partial / 2) / counted, delta=0.05)

    def test_every_section_before_only_in_cutline_is_counted(self):
        # The workspace table sits above the drawing tables; a slice that started
        # at "Design: drawing" silently dropped it.
        text = PAGE.read_text()
        sections = HEADLINE.split(text, 1)[-1].split("## Only in Cutline", 1)[0]
        self.assertIn("## Workspace and preferences", sections)
        self.assertIn("Multiple document tabs", sections)

    def test_a_row_with_never_cut_tested_values_is_not_scored_as_working(self):
        """AGENTS.md: a cutting option stays partial until it has been used for a physical cut."""
        def scored_untested(tables):
            return [line for line in tables.splitlines() if line.startswith("|") and "never cut-tested" in line
                    and line.rstrip(" |").rsplit("|", 1)[1].strip() == "✅"]

        text = PAGE.read_text()
        self.assertEqual(scored_untested(HEADLINE.split(text, 1)[-1].split("## Only in Cutline", 1)[0]), [])
        self.assertEqual(len(scored_untested("| Marks | wider values never cut-tested | ✅ |\n"
                                             "| Marks | wider values never cut-tested | 🟡 |\n")), 1)

    def test_count_fails_when_a_row_is_left_out(self):
        text = PAGE.read_text()
        trimmed = text.replace("| Multiple document tabs |", "Multiple document tabs |", 1)
        self.assertEqual(len(feature_marks(trimmed)), len(feature_marks(text)) - 1)


if __name__ == "__main__":
    unittest.main()
