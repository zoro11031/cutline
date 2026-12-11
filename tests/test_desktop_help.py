import unittest

from cutline import desktop_help


class TestCutProblems(unittest.TestCase):
    def test_every_problem_has_advice_and_a_known_action(self):
        self.assertTrue(desktop_help.CUT_PROBLEMS)
        for symptom, (advice, action) in desktop_help.CUT_PROBLEMS.items():
            self.assertTrue(symptom and advice.strip(), symptom)
            self.assertIn(action, (desktop_help.OPEN_SHEET, desktop_help.DIAL_IN,
                                   desktop_help.CUT_SETTINGS, desktop_help.CALIBRATE, None), symptom)

    def test_front_and_back_offset_links_to_the_card_maker_guide(self):
        advice, _action = desktop_help.CUT_PROBLEMS["Front and back are offset"]
        self.assertIn("silhouette-card-maker/docs/offset", advice)

    def test_track_enhancing_is_offered_as_a_step(self):
        advice, action = desktop_help.CUT_PROBLEMS["Rollers shift, skew or mark the sheet"]
        self.assertIn("Turn off Track Enhancing", advice)
        self.assertEqual(action, desktop_help.CUT_SETTINGS)
        mentions = [symptom for symptom, (text, _) in desktop_help.CUT_PROBLEMS.items()
                    if desktop_help.TRACK_OFF in text]
        self.assertIn(desktop_help.REGISTRATION_PROBLEM, mentions)

    def test_the_registration_entry_is_about_registration(self):
        self.assertIn("Registration", desktop_help.REGISTRATION_PROBLEM)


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

    def test_every_kerf_control_has_a_name_and_help(self):
        self.assertEqual(desktop_help.KERF_NAMES.keys(), desktop_help.KERF_HELP.keys())
        for key, text in desktop_help.KERF_HELP.items():
            self.assertTrue(desktop_help.KERF_NAMES[key].strip() and text.strip(), key)
        # The Page tab's help no longer carries a kerf.
        self.assertFalse([key for key in desktop_help.PAGE_HELP if "kerf" in key])
        self.assertIn(desktop_help.KERF_FROM_BLADE_TEXT, desktop_help.KERF_HELP["kerf"])

if __name__ == "__main__":
    unittest.main()


class TestGlossary(unittest.TestCase):
    def test_a_search_keeps_matching_terms_in_their_sections(self):
        self.assertEqual(desktop_help.glossary_sections(""), desktop_help.GLOSSARY)
        found = desktop_help.glossary_sections("corner join")
        self.assertEqual([(section, [term for term, _ in entries]) for section, entries in found],
                         [("Blade", ["Kerf corner join"])])
        self.assertEqual(desktop_help.glossary_sections("KERF CORNER JOIN"), found, "any case")
        self.assertEqual(desktop_help.glossary_sections("no such term"), ())

    def test_every_term_is_named_once_in_its_section_and_every_kerf_control_is_explained(self):
        for section, entries in desktop_help.GLOSSARY:
            names = [term for term, _ in entries]
            self.assertEqual(len(names), len(set(names)), section)
        self.assertEqual(len({section for section, _ in desktop_help.GLOSSARY}), len(desktop_help.GLOSSARY))
        terms = [term for _, entries in desktop_help.GLOSSARY for term, _ in entries]
        for name in desktop_help.KERF_NAMES.values():
            self.assertIn(name.removesuffix(" (mm)"), terms)
        for name in desktop_help.PAGE_CONTROL_NAMES.values():
            self.assertIn(name.removesuffix(" (mm)"), terms)
