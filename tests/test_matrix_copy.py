"""Matrix Copy: where the copies go, and what the job built from them cuts."""

import contextlib
import dataclasses
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import cli, config, confirmation, corner_test, graphtec, importer, job, kerf, matrix_copy, template, transport
from cutline.matrix_copy import Options


def square(x, y, size, **fields):
    return template.CutPath(((x, y), (x + size, y), (x + size, y + size), (x, y + size)), True, **fields)


def drawing(*paths):
    return importer.Imported(paths, 200, 200, "part.svg", "mm")


PART = drawing(square(20, 30, 30, label="cut|#ff0000", shape=0), square(30, 40, 10, label="cut|#0000ff", shape=0))


def build(artwork=PART, copies=None, **options):
    return job.build(**{"imported": artwork, "copies": copies, "registration": False, "portrait": True,
                        "sheet": "Letter", **options})


def corners(paths):
    return [(round(min(x for x, _ in p.points), 6), round(min(y for _, y in p.points), 6)) for p in paths]


class MatrixCopyTests(unittest.TestCase):
    def test_a_grid_keeps_the_original_in_place_and_cuts_one_copy_after_another(self):
        built = build(copies=Options(2, 3, 5, 10))
        self.assertEqual(built.blocked, [])
        self.assertEqual(built.copies.count, 6)
        wanted = [(20 + column * 35 + inset, 30 + row * 40 + inset)
                  for row in range(3) for column in range(2) for inset in (0, 10)]
        self.assertEqual(corners(built.paths), wanted)
        # The stream was decoded and compared with these same paths.
        self.assertTrue(built.ok)
        self.assertGreater(len(built.stream), 5 * len(build().stream) - 5000)

    def test_fill_page_starts_at_the_margin_and_leaves_no_room_for_another(self):
        for size in (dict(sheet="Letter"), dict(sheet="A4", portrait=False), dict(sheet="A4", portrait=None)):
            with self.subTest(size=size):
                built = build(copies=Options(gap_x=4, gap_y=2, fill=True, margin=6), **size)
                self.assertEqual(built.blocked, [])
                width, height = built.grid.sheet_w_mm, built.grid.sheet_h_mm
                self.assertEqual(corners(built.paths)[0], (6, 6))
                right = max(x for path in built.paths for x, _ in path.points)
                bottom = max(y for path in built.paths for _, y in path.points)
                self.assertLessEqual(right, width - 6)
                self.assertLessEqual(bottom, height - 6)
                self.assertGreater(right + 4 + 30, width - 6)
                self.assertGreater(bottom + 2 + 30, height - 6)

    def test_an_exact_fit_is_not_lost_to_rounding(self):
        self.assertEqual(matrix_copy.fits(0.3, 0.1, 0), 3)
        self.assertEqual(matrix_copy.fits(35.0, 30, 5), 1)
        self.assertEqual(matrix_copy.fits(65.0, 30, 5), 2)
        self.assertEqual(matrix_copy.fits(29.9, 30, 5), 0)

    def test_the_sheet_is_the_one_the_job_uses(self):
        page = dataclasses.replace(PART, page_size_mm=(300.0, 250.0))
        for options in (dict(sheet="A4", portrait=None), dict(sheet="Letter", portrait=False),
                        dict(engine="centered", portrait=None), dict(use_document_page=True, imported=page),
                        dict(sheet="Letter", portrait=None, mark_insets_mm=(5, 6, 7, 8))):
            with self.subTest(options=options):
                options = {"imported": PART, "registration": False, **options}
                grid = job.build(**options).grid
                self.assertEqual(job.sheet_size_mm(**options), (grid.sheet_w_mm, grid.sheet_h_mm))

    def test_groups_cut_every_copy_of_the_first_before_the_second(self):
        from cutline.actions import Assignment, CURRENT_SETTINGS
        built = build(copies=Options(2, 1), send_mode="line", assignments=(
            Assignment("#0000ff", CURRENT_SETTINGS), Assignment("#ff0000", CURRENT_SETTINGS)))
        self.assertEqual(built.blocked, [])
        self.assertEqual([len(group.paths) for group in built.action_groups], [2, 2])
        self.assertEqual(corners(built.paths), [(30, 40), (65, 40), (20, 30), (55, 30)])

    def test_kerf_treats_the_hole_of_each_copy_as_a_hole(self):
        setting = {1: kerf.Setting(1.0)}
        single = build(holder_kerf=setting)
        built = build(copies=Options(2, 1), holder_kerf=setting)
        self.assertEqual(built.blocked, [])

        def sizes(paths):
            return sorted(round(max(x for x, _ in p.points) - min(x for x, _ in p.points), 3) for p in paths)

        self.assertNotEqual(sizes(single.paths), [10, 30])
        self.assertEqual(sizes(built.paths), sorted(2 * sizes(single.paths)))

    def test_skip_numbers_run_on_through_the_copies(self):
        built = build(copies=Options(2, 1), skip=(2,))   # the second copy's outline
        self.assertEqual(corners(built.paths), [(20, 30), (30, 40), (65, 40)])

    def test_a_corner_test_keeps_clear_of_every_copy(self):
        built = build(copies=Options(fill=True, gap_x=0, gap_y=0, margin=4))
        sample = corner_test.build(built, PART)
        self.assertFalse(any(sample.rect.overlaps(card) for card in built.grid.cards))

    def test_the_window_says_how_many_fit_and_refuses_the_rest(self):
        letter = (215.9, 279.4)
        self.assertTrue(matrix_copy.preview(PART, Options(5, 7), letter)[3])
        _copied, _layout, text, usable = matrix_copy.preview(PART, Options(6, 7), letter)
        self.assertFalse(usable)
        self.assertIn("5 × 7", text)

    def test_a_total_spreads_over_sheets_that_each_check_out(self):
        jobs = [build(copies=Options(2, 3, total=14, sheet=sheet)) for sheet in (1, 2, 3)]
        self.assertEqual([job.blocked for job in jobs], [[], [], []])
        self.assertEqual([len(job.paths) // 2 for job in jobs], [6, 6, 2])
        self.assertEqual(jobs[0].stream, jobs[1].stream, "a full sheet is the same whichever it is")
        self.assertEqual(corners(jobs[2].paths), corners(jobs[0].paths)[:4])
        with self.assertRaisesRegex(ValueError, "no sheet 4"):
            build(copies=Options(2, 3, total=14, sheet=4))
        self.assertEqual(build(copies=Options(2, 3, total=12)).copies.sheets, 2, "an exact fit adds no empty sheet")
        self.assertEqual(len(build(copies=Options(2, 3, total=4)).paths), 8)

    def test_the_next_sheet_follows_and_the_last_goes_back_to_the_first(self):
        options = Options(2, 3, total=14)
        for sheet, following in ((1, 2), (2, 3), (3, 1)):
            layout = build(copies=dataclasses.replace(options, sheet=sheet)).copies
            self.assertEqual(matrix_copy.next_sheet(options, layout).sheet, following)
        self.assertIsNone(matrix_copy.next_sheet(Options(2, 3), build(copies=Options(2, 3)).copies))

    def test_a_grid_too_wide_for_the_sheet_is_refused_from_any_sheet(self):
        # The last sheet holds one copy, which fits; the sheets before it do not.
        for sheet in (1, 2):
            self.assertFalse(matrix_copy.preview(PART, Options(9, 1, total=10, sheet=sheet), (215.9, 279.4))[3])

    def test_only_a_later_sheet_asks_for_the_sheet_to_be_loaded(self):
        def asked(sheet, scan_only=False):
            return confirmation.build_send_confirmation(build(copies=Options(2, 3, total=14, sheet=sheet)), ("usb", None),
                                                        scan_only=scan_only, tested_presets=())
        self.assertEqual((asked(1).title, asked(1).confirm_label), ("Cut sheet 1 of 3?", "Cut"))
        self.assertIn("load sheet 2", asked(2).lead)
        self.assertEqual(asked(3).confirm_label, "Sheet Is Loaded, Cut")
        self.assertNotIn("next sheet", asked(3).lead)

    def test_settings_that_cannot_be_cut_are_refused(self):
        line = drawing(template.CutPath(((10, 10), (60, 10)), False))
        busy = drawing(template.CutPath(tuple((10 + n % 2, 10 + n / 1e4) for n in range(50_000)), False))
        for artwork, options in ((PART, Options(0, 2)), (PART, Options(gap_x=-1)), (PART, Options(gap_y=float("nan"))),
                                 (PART, Options(fill=True, margin=95)), (PART, Options(100, 100)),
                                 (PART, Options(1, 1, total=101)), (PART, Options(total=-1)), (PART, Options(sheet=0)),
                                 (line, Options(gap_y=0, fill=True)), (busy, Options(3, 3)), (drawing(), Options())):
            with self.subTest(options=options), self.assertRaises(ValueError):
                build(artwork, options)
        with self.assertRaisesRegex(ValueError, "opened cut file or a design"):
            build(None, Options())
        self.assertEqual(build(busy, Options(1, 1)).copies.count, 1, "one copy is the job as it was")

    def test_the_command_line_cuts_copies(self):
        def cut(*args, send=("--dry-run",)):
            printed = io.StringIO()
            with TemporaryDirectory() as folder, mock.patch.object(cli, "_console", None), \
                    mock.patch.object(config, "CONFIG_DIR", Path(folder)), \
                    contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
                source = Path(folder, "part.svg")
                source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" '
                                  'viewBox="0 0 100 100"><path d="M10 10h20v30h-20z" stroke="red" fill="none"/></svg>')
                try:
                    code = cli.main(["cut", *send, "--from", str(source), *args])
                except SystemExit as error:
                    code = error.code
            return code, printed.getvalue()

        code, text = cut("--no-registration", "--copies", "3x2", "--copy-gap", "5", "8")
        self.assertEqual(code, 0, text)
        self.assertIn("6 copies, 3 × 2", text)
        code, text = cut("--no-registration", "--copies", "fill", "--copy-margin", "10", "--skip", "5")
        self.assertEqual(code, 0, text)
        code, text = cut("--no-registration", "--copies", "2x2", "--copy-total", "6", "--copy-sheet", "2")
        self.assertEqual(code, 0, text)
        self.assertIn("Sheet 2 of 2: 2 copies", text)
        for refused in (("--copies", "3x2"), ("--copy-gap", "5"), ("--no-registration", "--copies", "3x"),
                        ("--no-registration", "--copies", "2x2", "--copy-margin", "5"),
                        ("--no-registration", "--copies", "2x2", "--copy-sheet", "2"), ("--copy-total", "4"),
                        ("--no-registration", "--copies", "2x2", "--copy-total", "6", "--copy-sheet", "3"),
                        ("--no-registration", "--copies", "2x2", "--skip", "4")):
            with self.subTest(refused=refused):
                self.assertNotEqual(cut(*refused)[0], 0)

        cutter = mock.MagicMock(device=graphtec.device_by_name("Silhouette Cameo 4"), can_read=True)
        cutter.__enter__.return_value = cutter
        cutter.status.return_value, cutter.run.return_value = "ready", 99
        with mock.patch.object(transport, "open_transport", return_value=cutter):
            for sheet, following in (("1", True), ("2", False)):
                cutter.run.reset_mock()
                code, text = cut("--no-registration", "--copies", "2x2", "--copy-total", "6", "--copy-sheet", sheet,
                                 send=("-y",))
                self.assertEqual((code, cutter.run.call_count), (0, 1), "a run cuts one sheet")
                self.assertEqual("--copy-sheet 2" in text, following, text)


if __name__ == "__main__":
    unittest.main()
