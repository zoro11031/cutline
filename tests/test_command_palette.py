"""Unit tests for the shared Command Palette scoring, filtering, and Qt dialog."""

import os
import unittest

from cutline.command_palette import PaletteCommand, filter_commands, score_command

try:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QDialog
    from cutline.qt_controls import CommandPaletteDialog
except ImportError:
    CommandPaletteDialog = None


def _cmd(label, category="General", *, shortcut="", keywords="", callback=None):
    return PaletteCommand(label, category, callback or (lambda: None), shortcut, keywords)


class TestCommandPaletteScoring(unittest.TestCase):
    def test_empty_or_whitespace_query_scores_zero(self):
        cmd = _cmd("Cut", "Edit")
        self.assertEqual(score_command("", cmd), 0)
        self.assertEqual(score_command("   \t  ", cmd), 0)

    def test_match_tier_ordering(self):
        exact = _cmd("Cut", "Edit")
        prefix = _cmd("Cut Settings", "View")
        word_boundary = _cmd("Send to Cut", "Send")
        substring = _cmd("Overcut", "Send")
        category = _cmd("Blade Depth", "Cut")
        keywords = _cmd("Send Job", "Send", keywords="cut start")
        subsequence = _cmd("Clear Unit Table", "View")
        unmatched = _cmd("Zoom In", "View", keywords="magnify")

        scores = [
            score_command("cut", exact),
            score_command("cut", prefix),
            score_command("cut", word_boundary),
            score_command("cut", substring),
            score_command("cut", category),
            score_command("cut", keywords),
            score_command("cut", subsequence),
        ]
        self.assertTrue(all(score is not None for score in scores))
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(len(set(scores)), len(scores))
        self.assertIsNone(score_command("cut", unmatched))

    def test_multi_token_requires_all_tokens(self):
        cmd = _cmd("Export Print & Cut…", "File", keywords="sticker pdf")
        single = score_command("export", cmd)
        multi = score_command("export sticker", cmd)
        self.assertIsNotNone(single)
        self.assertIsNotNone(multi)
        self.assertGreater(multi, single)
        self.assertIsNone(score_command("export missingtoken", cmd))

    def test_subsequence_prefers_earlier_and_consecutive_runs(self):
        tight_early = _cmd("Send", "Send")
        loose_late = _cmd("Alpha S x n d", "Send")
        s_tight = score_command("snd", tight_early)
        s_loose = score_command("snd", loose_late)
        self.assertIsNotNone(s_tight)
        self.assertIsNotNone(s_loose)
        self.assertGreater(s_tight, s_loose)


class TestCommandPaletteFiltering(unittest.TestCase):
    def test_filter_ranks_matches_and_preserves_tie_order(self):
        commands = [
            _cmd("Clear Unit Table", "View"),
            _cmd("Send Job", "Send", keywords="cut"),
            _cmd("Blade Depth", "Cut"),
            _cmd("Overcut", "Send"),
            _cmd("Send to Cut", "Send"),
            _cmd("Cut Settings", "View"),
            _cmd("Cut", "Edit"),
            _cmd("Zoom In", "View"),
        ]
        result = filter_commands("cut", commands)
        self.assertEqual(
            [c.label for c in result],
            [
                "Cut",
                "Cut Settings",
                "Send to Cut",
                "Overcut",
                "Blade Depth",
                "Send Job",
                "Clear Unit Table",
            ],
        )

        tied = [_cmd("Alpha", "Tools"), _cmd("Beta", "Tools"), _cmd("Gamma", "Tools")]
        self.assertEqual([c.label for c in filter_commands("tools", tied)], ["Alpha", "Beta", "Gamma"])

    def test_filter_matches_category_keywords_and_multi_token(self):
        commands = [
            _cmd("Page Setup…", "File", keywords="paper size letter a4"),
            _cmd("Offset…", "Path", keywords="contour margin bleed"),
            _cmd("Grid Settings…", "View", keywords="snap ruler"),
        ]
        self.assertEqual([c.label for c in filter_commands("path", commands)], ["Offset…"])
        self.assertEqual([c.label for c in filter_commands("bleed", commands)], ["Offset…"])
        self.assertEqual([c.label for c in filter_commands("file letter", commands)], ["Page Setup…"])
        self.assertEqual(filter_commands("file bleed", commands), [])

    def test_filter_respects_limit_for_empty_and_active_queries(self):
        commands = [_cmd(f"Action {i}", "Edit") for i in range(10)]
        self.assertEqual(len(filter_commands("", commands, limit=3)), 3)
        self.assertEqual([c.label for c in filter_commands("", commands, limit=3)], ["Action 0", "Action 1", "Action 2"])
        self.assertEqual(len(filter_commands("action", commands, limit=4)), 4)


@unittest.skipIf(CommandPaletteDialog is None, "Install PySide6 to run Qt command palette tests")
class TestQtCommandPaletteDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        def sweep():
            for widget in QApplication.topLevelWidgets():
                widget.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(sweep)

    def test_single_click_and_activate_invoke_callback_once(self):
        calls = []
        commands = [
            _cmd("Save", "File", shortcut="Ctrl+S", callback=lambda: calls.append("save")),
            _cmd("Open", "File", shortcut="Ctrl+O", callback=lambda: calls.append("open")),
        ]
        dialog = CommandPaletteDialog(None, commands)
        item = dialog.results.item(0)
        dialog.results.setCurrentItem(item)

        # Single-click-activate styles (e.g. KDE Plasma) emit both signals on one click.
        dialog.results.itemClicked.emit(item)
        dialog.results.itemActivated.emit(item)
        dialog._run_selected()

        self.assertEqual(calls, ["save"])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_empty_match_does_not_lock_out_later_invocation(self):
        calls = []
        commands = [_cmd("Save", "File", callback=lambda: calls.append("save"))]
        dialog = CommandPaletteDialog(None, commands)

        dialog.search.setText("nonexistent-command")
        dialog._run_selected()
        self.assertEqual(calls, [])
        self.assertEqual(dialog.result(), 0)

        dialog.search.setText("save")
        dialog._run_selected()
        self.assertEqual(calls, ["save"])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)


if __name__ == "__main__":
    unittest.main()
