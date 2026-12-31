"""The actual transport plan must be the stream that was verified."""
import contextlib
import io
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock

from cutline import calibration, cli, config, corner_test, graphtec, importer, job, presets, testcut, verify

try:
    from cutline import gui
except ImportError:
    gui = None


def setUpModule():
    # Every registered job reads the saved Scan start offset. These tests are about what a job sends,
    # so none of them may depend on what this machine has saved.
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    patcher = mock.patch.object(config, "CONFIG_DIR", Path(folder.name))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestRegistrationOnly(unittest.TestCase):
    def test_four_card_scan_is_the_two_captured_studio_writes(self):
        capture = Path(__file__).resolve().parent / "fixtures/usb/cameo4-studio-registration-2026-11-17.tsv"
        packets = [line.split() for line in capture.read_text().splitlines()[1:]]
        writes = [bytes.fromhex(data) for _, endpoint, data in packets
                  if endpoint == "0x01" and bytes.fromhex(data).startswith((b"TG1", b"TB52"))]
        self.assertEqual(len(writes), 2)
        built = graphtec.CutJob(graphtec.device_by_name("Silhouette Cameo 4"),
                                graphtec.CutSettings(), origin_mm=(10, 10),
                                reg_width_mm=259.4, reg_length_mm=195.9,
                                mark_shape_mm=(8.0264, 1))
        for steps in (built.plan([]), built.plan_matrix([(built.settings, [])])):
            self.assertEqual([s.data for s in steps[:2]], writes)
            self.assertEqual(steps[2].expect, graphtec.RESP_REGMARK_OK)
            self.assertEqual(steps[3].data, graphtec.frame((r"\0,0", "Z3918,5188")))

    def test_registration_only_has_the_same_scan_and_no_cut_paths(self):
        checked = job.build(offset_mm=(0, 0))
        steps = checked.registration_steps()
        self.assertFalse(checked.blocked)
        self.assertEqual(steps, checked.steps[:len(steps)])
        self.assertEqual(steps[-1].expect, graphtec.RESP_REGMARK_OK)
        self.assertFalse(any(step.note == "cut paths" for step in steps))
        self.assertEqual(job.build(registration=False).registration_steps(), ())

    def test_manual_registration_is_checked_and_waits_for_the_scan_result(self):
        checked = job.build(auto_search=False, offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        self.assertIn(b"TB23,3918,5188\x03", checked.stream)
        self.assertEqual(checked.registration_steps()[-1].expect, graphtec.RESP_REGMARK_OK)
        self.assertNotIn(b"TB123,", writes(checked.registration_steps()))
        self.assertNotIn(b"TB124,", writes(checked.registration_steps()))
        broken = checked.stream.replace(b"TB23,", b"TB123,")
        ok, rows = verify.expectations_met(
            broken, checked.grid, checked.marks, checked.settings, checked.device,
            auto_search=False)
        self.assertFalse(ok)
        self.assertIn("scan command", {row.label for row in rows if not row.ok})

    def test_search_start_is_verified_against_the_captured_letter_window(self):
        checked = job.build(offset_mm=(0, 0), blade_options={"track_enhancing": False})
        self.assertEqual(checked.blocked, [])
        self.assertIn(b"TB123,3918,5188,118,118\x03", checked.stream)
        broken = checked.stream.replace(b"TB123,3918,5188,118,118", b"TB123,3918,5188,118,218")
        ok, rows = verify.expectations_met(
            broken, checked.grid, checked.marks, checked.settings, checked.device)
        self.assertFalse(ok)
        self.assertIn("scan search start", {row.label for row in rows if not row.ok})

    def test_a_scan_start_offset_moves_where_the_scan_starts_and_nothing_else(self):
        plain = job.build(offset_mm=(0, 0), blade_options={"track_enhancing": False})
        moved = job.build(offset_mm=(0, 0), blade_options={"track_enhancing": False},
                          scan_offset_mm=(12.5, 3))
        self.assertEqual(moved.blocked, [])
        self.assertEqual(moved.scan_offset_mm, (12.5, 3))
        # 12.5 mm to the right and 3 mm down the sheet from Studio's 5.9, 5.9: the command is (down, right).
        self.assertIn(b"TB123,3918,5188,178,368\x03", moved.stream)
        self.assertEqual(moved.stream.replace(b"TB123,3918,5188,178,368", b"TB123,3918,5188,118,118"),
                         plain.stream)
        # The check knows the offset: a stream that scans from the old place is refused.
        ok, rows = verify.expectations_met(
            plain.stream, moved.grid, moved.marks, moved.settings, moved.device, scan_offset_mm=(12.5, 3))
        self.assertFalse(ok)
        self.assertEqual({row.label for row in rows if not row.ok},
                         {"registration mat setup", "scan search start"})

    def test_a_scan_start_offset_is_added_to_the_start_the_marks_give_and_stops_at_the_edge(self):
        args = dict(origin_mm=(15, 19), reg_width_mm=245, reg_length_mm=169, mark_shape_mm=(5, 0.5))
        device, settings = graphtec.device_by_name("Silhouette Cameo 4"), graphtec.CutSettings()
        plain = graphtec.CutJob(device, settings, **args)
        self.assertIn(graphtec.frame("TB123,3380,4900,180,100"), plain.stream([]))
        right = graphtec.CutJob(device, settings, scan_offset_mm=(4, 0), **args)
        self.assertIn(graphtec.frame("TB123,3380,4900,180,180"), right.stream([]))
        # A start that would be off the left or the top of the mat stops at 0.
        back = graphtec.CutJob(device, settings, scan_offset_mm=(-20, -20), **args)
        self.assertIn(graphtec.frame("TB123,3380,4900,0,0"), back.stream([]))
        # The head is parked on the mark by hand: there is no start to move.
        manual = graphtec.CutJob(device, settings, auto_search=False, scan_offset_mm=(4, 6), **args)
        self.assertEqual(manual.stream([]), graphtec.CutJob(device, settings, auto_search=False, **args).stream([]))

    def test_the_saved_scan_start_offset_is_every_registered_jobs_and_one_given_for_a_job_wins(self):
        options = dict(offset_mm=(0, 0), blade_options={"track_enhancing": False})
        with mock.patch.object(config, "scan_offset", return_value=(12.5, -3.0)):
            standing = job.build(**options)
            given = job.build(scan_offset_mm=(0, 0), **options)
            manual = job.build(auto_search=False, **options)
            unregistered = job.build(registration=False, **options)
            corner = corner_test.build(standing)
            squares = testcut.build(standing.device, standing.settings, registration=True)
        self.assertEqual(standing.blocked, [])
        self.assertEqual(standing.scan_offset_mm, (12.5, -3.0))
        self.assertIn(b"TB123,3918,5188,58,368\x03", standing.stream)
        self.assertIn("Mark scan starts 12.5 mm right and 3 mm up from default (Scan start offset).",
                      standing.warnings)
        self.assertIn(b"TB123,3918,5188,118,118\x03", given.stream)
        # Nothing is said where no scan start is sent: the head is parked by hand, or there is no scan.
        for quiet in (given, manual, unregistered):
            self.assertFalse([line for line in quiet.warnings if "Scan start offset" in line])
        # The corner test is cut into the same sheet, so its scan is the job's it was made from:
        # the saved one here, and the one a single cut was given when it was given one.
        self.assertIn(b"TB123,3918,5188,58,368\x03", corner.job.stream)
        with mock.patch.object(config, "scan_offset", return_value=(12.5, -3.0)):
            once = corner_test.build(job.build(scan_offset_mm=(5, 0), **options))
        self.assertIn(b"TB123,3918,5188,118,218\x03", once.job.stream)
        # The test squares' marks give a start of 0, 0: 12.5 mm right of it, and no further up than the edge.
        self.assertIn(b"TB123,5188,3918,0,250\x03", squares.stream)
        self.assertIn(b"TB123,5188,3918,0,0\x03",
                      testcut.build(standing.device, standing.settings, registration=True,
                                    scan_offset_mm=(0, 0)).stream)

    def test_a_scan_start_offset_moves_the_scan_of_a_cameo_5_alpha_with_three_marks_and_with_four(self):
        for pattern, command in (("three", b"TB123"), ("four", b"TB124")):
            with self.subTest(pattern=pattern):
                options = dict(cutter="Silhouette Cameo 5 Alpha", pattern=pattern, offset_mm=(0, 0))
                plain = job.build(scan_offset_mm=(0, 0), **options)
                moved = job.build(scan_offset_mm=(12.5, 3), **options)
                self.assertEqual((plain.blocked, moved.blocked), ([], []))
                # Its marks sit 10 mm in, so its scan starts at the corner of the mat: 0, 0.
                self.assertIn(command + b",3918,5188,0,0\x03", plain.stream)
                self.assertIn(command + b",3918,5188,60,250\x03", moved.stream)
                self.assertEqual(moved.stream.replace(command + b",3918,5188,60,250", command + b",3918,5188,0,0"),
                                 plain.stream)
                self.assertIn("Mark scan starts 12.5 mm right and 3 mm down from default "
                              "(Scan start offset).", moved.warnings)
                ok, rows = verify.expectations_met(plain.stream, moved.grid, moved.marks, moved.settings,
                                                   moved.device, scan_offset_mm=(12.5, 3))
                self.assertFalse(ok)
                self.assertEqual({row.label for row in rows if not row.ok}, {"scan search start"})

    def test_a_scan_start_offset_that_the_edge_of_the_mat_stops_says_where_the_scan_really_starts(self):
        options = dict(cutter="Silhouette Cameo 5 Alpha", offset_mm=(0, 0))
        # From the corner of the mat there is no further left or up to go.
        stopped = job.build(scan_offset_mm=(-5, -5), **options)
        self.assertEqual(stopped.stream, job.build(scan_offset_mm=(0, 0), **options).stream)
        self.assertIn("Scan start offset (5 mm left and 5 mm up) has no effect; scan already starts at "
                      "the mat edge.", stopped.warnings)
        part = job.build(scan_offset_mm=(-5, 12), **options)
        self.assertIn(b"TB123,3918,5188,240,0\x03", part.stream)
        self.assertIn("Mark scan clamped to 12 mm down (requested 5 mm left and 12 mm down); "
                      "cannot start off the mat edge.", part.warnings)
        # An offset typed to more decimals than the settings file keeps is still the offset that was applied.
        fine = job.build(scan_offset_mm=(12.3456, 0), **options)
        self.assertIn("Mark scan starts 12.3456 mm right from default (Scan start offset).", fine.warnings)
        self.assertFalse([line for line in part.warnings + stopped.warnings if "(Scan start offset)" in line])

    def test_a_stream_that_leaves_the_scan_start_offset_out_is_caught_by_the_job_that_built_it(self):
        # The cutter's stream and its check work the start out separately. Break the stream's side.
        with mock.patch.object(graphtec, "scan_start_mm", side_effect=lambda base_mm, scan_offset_mm: base_mm):
            checked = job.build(cutter="Silhouette Cameo 5 Alpha", offset_mm=(0, 0), scan_offset_mm=(7, 0))
            with self.assertRaisesRegex(ValueError, "does not start its mark scan where Scan start offset puts it"):
                testcut.build(checked.device, checked.settings, registration=True, scan_offset_mm=(7, 0))
        self.assertIn(b"TB123,3918,5188,0,0\x03", checked.stream)
        self.assertTrue(checked.blocked)
        self.assertIn("scan search start", {row.label for row in checked.rows if not row.ok})

    def test_cut_takes_a_scan_start_offset_for_one_cut_and_refuses_one_out_of_range(self):
        def cut(*offset):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try:
                    code = cli.main(["cut", "--dry-run", "--cutter", "Silhouette Cameo 5 Alpha", *offset])
                except SystemExit as stop:
                    code = stop.code
            return code, out.getvalue()

        with mock.patch.object(config, "scan_offset", return_value=(20.0, 0.0)):
            saved = cut()
            for_this_cut = cut("--scan-offset", "12.5", "3")
            none_for_this_cut = cut("--scan-offset", "0", "0")
            too_far = cut("--scan-offset", "500", "0")
        self.assertEqual((saved[0], for_this_cut[0], none_for_this_cut[0], too_far[0]), (0, 0, 0, 1))
        self.assertIn("Mark scan starts 20 mm right from default (Scan start offset).", saved[1])
        self.assertIn("Mark scan starts 12.5 mm right and 3 mm down from default (Scan start offset).",
                      for_this_cut[1])
        self.assertNotIn("Scan start offset", none_for_this_cut[1])
        self.assertIn("Set each scan start offset from -50 to 100 mm.", too_far[1])

    def test_a_scan_start_offset_that_is_not_a_distance_is_refused(self):
        device, settings = graphtec.device_by_name("Silhouette Cameo 4"), graphtec.CutSettings()
        for bad in ((float("nan"), 0), (0, float("inf")), (graphtec.SCAN_OFFSET_MM.high + 1, 0),
                    (0, graphtec.SCAN_OFFSET_MM.low - 1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                graphtec.CutJob(device, settings, scan_offset_mm=bad)

    def test_legacy_force_and_full_sheet_window_work_without_registration(self):
        checked = job.build(cutter="Silhouette Cameo 2", registration=False, force=33,
                            offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        self.assertIn(graphtec.frame("FX33"), checked.stream)
        self.assertNotIn(graphtec.frame("FX33,1"), checked.stream)
        self.assertIn(graphtec.frame(("FN0", "TB50,0")), checked.stream)
        self.assertIn(graphtec.frame("Z4318,5588"), checked.stream)
        self.assertIsNone(checked.settings.depth)

    def test_report_prints_the_exact_captured_registration_writes(self):
        checked = job.build(sheet="Letter", portrait=False, mark_inset_mm=10,
                            mark_length_mm=8.0264, mark_thickness_mm=1,
                            blade_options={"track_enhancing": False})
        self.assertEqual(checked.registration_writes(), (
            "TG1 FN0 TB50,0 TB99",
            "TB52,2 TB51,161 TB53,20 TB55,1 TB123,3918,5188,118,118 TB99",
        ))
        self.assertEqual(job.build(registration=False).registration_writes(), ())



class TestSeparateInsets(unittest.TestCase):
    def test_a_card_sheet_cuts_from_marks_at_each_side_inset(self):
        same = job.build(sheet="Letter", portrait=False, mark_inset_mm=10)
        separate = job.build(sheet="Letter", portrait=False, mark_insets_mm=(8, 9, 10, 10))
        self.assertEqual(separate.blocked, [])
        self.assertEqual(separate.marks.origin_mm, (8, 9))
        self.assertAlmostEqual(separate.marks.reg_width_mm, 279.4 - 8 - 10)
        self.assertEqual(separate.grid.cards, same.grid.cards, "cards are laid out for the largest inset")

    def test_positional_registration_arguments_keep_their_meaning(self):
        checked = job.build("Letter", "standard", False, "scm", "Silhouette starting point",
                            "Silhouette Cameo 4", "rounded", None, 10, 8, 1, "three")
        self.assertEqual((checked.marks.length_mm, checked.marks.thickness_mm), (8, 1))
        self.assertFalse(checked.blocked)

    def test_the_cli_takes_four_separate_insets(self):
        with mock.patch.object(cli.job_mod, "build", wraps=cli.job_mod.build) as build, \
                mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["cut", "--dry-run", "--mark-insets", "8", "9", "10", "10"]), 0)
        self.assertEqual(build.call_args.kwargs["mark_insets_mm"], [8, 9, 10, 10])
        with mock.patch.object(cli.job_mod, "build", wraps=cli.job_mod.build) as build, \
                mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["cut", "--dry-run", "--layout-preset", "mtg-cameo-letter",
                                       "--mark-insets", "3", "3", "3", "3"]), 0)
        self.assertIsNone(build.call_args.kwargs["mark_insets_mm"], "a layout preset's printed marks win")


