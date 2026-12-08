import unittest

from cutline import send_sections, sources
from cutline.sheet import RegistrationDecision


class TestSendSectionSummaries(unittest.TestCase):
    def test_card_layout_names_sheet_orientation_and_cards(self):
        self.assertEqual(send_sections.layout_summary(sources.CARD, sheet_name="Letter", portrait=False, cards=8),
                         ("Letter · Landscape · 8 cards", False))
        self.assertEqual(send_sections.layout_summary(sources.CARD, sheet_name="A4", portrait=True, cards=1),
                         ("A4 · Portrait · 1 card", False))

    def test_card_layout_without_a_job_falls_back_to_its_name(self):
        self.assertEqual(send_sections.layout_summary(sources.CARD), ("Card layout", False))

    def test_opened_file_is_named_without_its_folder(self):
        self.assertEqual(send_sections.layout_summary(sources.CUT_FILE, "/home/x/cards.svg"),
                         ("cards.svg", False))
        self.assertEqual(send_sections.layout_summary(sources.DESIGN), ("Design", False))

    def test_printed_sheet_states(self):
        summary = send_sections.sheet_summary
        self.assertEqual(summary(None), ("No print file", False))
        self.assertEqual(summary("/x/cards.pdf"), ("cards.pdf · Marks not checked", True))
        self.assertEqual(summary("cards.pdf", registration=False), ("cards.pdf", False))
        self.assertEqual(summary("cards.pdf", state=RegistrationDecision.PASSED),
                         ("cards.pdf · Marks checked", False))
        self.assertEqual(summary("cards.pdf", state=RegistrationDecision.CHECKING),
                         ("cards.pdf · Checking marks", False))
        for state in (RegistrationDecision.FAILED, RegistrationDecision.ERROR):
            self.assertEqual(summary("cards.pdf", state=state), ("cards.pdf · Marks not found", True))
        self.assertEqual(summary("cards.zip", needs_cut_file=True), ("cards.zip · Save cut file", True))
        self.assertEqual(summary("cards.zip", file_error=True), ("cards.zip · Choose another page", True))

    def test_cut_job_names_cutter_material_and_passes(self):
        self.assertEqual(send_sections.cut_summary("Silhouette Cameo 4", material="Cardstock", passes=1),
                         ("Cameo 4 · Cardstock · 1 pass", False))
        self.assertEqual(send_sections.cut_summary("Cameo 5", passes=3), ("Cameo 5 · 3 passes", False))
        self.assertEqual(send_sections.cut_summary(""), ("No cutter selected", True))

    def test_saved_state_keeps_only_known_sections(self):
        read = send_sections.collapsed_from_settings
        self.assertEqual(read({}), set())
        self.assertEqual(read(None), set())
        self.assertEqual(read({"send_collapsed": "layout"}), set())
        self.assertEqual(read({"send_collapsed": ["sheet", "bogus", 3, "layout"]}), {"layout", "sheet"})
        self.assertEqual(send_sections.to_setting({"cut", "layout"}), ["layout", "cut"])


if __name__ == "__main__":
    unittest.main()
