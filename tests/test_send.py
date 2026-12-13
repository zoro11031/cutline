"""The actual transport plan must be the stream that was verified."""
import contextlib
import io
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock

from cutline import cli, config, corner_test, graphtec, job, testcut, verify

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
        self.assertIn("The mark scan starts 12.5 mm right and 3 mm up of its usual place (Scan start offset).",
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
                self.assertIn("The mark scan starts 12.5 mm right and 3 mm down of its usual place "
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
        self.assertIn("Scan start offset (5 mm left and 5 mm up) does not move the mark scan: it already starts at "
                      "the edge of the mat.", stopped.warnings)
        part = job.build(scan_offset_mm=(-5, 12), **options)
        self.assertIn(b"TB123,3918,5188,240,0\x03", part.stream)
        self.assertIn("The mark scan starts 12 mm down of its usual place, not the 5 mm left and 12 mm down set in "
                      "Scan start offset: it cannot start off the edge of the mat.", part.warnings)
        # An offset typed to more decimals than the settings file keeps is still the offset that was applied.
        fine = job.build(scan_offset_mm=(12.3456, 0), **options)
        self.assertIn("The mark scan starts 12.3456 mm right of its usual place (Scan start offset).", fine.warnings)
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
        self.assertIn("The mark scan starts 20 mm right of its usual place (Scan start offset).", saved[1])
        self.assertIn("The mark scan starts 12.5 mm right and 3 mm down of its usual place (Scan start offset).",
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
            verified_wireless=None)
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
