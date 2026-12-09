import unittest

from cutline import send_sections, sources
from cutline.sheet import RegistrationDecision


class TestSendSectionSummaries(unittest.TestCase):
    def test_footer_names_the_cutter_first(self):
        from types import SimpleNamespace
        device = SimpleNamespace(name="Silhouette Cameo 4")
        ready = SimpleNamespace(device=device, paths=[object()] * 8, registration=True)
        self.assertEqual(send_sections.footer_summary(ready), "Silhouette Cameo 4 · 8 paths · Registration on")
        single = SimpleNamespace(device=device, paths=[object()], registration=False)
        self.assertEqual(send_sections.footer_summary(single), "Silhouette Cameo 4 · 1 path · Registration off")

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

    def test_cut_job_counts_groups_when_cutting_by_group(self):
        # each group cuts with its own material and passes, so neither is named
        self.assertEqual(send_sections.cut_summary("Cameo 4", material="Cardstock", passes=2, groups=3),
                         ("Cameo 4 · 3 cut groups", False))
        self.assertEqual(send_sections.cut_summary("Cameo 4", groups=1), ("Cameo 4 · 1 cut group", False))
        self.assertEqual(send_sections.cut_summary("Cameo 4", groups=0), ("Cameo 4 · No groups to cut", True))

    def test_cut_job_warns_while_a_group_waits_for_a_material(self):
        self.assertEqual(send_sections.cut_summary("Cameo 4", groups=2, missing=1),
                         ("Cameo 4 · 2 cut groups · 1 group needs a material", True))
        self.assertEqual(send_sections.cut_summary("Cameo 4", groups=0, missing=2),
                         ("Cameo 4 · No groups to cut · 2 groups need a material", True))

    def test_group_notes_put_layer_values_before_a_missing_material(self):
        self.assertEqual(send_sections.group_notes((("force", 7),), "Lost"),
                         ["Layer sets force 7", "Material 'Lost' is not saved here. Choose one."])
        self.assertEqual(send_sections.group_notes(), [])

    def test_saved_state_keeps_only_known_sections(self):
        read = send_sections.collapsed_from_settings
        self.assertEqual(read({}), set())
        self.assertEqual(read(None), set())
        self.assertEqual(read({"send_collapsed": "layout"}), set())
        self.assertEqual(read({"send_collapsed": ["sheet", "bogus", 3, "layout"]}), {"layout", "sheet"})
        self.assertEqual(send_sections.to_setting({"cut", "layout"}), ["layout", "cut"])


if __name__ == "__main__":
    unittest.main()


class TestSetupSteps(unittest.TestCase):
    """Help → Setup Guide: each step says where it stands and offers the control that does it."""

    def test_a_fresh_start_points_at_the_cutter_first(self):
        steps = send_sections.setup_steps(layout="Letter · Landscape · 8 cards", material="Cardstock")
        self.assertEqual([s.key for s in steps], ["source", "cutter", "material", "sheet", "marks"])
        self.assertEqual(steps[0].state, send_sections.DONE, "there is always something to cut")
        self.assertEqual(send_sections.next_step(steps).key, "cutter")
        self.assertEqual(steps[3].status, "Print it at 100%, then open the PDF")

    def test_an_untested_material_asks_for_a_look_and_a_test_in_progress_resumes(self):
        steps = send_sections.setup_steps(layout="x", cutter="Cameo 4", material="Cardstock", has_tests=True)
        material = steps[2]
        self.assertEqual((material.state, material.action), (send_sections.ATTENTION, "Resume Material Test"))
        self.assertEqual(material.status, "Cardstock · not tested on this stock")
        self.assertEqual(send_sections.next_step(steps).key, "material")

    def test_registration_off_drops_the_sheet_steps(self):
        steps = send_sections.setup_steps(layout="x", cutter="Cameo 4", material="Cardstock", tested=True,
                                          registration=False)
        self.assertEqual(steps[-1].state, send_sections.OFF)
        self.assertEqual(steps[-1].action, "")
        self.assertIsNone(send_sections.next_step(steps), "ready to send")

    def test_found_marks_finish_the_job_and_missing_ones_ask_for_a_look(self):
        done = send_sections.setup_steps(layout="x", cutter="Cameo 4", material="Cardstock", tested=True,
                                         sheet_file="/tmp/cards.pdf", marks=RegistrationDecision.PASSED)
        self.assertEqual(done[3].status, "cards.pdf")
        self.assertIsNone(send_sections.next_step(done))
        failed = send_sections.setup_steps(layout="x", cutter="Cameo 4", material="Cardstock", tested=True,
                                           sheet_file="cards.pdf", marks=RegistrationDecision.FAILED)
        self.assertEqual((failed[4].status, failed[4].state), ("Marks not found", send_sections.ATTENTION))