class TestMediaHandling(unittest.TestCase):
    def test_requested_long_mat_replaces_the_default_letter_sequence(self):
        chosen = job.build(mat="cameo-12x24", offset_mm=(0, 0))
        self.assertEqual(chosen.blocked, [])
        self.assertIn(graphtec.frame(("TG2", "FN0", "TB50,0", r"\0,0", "Z12192,6096")), chosen.stream)
        self.assertEqual(verify.decode(chosen.stream).scan_args_mm[-2:], (0, 0))
        short = job.build(mat="cameo-12x12", offset_mm=(0, 0))
        self.assertEqual(short.blocked, [])
        self.assertEqual(short.registration_writes(), job.build(offset_mm=(0, 0)).registration_writes())

    def test_matless_blank_sheet_explicitly_sets_the_device_boundary(self):
        checked = job.build(mat="none", registration=False, offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        self.assertIn(graphtec.frame(("TG0", "FN0", "TB50,0", r"\0,0", "Z60000,6096")), checked.stream)
        broken = checked.stream.replace(b"TG0", b"TG1")
        ok, rows = verify.expectations_met(broken, checked.grid, checked.marks,
                                           checked.settings, checked.device,
                                           registration=False, mat="none")
        self.assertFalse(ok)
        self.assertIn("cutting mat setup", {row.label for row in rows if not row.ok})

    def test_compatible_portrait_mat_allows_matching_sheet_and_refuses_wrong_size(self):
        checked = job.build(cutter="Silhouette Portrait 4", mat="portrait-8.5x12",
                            portrait=True, registration=False, offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        self.assertIn(graphtec.frame("TG11"), checked.stream)
        refused = job.build(mat="portrait-8.5x12", portrait=False, offset_mm=(0, 0))
        self.assertTrue(any("does not fit" in message for message in refused.blocked))
        legacy = job.build(cutter="Silhouette Cameo 2", mat="cameo-12x12", offset_mm=(0, 0))
        self.assertTrue(any("does not support software mat" in message for message in legacy.blocked))

    def test_return_to_start_verifies_the_correct_trailer_for_each_dialect(self):
        for cutter, trailer in (("Silhouette Cameo 4", ("L0", r"\0,0", "M0,0", "J0", "FN0", "TB50,0")),
                                ("Silhouette Cameo 2", ("H",))):
            with self.subTest(cutter=cutter):
                checked = job.build(cutter=cutter, end_position="start", offset_mm=(0, 0))
                self.assertEqual(checked.blocked, [])
                self.assertTrue(checked.stream.endswith(graphtec.frame(trailer)))
                broken = verify._corrupt_return_to_start(checked.stream)
                ok, rows = verify.expectations_met(
                    broken, checked.grid, checked.marks, checked.settings, checked.device,
                    end_position="start")
                self.assertFalse(ok)
                self.assertIn("return to start", {row.label for row in rows if not row.ok})


class TestStudioMediaControls(unittest.TestCase):
    def test_active_cutter_settings_detect_corrupted_wire_values(self):
        checked = job.build(force=27, speed=13, passes=2, depth=8,
                            blade_options={"acceleration": 2, "blade_diameter_mm": 1.15,
                                           "lift_head": False})
        self.assertFalse(checked.blocked)
        self.assertEqual(len(verify.decode(checked.stream).paths), 2 * len(checked.paths))
        for checked_command, corrupted in (("TJ2", "TJ1"), ("FC23,1,1", "FC24,1,1"),
                                           ("FE0,1", "FE1,1"), ("TF8,1", "TF7,1"),
                                           ("!13,1", "!13,2")):
            with self.subTest(command=checked_command):
                source = graphtec.frame(checked_command)
                self.assertIn(source, checked.stream)
                stream = checked.stream.replace(source, graphtec.frame(corrupted))
                ok, rows = verify.expectations_met(stream, checked.grid, checked.marks,
                                                   checked.settings, checked.device)
                self.assertFalse(ok)
                self.assertIn("active cutter settings", {row.label for row in rows if not row.ok})

    def test_zero_passes_is_rejected_instead_of_cutting_once(self):
        with self.assertRaisesRegex(ValueError, "at least one cutting pass"):
            job.build(passes=0)

    def test_cameo4_letter_keeps_the_working_registration_with_track_requested(self):
        requested = job.build(offset_mm=(0, 0), blade_options={"track_enhancing": True})
        off = job.build(offset_mm=(0, 0), blade_options={"track_enhancing": False})
        self.assertEqual(requested.blocked, [])
        self.assertTrue(requested.settings.track_enhancing)
        init, mat, pressure, rollers, *registered = requested.steps
        self.assertEqual(init.data, graphtec.CMD_ESC + graphtec.ESC_EOT)
        self.assertEqual(mat.note, "set up the cutting mat")
        self.assertEqual(pressure.data, graphtec.frame(("J1", "FX25,1")))
        self.assertEqual(rollers.data, graphtec.frame("FY0"))
        self.assertTrue(rollers.wait_ready)
        self.assertEqual(tuple(registered), off.steps)
        self.assertEqual(requested.registration_steps()[-1].expect, graphtec.RESP_REGMARK_OK)
        broken = requested.stream.replace(graphtec.frame("Z3918,5188"), b"")
        ok, rows = verify.expectations_met(broken, requested.grid, requested.marks,
                                           requested.settings, requested.device)
        self.assertFalse(ok)
        self.assertIn("registration mat setup", {row.label for row in rows if not row.ok})

    def test_track_enhancing_has_one_waited_roller_step_before_registration(self):
        checked = job.build(sheet="A4", offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        [enhance] = [step for step in checked.steps if step.data == graphtec.frame("FY0")]
        self.assertTrue(enhance.wait_ready)
        self.assertIn(enhance, checked.registration_steps())
        self.assertLess(checked.stream.index(b"FX"), checked.stream.index(b"FY0"))
        self.assertLess(checked.stream.index(b"FY0"), checked.stream.index(b"TB123"))
        disabled = job.build(sheet="A4", offset_mm=(0, 0), blade_options={"track_enhancing": False})
        self.assertNotIn(graphtec.frame("FY0"), disabled.stream)
        broken = verify._corrupt_track_enhancing(checked.stream)
        ok, rows = verify.expectations_met(broken, checked.grid, checked.marks,
                                           checked.settings, checked.device)
        self.assertFalse(ok)
        self.assertIn("track enhancing", {row.label for row in rows if not row.ok})

    def test_line_segment_overcut_uses_holder_and_disables_on_pen(self):
        settings = dict(sharpen_corners=True, lift_head=False, holder=2,
                        corner_start_mm=0.4, corner_end_mm=0.7)
        checked = job.build(blade_options=settings, offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        self.assertIn(graphtec.frame(("FE1,2", "FF4,0,2", "FF4,7,2")), checked.stream)
        broken = verify._corrupt_segment_overcut(checked.stream)
        ok, rows = verify.expectations_met(broken, checked.grid, checked.marks,
                                           checked.settings, checked.device)
        self.assertFalse(ok)
        self.assertIn("point overcut", {row.label for row in rows if not row.ok})
        pen = job.build(preset_name="Pen, no blade", blade_options={"sharpen_corners": True})
        self.assertEqual(pen.blocked, [])
        self.assertFalse(pen.settings.sharpen_corners)
        self.assertIn(graphtec.frame(("FE0,1", "FF0,0,1", "FF0,0,1")), pen.stream)

    def test_feed_distance_is_added_to_the_farthest_cut_and_verified(self):
        checked = job.build(end_feed_mm=4, offset_mm=(0, 0))
        self.assertEqual(checked.blocked, [])
        self.assertTrue(checked.stream.endswith(graphtec.frame(("M3810,0", "SO0"))))
        broken = verify._corrupt_feed_position(checked.stream)
        ok, rows = verify.expectations_met(broken, checked.grid, checked.marks,
                                           checked.settings, checked.device, end_feed_mm=4)
        self.assertFalse(ok)
        self.assertIn("feed position", {row.label for row in rows if not row.ok})
        with self.assertRaisesRegex(ValueError, "active feed window"):
            job.build(end_feed_mm=50, offset_mm=(0, 0))
        with self.assertRaisesRegex(ValueError, "Select Feed"):
            job.build(end_position="start", end_feed_mm=4)

    def test_a_shape_whose_lowest_point_starts_the_cut_is_not_refused(self):
        # Software Overcut leads in below the start corner, past the lowest point of the path.
        with tempfile.TemporaryDirectory() as folder:
            svg = Path(folder) / "triangle.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
                           'viewBox="0 0 279.4 215.9"><path d="M60,100 L80,60 L40,60 Z"/></svg>')
            drawing = importer.load(svg)
        self.assertEqual(job.build(imported=drawing).blocked, [])
        self.assertEqual(job.build(imported=drawing, end_feed_mm=4).blocked, [])

    def test_portrait_staged_passes_without_tracking_verify_each_group(self):
        checked = job.build(
            cutter="Silhouette Portrait 4",
            portrait=True,
            registration=False,
            passes=2,
            force=20,
            speed=4,
            depth=5,
            blade_options=dict(
                track_enhancing=False,
                light_passes=1,
                light_force=8,
                light_speed=6,
            ),
            offset_mm=(0, 0),
        )
        self.assertEqual(checked.blocked, [])
        self.assertEqual(checked.liveness_failures, [])
        states = verify._observed_motion_settings(verify.decode(checked.stream).commands)
        self.assertEqual([(s[1], s[2], s[3]) for s in states],
                         [(8, 6, 5)] * 6 + [(20, 4, 5)] * 6)

        multi = job.build(
            cutter="Silhouette Portrait 4",
            portrait=True,
            registration=False,
            passes=3,
            force=20,
            speed=4,
            depth=5,
            blade_options=dict(
                track_enhancing=False,
                pass_stages=(graphtec.PassStage(8, 6, 2), graphtec.PassStage(14, 5, 4)),
            ),
            offset_mm=(0, 0),
        )
        self.assertEqual(multi.blocked, [])
        self.assertEqual(multi.liveness_failures, [])
        multi_states = verify._observed_motion_settings(verify.decode(multi.stream).commands)
        self.assertEqual([(s[1], s[2], s[3]) for s in multi_states],
                         [(8, 6, 2)] * 6 + [(14, 5, 4)] * 6 + [(20, 4, 5)] * 6)


class TestCliPassStages(unittest.TestCase):
    def cut_settings(self, *args):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(cli, "say"):
            dump = Path(folder) / "cut.bin"
            self.assertEqual(cli.main(["cut", "--dry-run", "--dump", str(dump), *args]), 0)
            commands = verify.decode(dump.read_bytes()).commands
        return [state[1:4] for state in verify._observed_motion_settings(commands)]

    def test_all_stages_cut_the_eight_cards_in_order_at_their_own_settings(self):
        settings = self.cut_settings("--pass-stage", "8,6,2", "--pass-stage", "16,4,4,2",
                                     "--pass-stage", "28,3,6,3")
        self.assertEqual(settings, [(8, 6, 2)] * 8 + [(16, 4, 4)] * 16 + [(28, 3, 6)] * 24)

    def test_manual_blade_and_holder_two_send_no_depth_on_any_pass(self):
        manual = self.cut_settings("--pass-stage", "8,6,-1", "--pass-stage", "20,4,-1")
        second = self.cut_settings("--holder", "2", "--pass-stage", "8,6,2", "--pass-stage", "20,4,5")
        self.assertEqual(manual, [(8, 6, None)] * 8 + [(20, 4, None)] * 8)
        self.assertEqual(second, manual)

    def test_pass_stages_refuse_invalid_or_conflicting_settings(self):
        valid = self.cut_settings("--pass-stage", "8,6,2", "--pass-stage", "1,2,3,49")
        self.assertEqual(valid, [(8, 6, 2)] * 8 + [(1, 2, 3)] * (49 * 8))
        for extra in (("--pass-stage", "1,2"), ("--pass-stage", "1,2,3,4,5"),
                      ("--pass-stage", "x,2,3"), ("--pass-stage", "0,2,3"),
                      ("--pass-stage", "1,31,3"), ("--pass-stage", "1,2,11"),
                      ("--pass-stage", "1,2,3,0"), ("--pass-stage", "1,2,3,50"),
                      ("--pass-stage", "1,2,-1"), ("--passes", "2"), ("--force", "3"),
                      ("--speed", "3"), ("--depth", "0"), ("--light-passes", "0"),
                      ("--light-force", "1"), ("--light-speed", "1"), ("--light-depth", "0")):
            with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as refused:
                    cli.main(["cut", "--dry-run", "--pass-stage", "8,6,2", *extra])
                self.assertEqual(refused.exception.code, 2)

    def test_automatic_stage_depth_is_resolved_before_a_final_depth_override(self):
        presets.save(presets.Preset("First depth", "", "derived", dict(
            force=24, speed=3, depth=2, passes=2, pass_stages=(graphtec.PassStage(10, 5),))))
        changed = self.cut_settings("--preset", "First depth", "--depth", "8")
        self.assertEqual(changed, [(10, 5, 2)] * 8 + [(24, 3, 8)] * 8)

    def test_total_passes_adjust_the_last_stage_but_a_new_schedule_replaces_the_saved_one(self):
        presets.save(presets.Preset("Staged", "", "derived", dict(
            force=24, speed=3, depth=6, passes=3, pass_stages=(graphtec.PassStage(10, 5, 2),))))
        base = ("--preset", "Staged")
        self.assertEqual(self.cut_settings(*base), [(10, 5, 2)] * 8 + [(24, 3, 6)] * 16)
        self.assertEqual(self.cut_settings(*base, "--pass-stage", "12,4,3"), [(12, 4, 3)] * 8)
        changed = self.cut_settings(*base, "--passes", "4", "--force", "20", "--depth", "-1")
        self.assertEqual(changed, [(10, 5, None)] * 8 + [(20, 3, None)] * 24)
        plain = self.cut_settings(*base, "--light-passes", "0", "--passes", "1")
        self.assertEqual(plain, [(24, 3, 6)] * 8)
        legacy = self.cut_settings(*base, "--passes", "2", "--light-passes", "1",
                                   "--light-force", "6", "--light-speed", "7", "--light-depth", "1")
        self.assertEqual(legacy, [(6, 7, 1)] * 8 + [(24, 3, 6)] * 8)


class ImmediateThread:
    def __init__(self, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


def writes(steps):
    return b''.join(s.data for s in steps if s.kind == 'write')


class TestCliCheckedPlan(unittest.TestCase):
    def test_transport_plan_preserves_calibration(self):
        j = job.build(offset_mm=(0.35, -0.2))
        self.assertFalse(j.blocked)
        self.assertEqual(writes(cli._plan(j)), j.stream)

    def test_transport_plan_preserves_registration_off(self):
        j = job.build(registration=False, offset_mm=(0, 0))
        self.assertFalse(j.blocked)
        self.assertEqual(writes(cli._plan(j)), j.stream)


class TestCliLightDepth(unittest.TestCase):
    def test_the_command_line_takes_a_light_depth_and_passes_it_on(self):
        with mock.patch.object(cli, "say") as say, mock.patch.object(cli, "warn"):
            code = cli.main(["cut", "--dry-run", "--passes", "2", "--depth", "6",
                             "--light-passes", "1", "--light-depth", "2"])
        lines = [str(call.args[0]) for call in say.call_args_list if call.args]
        self.assertFalse(code, lines)
        light = [line for line in lines if "light passes" in line]
        full = [line for line in lines if "full passes" in line]
        self.assertEqual((len(light), len(full)), (1, 1), lines)
        self.assertIn("AutoBlade 2", light[0])
        self.assertIn("AutoBlade 6", full[0])
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as refused:
            cli.main(["cut", "--dry-run", "--passes", "2", "--depth", "6", "--light-passes", "1", "--light-depth", "11"])
        self.assertEqual(refused.exception.code, 2)


@unittest.skipUnless(gui is not None, 'PyGObject is not installed')
class TestGuiCheckedPlan(unittest.TestCase):
    def send(self, checked, scan_only=False):
        window = types.SimpleNamespace(job=checked, _sending=False, _checking_status=False, pdf_bundle=None,
            cut_button=mock.Mock(), scan_button=mock.Mock(), scan_result=mock.Mock(),
            r_auto=mock.Mock(), toast=mock.Mock(),
            rebuild=mock.Mock(), _send_done=mock.Mock(), update_send_actions=mock.Mock(),
            lock_job_controls=mock.Mock(), active_job=None,
            _connection=lambda: ("auto", (1, 2)), selected_cutter=lambda: gui.cutters.AUTO, guide=mock.Mock(),
            verified_wireless=None, matrix_copy=None, finish_copy_sheet=mock.Mock())
        # The window queues its callbacks through its own _idle; here they go to the stand-in for idle_add.
        window._idle = lambda callback, *args: gui.GLib.idle_add(callback, *args)
        window.wireless_ready = lambda: gui.Window.wireless_ready(window)
        window.r_auto.get_active.return_value = True
        transport = mock.MagicMock()
        transport.__enter__.return_value = transport
        transport.status.return_value = 'ready'
        with mock.patch.object(gui.threading, 'Thread', ImmediateThread), \
             mock.patch.object(gui.cutters.transport, 'usb_endpoints', return_value=[(checked.device, '', (1, 2))]), \
             mock.patch.object(gui.transport, 'open_transport', return_value=transport), \
             mock.patch.object(gui.GLib, 'idle_add'):
            gui.Window._cut_response(window, None, 'cut', checked, window._connection(), scan_only=scan_only)
        return transport

    def test_actual_send_preserves_calibration(self):
        j = job.build(offset_mm=(0.35, -0.2))
        transport = self.send(j)
        self.assertEqual(writes(transport.run.call_args.args[0]), j.stream)

    def test_actual_send_preserves_registration_off(self):
        j = job.build(registration=False, offset_mm=(0, 0))
        transport = self.send(j)
        self.assertEqual(writes(transport.run.call_args.args[0]), j.stream)

    def test_test_scan_runs_only_the_verified_registration_prefix(self):
        j = job.build(offset_mm=(0, 0))
        transport = self.send(j, scan_only=True)
        self.assertEqual(transport.run.call_args.args[0], j.registration_steps())
        self.assertFalse(any(step.note == "cut paths" for step in transport.run.call_args.args[0]))

    def test_response_rechecks_a_blocked_job(self):
        j = job.build(cutter='Silhouette Portrait', offset_mm=(0, 0))
        self.assertTrue(j.blocked)
        transport = self.send(j)
        transport.run.assert_not_called()


def _cut_box(stream):
    """(left, top, right, bottom) in mm of every cut a stream sends."""
    points = [point for path in verify.decode(stream).paths for point in path]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return tuple(round(value, 2) for value in (min(xs), min(ys), max(xs), max(ys)))


def _failing(stream, built, **check):
    ok, rows = verify.expectations_met(stream, built.grid, built.marks, built.settings, built.device,
                                       registration=False, **check)
    return {row.label for row in rows if not row.ok}


class TestCutStartShift(unittest.TestCase):
    """Cut start offset and Minimum start height: where a cut that scans no marks is put."""
    options = dict(offset_mm=(0, 0), blade_options={"track_enhancing": False})

    def test_a_cut_start_offset_moves_every_cut_of_an_unregistered_job_by_that_much(self):
        plain = job.build(registration=False, **self.options)
        moved = job.build(registration=False, start_offset_mm=(3, 5), **self.options)
        self.assertEqual((plain.blocked, moved.blocked), ([], []))
        self.assertEqual((plain.start_shift_mm, moved.start_shift_mm), ((0.0, 0.0), (3.0, 5.0)))
        before, after = verify.decode(plain.stream).paths, verify.decode(moved.stream).paths
        self.assertEqual(len(before), len(after))
        for was, now in zip(before, after):
            self.assertEqual([(round(x + 3, 2), round(y + 5, 2)) for x, y in was],
                             [(round(x, 2), round(y, 2)) for x, y in now])
        self.assertIn("The cuts start 3 mm right and 5 mm down of their usual place (Cut start offset).",
                      moved.warnings)
        self.assertFalse([line for line in plain.warnings if "Cut start offset" in line])
        # It is added to the calibration offset, which the preview draws and which stays the job's own.
        calibrated = job.build(registration=False, start_offset_mm=(3, 5),
                               **dict(self.options, offset_mm=(1, 2)))
        self.assertEqual(calibrated.offset_mm, (1, 2))
        self.assertEqual(_cut_box(calibrated.stream)[:2],
                         tuple(round(edge + move, 2) for edge, move in zip(_cut_box(plain.stream), (4, 7))))
        # The check knows the move: a stream cut in the old place is refused, and so is a moved one
        # that nothing asked for.
        self.assertTrue(_failing(plain.stream, moved, start_shift_mm=(3, 5), start_offset_mm=(3, 5)))
        self.assertTrue(_failing(moved.stream, plain))
        self.assertEqual(_failing(moved.stream, moved, start_shift_mm=(3, 5), start_offset_mm=(3, 5)), set())
        self.assertEqual((moved.start_offset_mm, moved.min_start_y_mm), ((3.0, 5.0), 0.0))

    def test_a_minimum_start_height_moves_a_job_down_whole_and_only_as_far_as_it_needs(self):
        plain = job.build(registration=False, **self.options)
        left, top, right, bottom = _cut_box(plain.stream)
        self.assertLess(top, 30)
        low = job.build(registration=False, min_start_y_mm=30, **self.options)
        self.assertEqual(low.blocked, [])
        self.assertEqual(_cut_box(low.stream), (left, 30.0, right, round(bottom + 30 - top, 2)))
        self.assertEqual((low.start_offset_mm, low.min_start_y_mm), ((0.0, 0.0), 30.0))
        self.assertIn(f"The job is moved {round(30 - top, 2):g} mm down so that its first cut starts 30 mm from "
                      "the top (Minimum start height).", low.warnings)
        # A job that already starts lower is the job it was, and says nothing.
        lower = job.build(registration=False, min_start_y_mm=top - 1, **self.options)
        self.assertEqual(lower.stream, plain.stream)
        self.assertFalse([line for line in lower.warnings if "Minimum start height" in line])
        # The offset is applied first: the minimum adds only what is still missing, or nothing.
        short = job.build(registration=False, start_offset_mm=(0, 5), min_start_y_mm=30, **self.options)
        self.assertEqual(_cut_box(short.stream)[1], 30.0)
        self.assertIn(f"The job is moved {round(25 - top, 2):g} mm down so that its first cut starts 30 mm from "
                      "the top (Minimum start height).", short.warnings)
        past = job.build(registration=False, start_offset_mm=(0, 30), min_start_y_mm=40, **self.options)
        self.assertEqual(past.blocked, [])
        self.assertEqual(_cut_box(past.stream)[1], round(top + 30, 2))
        self.assertFalse([line for line in past.warnings if "Minimum start height" in line])

    def test_the_minimum_moves_the_job_within_its_sheet_and_the_offset_moves_the_sheet(self):
        plain = job.build(registration=False, **self.options)
        top, bottom, sheet = _cut_box(plain.stream)[1], _cut_box(plain.stream)[3], plain.grid.sheet_h_mm
        # The cards end 19.4 mm short of the sheet's end. A minimum that asks for more room than that
        # would cut past the end of the sheet, so the job is not sent.
        self.assertLess(sheet - bottom, 40 - top)
        off_the_end = job.build(registration=False, min_start_y_mm=40, **self.options)
        self.assertIn(f"Minimum start height moves the cuts past the end of the sheet (to {bottom + 40 - top:.1f} mm "
                      f"down a sheet {sheet:g} mm long). Lower it or move the design up.", off_the_end.blocked)
        self.assertIn("cuts inside the sheet", {row.label for row in off_the_end.rows if not row.ok})
        # The same distance as an offset says the sheet lies that much lower: its end is lower too.
        lower_sheet = job.build(registration=False, start_offset_mm=(0, 40 - top), **self.options)
        self.assertEqual(lower_sheet.blocked, [])
        self.assertEqual(_cut_box(lower_sheet.stream), _cut_box(off_the_end.stream))
        # The check is told which it was. The same stream, the same move: past the sheet's end when
        # the sheet has not moved, inside it when it has.
        moved = (0.0, round(40 - top, 3))
        self.assertIn("cuts inside the sheet", _failing(lower_sheet.stream, plain, start_shift_mm=moved))
        self.assertEqual(_failing(lower_sheet.stream, plain, start_shift_mm=moved, start_offset_mm=moved), set())

    def test_minimum_start_height_at_zero_is_off_and_pulls_nothing_back_onto_the_sheet(self):
        plain = job.build(registration=False, **self.options)
        top = _cut_box(plain.stream)[1]
        up = job.build(registration=False, start_offset_mm=(0, -(top - 2)), **self.options)
        self.assertEqual((up.blocked, _cut_box(up.stream)[1]), ([], 2.0))
        too_far_up = job.build(registration=False, start_offset_mm=(0, -(top + 10)), **self.options)
        self.assertEqual(too_far_up.start_shift_mm, (0.0, -(top + 10)))
        self.assertTrue([line for line in too_far_up.blocked
                         if line.startswith("Cut start offset moves the cuts past the top or left edge")],
                        too_far_up.blocked)
        self.assertFalse([line for line in too_far_up.warnings if "Minimum start height" in line])

    def test_a_corner_test_is_moved_as_its_job_was_and_stays_clear_of_it(self):
        from cutline.geometry import Rect
        for options in (dict(min_start_y_mm=30), dict(start_offset_mm=(3, 5), min_start_y_mm=35),
                        dict(start_offset_mm=(-2, 4))):
            with self.subTest(options=options):
                source = job.build(registration=False, **options, **self.options)
                self.assertEqual(source.blocked, [])
                corner = corner_test.build(source)
                self.assertEqual(corner.job.blocked, [])
                self.assertEqual(corner.job.start_shift_mm, source.start_shift_mm)
                self.assertEqual(corner.job.start_offset_mm, source.start_offset_mm)
                left, top, right, bottom = _cut_box(corner.job.stream)
                # Where the cutter is sent, the test square is clear of every card of the job.
                sent = Rect(left, top, right - left, bottom - top)
                dx, dy = source.start_shift_mm
                cards = [Rect(card.x + dx, card.y + dy, card.w, card.h) for card in source.grid.cards]
                self.assertFalse([card for card in cards if sent.overlaps(card)])
                # It is not above the minimum, and not past the end of the sheet where the sheet lies.
                self.assertGreaterEqual(top, source.min_start_y_mm - 0.11)
                self.assertLessEqual(bottom - source.start_offset_mm[1], source.grid.sheet_h_mm + 0.11)
                # Its dialog names the place on the sheet where the square is cut, and says why.
                on_sheet = round(corner.rect.y + dy - source.start_offset_mm[1], 2)
                self.assertIn(f"Y {on_sheet:g} mm from the sheet's top-left.", corner.describe())
                self.assertAlmostEqual(on_sheet + source.start_offset_mm[1], top, delta=0.11)
                for note in (line for line in source.warnings if "(Cut start offset)" in line):
                    self.assertIn(note, corner.describe())
                self.assertEqual("further down to match the original job (Minimum start height)."
                                 in corner.describe(), dy > source.start_offset_mm[1])
        # Given a place above the minimum, it is refused rather than moved again.
        source = job.build(registration=False, min_start_y_mm=30, **self.options)
        # With the lower corners taken it looks at the upper ones, and only at or below the minimum.
        name, spot = corner_test._find_spot(source, [Rect(0, 100, source.grid.sheet_w_mm, source.grid.sheet_h_mm)])
        self.assertTrue(name.startswith("top"), name)
        self.assertGreaterEqual(spot.y + source.start_shift_mm[1], 30)
        self.assertLess(spot.y + source.start_shift_mm[1], 35)
        # A move that is not its job's is not taken.
        for wrong in ((10, 0), (0, -5), (float("nan"), 0), (0, float("inf"))):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "must use the original job's Cut start offset"):
                job.build(registration=False, start_shift_mm=wrong, **self.options)
        with mock.patch.object(corner_test, "_find_spot", return_value=("top left", Rect(1, 1, 3, 3))), \
                self.assertRaisesRegex(ValueError, "could not be verified"):
            corner_test.build(source)

    def test_a_numbered_test_spot_keeps_its_place_and_one_above_the_minimum_is_refused(self):
        device, settings = graphtec.device_by_name("Silhouette Cameo 4"), graphtec.CutSettings()
        spots = {spot: testcut.build(device, settings, spot=spot) for spot in (1, 10, 28)}
        self.assertEqual(len({_cut_box(sheet.stream) for sheet in spots.values()}), 3)
        self.assertGreater(_cut_box(spots[28].stream)[1], 60)
        # With the offset every spot moves by it, so they stay as far apart as they were.
        for spot, plain in spots.items():
            moved = testcut.build(device, settings, spot=spot, start_offset_mm=(3, 5))
            self.assertEqual(moved.start_shift_mm, (3.0, 5.0))
            self.assertEqual(_cut_box(moved.stream),
                             tuple(round(edge + move, 2) for edge, move in zip(_cut_box(plain.stream), (3, 5) * 2)))
        # The minimum moves none of them: the two above it are refused and the one below it is cut where it was.
        for spot in (1, 10):
            with self.subTest(spot=spot), self.assertRaisesRegex(ValueError, "above Minimum start height"):
                testcut.build(device, settings, spot=spot, min_start_y_mm=60)
        below = testcut.build(device, settings, spot=28, min_start_y_mm=60)
        self.assertEqual((below.stream, below.notes), (spots[28].stream, ()))

    def test_an_older_cutters_cut_window_ends_where_the_offset_puts_the_sheets_end(self):
        import re
        options = dict(cutter="Silhouette Cameo 2", registration=False, **self.options)
        plain = job.build(**options)
        moved = job.build(start_offset_mm=(3, 5), min_start_y_mm=25, **options)
        self.assertEqual((plain.blocked, moved.blocked), ([], []))
        self.assertGreater(moved.start_shift_mm[1], 5)

        def window(stream):
            (length, width), = re.findall(rb"Z(\d+),(\d+)", stream)
            return int(length), int(width)

        # 20 units to the mm: 5 mm further down and 3 mm further across, and nothing for the minimum.
        self.assertEqual(window(moved.stream), (window(plain.stream)[0] + 100, window(plain.stream)[1] + 60))

    def test_a_cut_that_scans_marks_takes_neither(self):
        plain = job.build(**self.options)
        with mock.patch.object(config, "start_offset", return_value=(3.0, 5.0)), \
                mock.patch.object(config, "min_start_y", return_value=40.0):
            saved = job.build(**self.options)
            manual = job.build(auto_search=False, **self.options)
            squares = testcut.build(plain.device, plain.settings, registration=True)
            corner = corner_test.build(saved)
            calibration_cut = calibration.build_calibration_job(215.9, 279.4)
        given = job.build(start_offset_mm=(3, 5), min_start_y_mm=40, **self.options)
        self.assertEqual(saved.stream, plain.stream)
        self.assertEqual(given.stream, plain.stream)
        self.assertEqual(manual.stream, job.build(auto_search=False, **self.options).stream)
        self.assertEqual(squares.stream, testcut.build(plain.device, plain.settings, registration=True).stream)
        self.assertEqual(corner.job.stream, corner_test.build(plain).job.stream)
        self.assertEqual(calibration_cut.stream, calibration.build_calibration_job(215.9, 279.4).stream)
        unused = "Cut start offset and Minimum start height are not used: this cut is measured from its marks."
        for scanned in (saved, manual, corner.job, calibration_cut):
            self.assertEqual((scanned.start_shift_mm, scanned.start_offset_mm, scanned.min_start_y_mm),
                             ((0.0, 0.0), (0.0, 0.0), 0.0))
        for scanned in (saved, manual, calibration_cut):
            self.assertEqual(scanned.warnings.count(unused), 1)
        # The corner test explicitly inherits the registered job's zero values.
        self.assertNotIn(unused, corner.job.warnings)
        self.assertEqual((squares.start_shift_mm, squares.notes), ((0.0, 0.0), (unused,)))
        # The cutter's job itself leaves a registered cut where its marks put it, whatever it is handed.
        from cutline import template
        square = [template.CutPath(((20, 20), (30, 20), (30, 30), (20, 30)), True)]
        marks = dict(origin_mm=(15, 19), reg_width_mm=245, reg_length_mm=169, mark_shape_mm=(5, 0.5))
        handed = graphtec.CutJob(plain.device, plain.settings, start_shift_mm=(3, 5), start_offset_mm=(3, 5), **marks)
        self.assertEqual(handed.stream(square), graphtec.CutJob(plain.device, plain.settings, **marks).stream(square))
        self.assertNotEqual(
            graphtec.CutJob(plain.device, plain.settings, registration=False, start_shift_mm=(3, 5), **marks).stream(square),
            graphtec.CutJob(plain.device, plain.settings, registration=False, **marks).stream(square))
        # Given for this one cut, they are said to be unused, and one that could never be used is refused.
        self.assertEqual(given.start_shift_mm, (0.0, 0.0))
        self.assertIn(unused, given.warnings)
        self.assertEqual(testcut.build(plain.device, plain.settings, registration=True,
                                       min_start_y_mm=40).notes, (unused,))
        for bad in (dict(start_offset_mm=(500, 0)), dict(min_start_y_mm=-7)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                job.build(**bad, **self.options)
            with self.subTest(bad=bad, squares=True), self.assertRaises(ValueError):
                testcut.build(plain.device, plain.settings, registration=True, **bad)

    def test_the_saved_ones_are_every_cut_without_a_mark_scan_and_one_given_for_a_job_wins(self):
        plain = job.build(registration=False, **self.options)
        top = _cut_box(plain.stream)[1]
        _, plain_lines = calibration.build_distance_job(215.9, 279.4)
        plain_squares = testcut.build(plain.device, plain.settings)
        with mock.patch.object(config, "start_offset", return_value=(3.0, 5.0)), \
                mock.patch.object(config, "min_start_y", return_value=30.0):
            standing = job.build(registration=False, **self.options)
            given = job.build(registration=False, start_offset_mm=(0, 0), min_start_y_mm=0, **self.options)
            one = job.build(registration=False, start_offset_mm=(7, 0), **self.options)
            _, lines = calibration.build_distance_job(215.9, 279.4)
            squares = testcut.build(plain.device, plain.settings)
            squares_given = testcut.build(plain.device, plain.settings, start_offset_mm=(0, 0), min_start_y_mm=0)
        self.assertEqual(standing.blocked, [])
        self.assertEqual(_cut_box(standing.stream)[:2], (round(_cut_box(plain.stream)[0] + 3, 2), 30.0))
        self.assertEqual(given.stream, plain.stream)
        # One given for a job replaces that one alone: the saved minimum still holds.
        self.assertEqual(_cut_box(one.stream)[:2], (round(_cut_box(plain.stream)[0] + 7, 2), 30.0))
        self.assertGreater(30, top)
        # The calibration distance lines and the test squares scan no marks either.
        self.assertEqual(lines.blocked, [])
        self.assertEqual(_cut_box(lines.stream)[:2], (round(_cut_box(plain_lines.stream)[0] + 3, 2), 30.0))
        # The squares' outlines start 15 mm down: 5 more from the offset, and 10 to reach 30. The minimum
        # is measured on the outline; a cut that runs on past its last corner ends that much higher.
        self.assertEqual(squares.start_shift_mm, (3.0, 15.0))
        self.assertEqual(_cut_box(squares.stream),
                         tuple(round(edge + move, 2) for edge, move in zip(_cut_box(plain_squares.stream), (3, 15) * 2)))
        self.assertEqual(squares.notes, (
            "The cuts start 3 mm right and 5 mm down of their usual place (Cut start offset).",
            "The job is moved 10 mm down so that its first cut starts 30 mm from the top (Minimum start height)."))
        self.assertEqual(squares_given.stream, plain_squares.stream)

    def test_the_sheet_check_follows_the_move_and_never_passes_the_cutters_corner(self):
        # 30 mm right puts the far cuts past the sheet's own width, which is where they were asked to be.
        moved = job.build(registration=False, start_offset_mm=(30, 0), **self.options)
        self.assertEqual(moved.blocked, [])
        self.assertGreater(_cut_box(moved.stream)[2], moved.grid.sheet_w_mm)
        self.assertNotIn("cuts inside the sheet",
                         _failing(moved.stream, moved, start_shift_mm=(30, 0), start_offset_mm=(30, 0)))
        self.assertIn("cuts inside the sheet", _failing(moved.stream, moved, start_shift_mm=(30, 0)))
        self.assertIn("cuts inside the sheet", _failing(moved.stream, moved))
        # Nothing is above or left of the corner the cutter measures from, whatever was asked.
        back = job.build(registration=False, start_offset_mm=(-50, 0), **self.options)
        self.assertIn("cuts inside the sheet", {row.label for row in back.rows if not row.ok})
        self.assertTrue(back.blocked)

    def test_a_stream_that_leaves_the_start_shift_out_is_caught_by_the_job_that_built_it(self):
        # The cutter's stream and its check work the move out separately. Break the stream's side.
        with mock.patch.object(graphtec.CutJob, "plot_shift_mm",
                               new=property(lambda cut_job: cut_job.offset_mm)):
            checked = job.build(registration=False, start_offset_mm=(3, 5), **self.options)
            with self.assertRaisesRegex(ValueError, "does not match the requested geometry"):
                testcut.build(checked.device, checked.settings, start_offset_mm=(3, 5))
        self.assertEqual(_cut_box(checked.stream), _cut_box(job.build(registration=False, **self.options).stream))
        self.assertTrue(checked.blocked)
        self.assertTrue({row.label for row in checked.rows if not row.ok})

    def test_cut_and_testcut_take_both_for_one_cut_and_refuse_what_cannot_be_sent(self):
        def run(*words):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                try:
                    code = cli.main([*words])
                except SystemExit as stop:
                    code = stop.code
            return code, out.getvalue()

        cut = ("cut", "--dry-run", "--no-registration")
        squares = ("testcut", "--dry-run", "--depth", "3,5")
        with mock.patch.object(config, "start_offset", return_value=(3.0, 5.0)):
            saved = run(*cut)
            for_this_cut = run(*cut, "--start-offset", "0", "0", "--min-start-y", "30")
            registered = run("cut", "--dry-run", "--min-start-y", "30")
            registered_bad = run("cut", "--dry-run", "--start-offset", "500", "0")
            none_for_this_cut = run(*cut, "--start-offset", "0", "0")
            too_far = run(*cut, "--start-offset", "500", "0")
            too_low = run(*cut, "--min-start-y", "500")
            sheet = run(*squares, "--min-start-y", "40")
            sheet_off = run(*squares, "--start-offset", "-50", "0")
        self.assertEqual([code for code, _ in (saved, for_this_cut, none_for_this_cut, too_far, too_low,
                                                sheet, sheet_off)], [0, 0, 0, 1, 1, 0, 1])
        self.assertIn("The cuts start 3 mm right and 5 mm down of their usual place (Cut start offset).", saved[1])
        self.assertNotIn("Cut start offset", for_this_cut[1])
        self.assertIn("so that its first cut starts 30 mm from the top (Minimum start height).", for_this_cut[1])
        # On a cut that scans marks they are not silently dropped.
        self.assertEqual((registered[0], registered_bad[0]), (0, 1))
        self.assertIn("Cut start offset and Minimum start height are not used: this cut is measured from its marks.",
                      registered[1])
        self.assertIn("Set each cut start offset from -50 to 100 mm.", registered_bad[1])
        self.assertNotIn("Cut start offset", none_for_this_cut[1])
        self.assertNotIn("Minimum start height", none_for_this_cut[1])
        self.assertIn("Set each cut start offset from -50 to 100 mm.", too_far[1])
        self.assertIn("Set the minimum start height from 0 to 100 mm.", too_low[1])
        # The squares sit 15 mm from the top: 5 down from the saved offset, 20 more to reach 40.
        self.assertIn("from (18, 40)", sheet[1])
        self.assertIn("The job is moved 20 mm down so that its first cut starts 40 mm from the top "
                      "(Minimum start height).", sheet[1])
        self.assertIn("past the top or left edge of the cutting area", sheet_off[1])
