import unittest

from cutline import desktop_help, kerf, regmarks


class TestDesktopHelp(unittest.TestCase):
    def test_every_problem_has_advice_and_a_known_action(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        self.assertTrue(desktop_help.CUT_PROBLEMS)
        for symptom, (advice, action) in desktop_help.CUT_PROBLEMS.items():
            self.assertTrue(symptom and advice.strip(), symptom)
            self.assertIn(action, (desktop_help.OPEN_SHEET, desktop_help.DIAL_IN,
                                   desktop_help.CUT_SETTINGS, desktop_help.CALIBRATE, None), symptom)

    def test_the_choices_cover_what_the_settings_take(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        self.assertEqual(tuple(desktop_help.ANCHOR_LABELS), regmarks.ANCHORS)
        self.assertEqual(tuple(desktop_help.KERF_JOIN_LABELS), kerf.JOINS)

    def test_a_glossary_search_keeps_matching_terms_in_their_place(self):
        self.assertEqual(desktop_help.glossary_tree(""), desktop_help.GLOSSARY)
        found = desktop_help.glossary_tree("corner join")
        groups = [group for node in found for group in desktop_help.glossary_groups(node)]
        self.assertEqual([(path, [term for term, _ in terms]) for path, terms in groups],
                         [(("Send", "More Cut Options", "Blade"), ["Kerf corner join"])])
        self.assertEqual(desktop_help.glossary_tree("KERF CORNER JOIN"), found, "any case")
        self.assertEqual(desktop_help.glossary_tree("no such term"), ())

class TestPageHelp(unittest.TestCase):
    """The Page tab's mark shape controls and Send's kerf controls: one name and one help text
    each, which both frontends show (tests/test_stencilcraft_qt.py and _gtk.py check the windows)."""

    def test_every_control_has_a_name_and_help(self):
        self.assertEqual(desktop_help.PAGE_CONTROL_NAMES.keys(), desktop_help.PAGE_HELP.keys())
        for key, text in desktop_help.PAGE_HELP.items():
            self.assertTrue(desktop_help.PAGE_CONTROL_NAMES[key].strip() and text.strip(), key)
        # Not mixed into the Send window's help, whose every key is a Send control.
        self.assertFalse(desktop_help.PAGE_HELP.keys() & desktop_help.CONTROL_HELP.keys())

    def test_the_choices_cover_what_the_settings_take(self):
        from cutline import kerf, regmarks
        self.assertEqual(tuple(desktop_help.ANCHOR_LABELS), regmarks.ANCHORS)
        self.assertEqual(tuple(desktop_help.KERF_JOIN_LABELS), kerf.JOINS)

    def test_the_setup_steps_name_the_controls_as_the_windows_do(self):
        names = desktop_help.PAGE_CONTROL_NAMES
        for key in ("mark_square_mm", "mark_anchor"):
            self.assertIn(names[key], desktop_help.SETUP_STEPS)
        # Kerf is a cut setting: the steps name it as Send does, and point at no Kerf section of Page Setup.
        for name in (desktop_help.KERF_NAMES["kerf"], desktop_help.KERF_FROM_BLADE_TEXT,
                     desktop_help.KERF_NAMES["blade_kerf"]):
            self.assertIn(name, desktop_help.SETUP_STEPS)
        self.assertNotIn("Kerf section", desktop_help.SETUP_STEPS)

    def test_every_kerf_control_has_a_name_and_help(self):
        self.assertEqual(desktop_help.KERF_NAMES.keys(), desktop_help.KERF_HELP.keys())
        for key, text in desktop_help.KERF_HELP.items():
            self.assertTrue(desktop_help.KERF_NAMES[key].strip() and text.strip(), key)
        # The Page tab's help no longer carries a kerf.
        self.assertFalse([key for key in desktop_help.PAGE_HELP if "kerf" in key])
        self.assertIn(desktop_help.KERF_FROM_BLADE_TEXT, desktop_help.KERF_HELP["kerf"])

if __name__ == "__main__":
    unittest.main()
