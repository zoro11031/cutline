import unittest

from cutline import desktop_help, kerf, regmarks


class TestDesktopHelp(unittest.TestCase):
    def test_every_problem_has_advice_and_a_known_action(self):
        self.assertTrue(desktop_help.CUT_PROBLEMS)
        for symptom, (advice, action) in desktop_help.CUT_PROBLEMS.items():
            self.assertTrue(symptom and advice.strip(), symptom)
            self.assertIn(action, (desktop_help.OPEN_SHEET, desktop_help.DIAL_IN,
                                   desktop_help.CUT_SETTINGS, desktop_help.CALIBRATE, None), symptom)

    def test_the_choices_cover_what_the_settings_take(self):
        self.assertEqual(tuple(desktop_help.ANCHOR_LABELS), regmarks.ANCHORS)
        self.assertEqual(tuple(desktop_help.KERF_JOIN_LABELS), kerf.JOINS)

    def test_a_glossary_search_keeps_matching_terms_in_their_sections(self):
        self.assertEqual(desktop_help.glossary_sections(""), desktop_help.GLOSSARY)
        found = desktop_help.glossary_sections("corner join")
        self.assertEqual([(section, [term for term, _ in entries]) for section, entries in found],
                         [("Blade", ["Kerf corner join"])])
        self.assertEqual(desktop_help.glossary_sections("KERF CORNER JOIN"), found, "any case")
        self.assertEqual(desktop_help.glossary_sections("no such term"), ())


if __name__ == "__main__":
    unittest.main()
