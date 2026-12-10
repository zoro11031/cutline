"""Print & Cut registration marks read from .studio3 documents.

The studio5-registration fixtures were saved by Silhouette Studio 5.0.556.1 (2026-12-10) on a Letter landscape
page, one Print & Cut setting changed at a time: marks off; marks on with Length 0.5 in, Thickness 0.039 in and
Left, Top, Right and Bottom insets 0.5, 0.6, 0.75 and 0.75 in, then a rectangle drawn; and the same marks
Inverted. Card Maker's templates carry their own marks, checked against Cutline's Card Maker layout table.
"""

import pathlib
import tempfile
import unittest

from cutline import editor_model as em, importer, job, layout_presets, studio3, studio3_paths

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "studio3"
SAVES = FIXTURES / "studio5-registration"


def read(path):
    return studio3_paths.load_registration(path.read_bytes())


class TestReading(unittest.TestCase):
    def test_marks_off_read_as_none(self):
        self.assertIsNone(read(SAVES / "marks-off.studio3"))

    def test_each_setting_lands_where_studio_put_it(self):
        marks = read(SAVES / "separate-insets-with-rectangle.studio3")
        self.assertEqual(marks.insets_mm, (12.7, 15.24, 19.05, 19.05))
        self.assertEqual((marks.length_mm, marks.thickness_mm, marks.inverted), (12.7, 0.991, False))

    def test_inverted_marks_are_flagged(self):
        self.assertTrue(read(SAVES / "marks-inverted.studio3").inverted)

    def test_card_maker_templates_agree_with_cutlines_card_maker_layouts(self):
        for name, preset in (("letter-standard-v6", "mtg-cameo-letter"), ("a4-standard-v5", "mtg-cameo-a4")):
            with self.subTest(template=name):
                marks = read(FIXTURES / f"{name}.studio3")
                self.assertTrue(all(abs(inset - 10) < 0.01 for inset in marks.insets_mm))
                self.assertAlmostEqual(marks.length_mm, layout_presets.BUILTIN[preset].arm_mm, places=2)

    def test_an_unseen_mark_kind_is_refused(self):
        data = bytearray((SAVES / "marks-inverted.studio3").read_bytes())
        page_block = studio3_paths._page_block(bytes(data))[0]
        data[page_block + studio3_paths.REG_KIND] = 2
        with self.assertRaisesRegex(studio3.Studio3Error, "kind Cutline has not seen"):
            studio3_paths.load_registration(bytes(data))


class TestSend(unittest.TestCase):
    def test_the_documents_marks_are_the_jobs_marks(self):
        art = importer.load(SAVES / "separate-insets-with-rectangle.studio3")
        built = job.build(imported=art, sheet="letter", portrait=False, use_document_page=True)
        self.assertFalse(built.blocked, built.blocked)
        self.assertEqual(built.marks.insets_mm, (12.7, 15.24, 19.05, 19.05))
        self.assertEqual((built.marks.length_mm, built.marks.thickness_mm), (12.7, 0.991))

    def test_inverted_marks_block_a_registered_cut(self):
        data = bytearray((SAVES / "separate-insets-with-rectangle.studio3").read_bytes())
        data[studio3_paths._page_block(bytes(data))[0] + studio3_paths.PAGE_INVERTED] = 1
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "inverted.studio3")
            path.write_bytes(bytes(data))
            art = importer.load(path)
        self.assertIsNone(art.inkscape_marks)
        blocked = job.build(imported=art, sheet="letter", portrait=False, use_document_page=True).blocked
        self.assertTrue(any("Inverted registration marks" in reason for reason in blocked), blocked)
        unregistered = job.build(imported=art, sheet="letter", portrait=False, use_document_page=True,
                                 registration=False)
        self.assertFalse(unregistered.blocked, "without registration the marks do not matter")


class TestDesign(unittest.TestCase):
    def test_opening_keeps_the_marks_in_page_setup(self):
        drawing = importer.load(SAVES / "separate-insets-with-rectangle.studio3")
        registration, note = em.document_registration(drawing)
        self.assertEqual(note, "")
        self.assertEqual((registration.insets_mm, registration.length_mm, registration.thickness_mm),
                         ((12.7, 15.24, 19.05, 19.05), 12.7, 0.991))
        project = em.Project(*drawing.page_size_mm, em.editable_import(drawing)[0], registration)
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "d.scc-template")
            em.save_project(path, project)
            self.assertEqual(em.load_project(path).registration, registration)

    def test_files_without_studio_marks_leave_page_setup_alone(self):
        drawing = importer.load(FIXTURES / "studio5" / "02-square.studio3")
        self.assertEqual(em.document_registration(drawing), (None, ""))


if __name__ == "__main__":
    unittest.main()
