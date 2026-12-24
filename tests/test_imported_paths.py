import pathlib
import tempfile
import unittest

from cutline import editor_model, importer, job, verify


class TestImportedPaths(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = pathlib.Path(folder.name) / "design.svg"
        path.write_text("""<svg xmlns="http://www.w3.org/2000/svg"
          width="279.4mm" height="215.9mm" viewBox="0 0 279.4 215.9">
          <path d="M 40,45 H 70 M 50,65 L 60,70 50,75 Z"/>
        </svg>""")
        self.design = importer.load(path)

    def test_open_cut_and_closed_outline_are_verified_together(self):
        j = job.build(imported=self.design, passes=2, offset_mm=(0.3, -0.2))
        self.assertEqual(j.blocked, [])
        decoded = verify.decode(j.stream)
        # The closed triangle gains Software Overcut's lead-in and lead-out; the open line does not.
        self.assertEqual([len(p) for p in decoded.paths], [2, 6, 2, 6])
        self.assertEqual([len(p) for p in decoded.trimmed().paths], [2, 4, 2, 4])
        self.assertEqual(len(decoded.trimmed().closed_paths), 2)

    def test_a_changed_final_pass_fails_vertex_check(self):
        j = job.build(imported=self.design, passes=2, offset_mm=(0, 0))
        altered = verify._corrupt_imported_vertex(j.stream)
        self.assertNotEqual(j.stream, altered)
        ok, rows = verify.expectations_met(
            altered, j.grid, j.marks, j.settings, j.device, expected_paths=j.paths)
        self.assertFalse(ok)
        self.assertIn("imported path geometry", {r.label for r in rows if not r.ok})

    def test_a_cut_near_the_top_of_a_long_page_is_checked_and_accepted(self):
        def build(offset):
            shape = editor_model.Shape("Rectangle", 60, 60)
            return job.build(imported=editor_model.Project(300, 1000, (shape,)).artwork(), offset_mm=offset,
                             use_document_page=True, registration=False)

        self.assertEqual(build((0, 0)).blocked, [])
        self.assertIn("cuts inside the sheet", {r.label for r in build((-65, 0)).rows if not r.ok})

    def test_unregistered_import_checks_calibrated_sheet_bounds(self):
        valid = job.build(imported=self.design, registration=False, offset_mm=(0, 0))
        self.assertEqual(valid.blocked, [])
        outside = job.build(imported=self.design, registration=False,
                            offset_mm=(-45, 0))
        self.assertIn("cuts inside the sheet", {r.label for r in outside.rows if not r.ok})
