"""The actual transport plan must be the stream that was verified."""
from pathlib import Path
import types
import unittest
from unittest import mock

from cutline import cli, graphtec, job, verify

try:
    from cutline import gui
except ImportError:
    gui = None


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
