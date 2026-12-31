"""Fire every guard that exists to catch a failure.

A detector that has never fired is not a detector, it is an assumption. A
clean result from a broken check is indistinguishable from a clean run, and
it reads as a pass — which is the worst possible way for a safety check to
be wrong.

Everything here deliberately *causes* the condition and asserts the guard
notices. These guards in particular had no coverage at all when this file
was written: they were added in response to real failures, verified once by
hand, and then never exercised again.

These tests use fake transports to exercise failure paths without USB.
"""

import contextlib
import dataclasses
import io
import pathlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cutline import (calibration, config, cutters, editor_model, geometry, graphtec, job as job_mod, matrix_copy, nest_job, regmarks,
                         template, transport)
from cutline import importer, sketch_edge
from cutline.graphtec import CutSettings, Step


def setUpModule():
    # Every job reads the saved Scan start offset, Cut start offset, and Minimum start height.
    # Guard tests must not depend on what this machine has saved.
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    patcher = mock.patch.object(config, "CONFIG_DIR", Path(folder.name))
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestPassStageGuard(unittest.TestCase):
    def test_stages_must_leave_room_for_the_final_pass(self):
        options = dict(pass_stages=(graphtec.PassStage(10, 5, 2, 2),))
        for count in (2, 51):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "final pass stage"):
                job_mod.build(passes=count, blade_options=options)
        with self.assertRaisesRegex(ValueError, "not both"):
            job_mod.build(passes=4, blade_options=dict(options, light_passes=1))
        self.assertEqual(job_mod.build(passes=3, blade_options=options).blocked, [])

    def test_device_limits_and_manual_depth_apply_to_every_stage(self):
        built = job_mod.build(passes=3, depth=None, blade_options=dict(pass_stages=(
            graphtec.PassStage(40, 6, 2), graphtec.PassStage(20, 4, 3))))
        self.assertEqual(built.blocked, [])
        self.assertNotIn(b"TF", built.stream)
        self.assertEqual(built.action_groups[0].settings.force, built.device.max_pressure)
        self.assertTrue(any("Stage 1" in w and "clamped" in w for w in built.warnings))
        self.assertTrue(any("Stage 2" in w and "manual" in w for w in built.warnings))

    def test_deeper_earlier_stage_warns(self):
        built = job_mod.build(passes=3, depth=3, blade_options=dict(pass_stages=(
            graphtec.PassStage(10, 5, 5), graphtec.PassStage(15, 4, 2))))
        self.assertEqual(built.blocked, [])
        self.assertTrue(any("Stage 1 depth (5) is deeper than the final stage (3)" in w for w in built.warnings))
        self.assertFalse(any("Stage 2 depth" in w for w in built.warnings))


class TestStartShiftGuard(unittest.TestCase):
    """A cut without a mark scan that Cut start offset or Minimum start height moves past an edge."""
    options = dict(registration=False, offset_mm=(0, 0), mat="cameo-12x12")

    def test_legacy_cut_window_must_match_the_shifted_sheet(self):
        from cutline import verify
        options = dict(self.options, mat="auto")
        moved = job_mod.build(cutter="Silhouette Cameo 2", start_offset_mm=(3, 5), min_start_y_mm=25,
                              **options)
        self.assertEqual(moved.blocked, [])
        window = b"Z4418,5648\x03"
        self.assertIn(window, moved.stream)
        missing = moved.stream.replace(window, b"")
        late = missing.replace(b"\x03D", b"\x03" + window + b"D", 1)
        for broken in (missing, late, moved.stream.replace(window, window * 2),
                       moved.stream.replace(window, b"Z4318,5588\x03")):
            with self.subTest(window=broken.find(window)):
                _, rows = verify.expectations_met(broken, moved.grid, moved.marks, moved.settings, moved.device,
                                                  start_offset_mm=moved.start_offset_mm,
                                                  start_shift_mm=moved.start_shift_mm, **options)
                self.assertEqual([r.label for r in rows if not r.ok], ["legacy cut window"])

    def test_legacy_samples_and_dial_in_require_a_shifted_cut_window(self):
        from cutline import starting_guide, testcut, verify
        options = dict(sheet_w_mm=180, sheet_h_mm=200, mat="auto", start_offset_mm=(3, 5), min_start_y_mm=30)
        for device in graphtec.DEVICES:
            if device.cameo3_on:
                continue
            with self.subTest(cutter=device.name):
                sample = testcut.build(device, CutSettings(), **options)
                self.assertIn(b"Z4100,3660\x03", sample.stream)
                with mock.patch.object(graphtec.CutJob, "_legacy_cut_window", return_value=[]), \
                        self.assertRaisesRegex(ValueError, "legacy cut window"):
                    testcut.build(device, CutSettings(), **options)

        device = graphtec.device_by_name("Silhouette Cameo 2")
        with mock.patch.object(graphtec, "lower_right_mm", return_value="Z4000,3600"), \
                self.assertRaisesRegex(ValueError, "legacy cut window: wanted Z4100,3660, got Z4000,3600"):
            testcut.build(device, CutSettings(), **options)
        with mock.patch.object(verify, "legacy_cut_window", return_value=verify.Row("legacy cut window", "", "", True)), \
                self.assertRaisesRegex(ValueError, "corrupted legacy cut window passed"):
            testcut.build(device, CutSettings(), **options)

        guide = starting_guide.Guide()
        options = dict(cutter="Silhouette Cameo 2", sheet="Letter", mat="auto", offset_mm=(0, 0),
                       force=20, speed=5, depth=None, blade_options={"blade_diameter_mm": 0.9})
        with mock.patch.object(config, "start_offset", return_value=(3, 5)):
            self.assertIn(b"Z4418,5648\x03", guide.prepare(("auto", None), options, None).sheet.stream)
            with mock.patch.object(graphtec.CutJob, "_legacy_cut_window", return_value=[]), \
                    self.assertRaisesRegex(ValueError, "legacy cut window"):
                guide.prepare(("auto", None), options, None)

    def test_scanning_warns_only_for_nonzero_start_settings_after_job_overrides(self):
        unused = "Cut start offset and Minimum start height are not used: this cut is measured from its marks."
        with mock.patch.object(config, "start_offset", return_value=(5, 0)), \
                mock.patch.object(config, "min_start_y", return_value=20):
            self.assertIn(unused, job_mod.build(start_offset_mm=(0, 0)).warnings)
            self.assertIn(unused, job_mod.build(min_start_y_mm=0).warnings)
            self.assertNotIn(unused, job_mod.build(start_offset_mm=(0, 0), min_start_y_mm=0).warnings)
        self.assertNotIn(unused, job_mod.build().warnings)

    def test_a_job_moved_past_an_edge_of_the_cutting_area_is_not_sent(self):
        inside = job_mod.build(start_offset_mm=(20, 20), min_start_y_mm=50, **self.options)
        self.assertEqual(inside.blocked, [])
        self.assertEqual(inside.start_shift_mm[0], 20.0)
        # Letter landscape is 279.4 mm across on a mat 304.8 mm wide, and the cards end 12 mm short of it.
        across = job_mod.build(start_offset_mm=(100, 0), **self.options)
        self.assertEqual([line for line in across.blocked if "Cut start offset" in line], [
            "Moved by Cut start offset and Minimum start height, the cuts reach 367.6 mm across and 196.5 mm "
            "down; the cutting area ends at 304.8 × 304.8 mm. Lower them or move the design."])
        down = job_mod.build(start_offset_mm=(0, 100), min_start_y_mm=100, portrait=True, **self.options)
        self.assertTrue([line for line in down.blocked if "the cutting area ends at 304.8 × 304.8 mm" in line],
                        down.blocked)
        back = job_mod.build(start_offset_mm=(-50, 0), **self.options)
        self.assertTrue([line for line in back.blocked
                         if line.startswith("Cut start offset moves the cuts past the top or left edge")],
                        back.blocked)
        up = job_mod.build(start_offset_mm=(0, -50), **self.options)
        self.assertTrue([line for line in up.blocked
                         if line.startswith("Cut start offset moves the cuts past the top or left edge")],
                        up.blocked)
        # A mat wider than the cutter does not widen the cutter: a Cameo 4 cuts 304.8 mm across.
        wide = job_mod.build(start_offset_mm=(60, 0), **dict(self.options, mat="cameo-plus-15x15"))
        self.assertTrue([line for line in wide.blocked if "the cutting area ends at 304.8 × 381 mm" in line],
                        wide.blocked)
        # What the minimum adds moves the job within its sheet: off the end of it is refused on any mat.
        for mat in ("auto", "none", "cameo-12x12"):
            with self.subTest(mat=mat):
                off_the_end = job_mod.build(min_start_y_mm=60, **dict(self.options, mat=mat))
                self.assertTrue([line for line in off_the_end.blocked
                                 if line.startswith("Minimum start height moves the cuts past the end of the sheet")],
                                off_the_end.blocked)
                self.assertEqual(job_mod.build(start_offset_mm=(0, 40), **dict(self.options, mat=mat)).blocked, [])

    def test_the_minimum_cannot_move_a_cut_further_past_the_end_of_the_sheet(self):
        device = graphtec.device_by_name("Silhouette Cameo 4")
        sheet = (215.9, 279.4)

        def said(bottom, offset, shift):
            return [line.split(" (")[0] for line in
                    graphtec.start_shift_errors(device, "none", sheet, (10, 10, 100, bottom), offset, shift)]

        self.assertEqual(said(270, (0, 0), (0, 10)), ["Minimum start height moves the cuts past the end of the sheet"])
        self.assertEqual(said(270, (0, 5), (0, 9.4)), [])
        self.assertEqual(said(270, (0, 10), (0, 10)), [], "an offset moves the sheet's end with the cuts")
        self.assertEqual(said(300, (0, 0), (0, 10)), ["Minimum start height moves the cuts past the end of the sheet"])
        # The minimum can cancel a negative offset, moving the cut within its sheet even at zero net shift.
        self.assertEqual(said(270, (0, -10), (0, 0)), ["Minimum start height moves the cuts past the end of the sheet"])

    def test_import_at_sheet_end_is_checked_before_rounding_to_cutter_units(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "edge.svg"
            path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
                            'viewBox="0 0 279.4 215.9"><path d="M45,10 L45,215.9"/></svg>')
            design = importer.load(path)
        # Calibration already puts the endpoint at 215.96. Adding 0.01 rounds to the same 215.95 on
        # the wire, inside the decoded check's tolerance, but the design has moved further off the sheet.
        options = dict(self.options, imported=design, offset_mm=(0, 0.06))
        self.assertEqual(job_mod.build(min_start_y_mm=10, **options).blocked, [])
        moved = job_mod.build(min_start_y_mm=10.07, **options)
        self.assertTrue(any(line.startswith("Minimum start height moves the cuts past the end of the sheet")
                            for line in moved.blocked), moved.blocked)

    def test_a_cut_that_keeps_its_place_is_refused_above_the_minimum_and_not_moved(self):
        from cutline import testcut
        device, settings = graphtec.device_by_name("Silhouette Cameo 4"), CutSettings()
        with self.assertRaisesRegex(ValueError, r"would start 15\.0 mm from the top, above Minimum start height \(60 mm\)"):
            testcut.build(device, settings, spot=1, min_start_y_mm=60)
        with self.assertRaisesRegex(ValueError, r"would start 20\.0 mm from the top, above Minimum start height \(60 mm\)"):
            testcut.build(device, settings, spot=1, start_offset_mm=(0, 5), min_start_y_mm=60)
        self.assertEqual(testcut.build(device, settings, spot=1, start_offset_mm=(0, 45),
                                       min_start_y_mm=60).start_shift_mm, (0.0, 45.0))
        self.assertEqual(testcut.build(device, settings, spot=1, min_start_y_mm=15).start_shift_mm, (0.0, 0.0))

    def test_test_squares_moved_past_an_edge_are_not_built(self):
        device, settings = graphtec.device_by_name("Silhouette Cameo 4"), CutSettings()
        from cutline import testcut
        self.assertEqual(testcut.build(device, settings, mat="cameo-12x12", start_offset_mm=(20, 20),
                                       min_start_y_mm=60).start_shift_mm, (20.0, 45.0))
        with self.assertRaisesRegex(ValueError, "Minimum start height moves the cuts past the end of the sheet"):
            testcut.build(device, settings, mat="cameo-12x12", sheet_h_mm=60, min_start_y_mm=50)
        with self.assertRaisesRegex(ValueError, "past the top or left edge of the cutting area"):
            testcut.build(device, settings, mat="cameo-12x12", start_offset_mm=(-50, 0))
        with self.assertRaisesRegex(ValueError, "the cutting area ends at 304.8 × 304.8 mm"):
            testcut.build(device, settings, mat="cameo-12x12", sheet_w_mm=279.4,
                          forces="1,3,5,7,9,11,13,15,17,19,21,23", start_offset_mm=(100, 0))



class TestLegacyCutWindowGuard(unittest.TestCase):
    """Unregistered legacy jobs must set Z to the sheet size before motion."""

    def test_legacy_cut_window_must_match_the_sheet(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline fc10a0a; the fork already behaved this way."""
        from cutline import verify
        options = dict(registration=False, offset_mm=(0, 0), mat="auto")
        built = job_mod.build(cutter="Silhouette Cameo 2", **options)
        self.assertEqual(built.blocked, [])
        window = b"Z4318,5588\x03"
        self.assertIn(window, built.stream)
        missing = built.stream.replace(window, b"")
        late = missing.replace(b"\x03D", b"\x03" + window + b"D", 1)
        for broken in (missing, late, built.stream.replace(window, window * 2),
                       built.stream.replace(window, b"Z4418,5648\x03")):
            with self.subTest(window=broken.find(window)):
                _, rows = verify.expectations_met(broken, built.grid, built.marks,
                                                  built.settings, built.device, **options)
                self.assertEqual([r.label for r in rows if not r.ok], ["legacy cut window"])


class TestMissingNativeLibrary(unittest.TestCase):
    """Cutline refuses to start without cutline_core instead of failing mid-job."""

    def setUp(self):
        from cutline import _native
        self.native = _native
        self.addCleanup(setattr, _native, "_cached_lib", _native._cached_lib)
        _native._cached_lib = _native._UNSET

    def test_cli_refuses_without_the_library(self):
        from cutline import cli
        err = io.StringIO()
        with mock.patch.object(self.native, "_candidate_paths", return_value=[]), \
                contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["layouts"]), 1)
        self.assertIn("tools/build-native.sh", err.getvalue())

    def test_cli_runs_with_the_library(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        from cutline import cli
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["layouts"]), 0)


class TestSeparateInsetGuard(unittest.TestCase):
    def test_separate_insets_must_be_four_sides_in_range(self):
        for insets in ((10, 10, 10), (10, -0.1, 10, 10), (10, 10, 10, regmarks.MAX_INSET_MM + 1)):
            with self.subTest(insets=insets), self.assertRaisesRegex(ValueError, "separate inset"):
                job_mod.build(sheet="Letter", portrait=False, mark_insets_mm=insets)
        self.assertEqual(job_mod.build(sheet="Letter", portrait=False, mark_insets_mm=(10,) * 4).blocked, [])
        # A side at the paper edge passes this guard since 2026-12-10 (StencilCraft prints there),
        # with the never-cut-tested warning. With Card Maker's marks, placed by their center
        # lines, half the line then lies off the paper, so the off-sheet check blocks the job;
        # with the Ls placed by their outer edge, as StencilCraft places them, it builds.
        edge = job_mod.build(sheet="Letter", portrait=False, mark_insets_mm=(10, 0, 10, 10))
        self.assertTrue(any("have not been tested on a cutter" in w for w in edge.warnings))
        self.assertTrue(edge.blocked and all("falls off" in reason for reason in edge.blocked), edge.blocked)
        outer = job_mod.build(sheet="Letter", portrait=False, mark_insets_mm=(10, 0, 10, 10), mark_anchor=regmarks.OUTER)
        self.assertEqual(outer.blocked, [])
        self.assertTrue(any("have not been tested on a cutter" in w for w in outer.warnings))

    def test_separate_insets_that_meet_across_the_page_are_refused(self):
        page = editor_model.Project(120, 120, (editor_model.Shape("Rectangle", 50, 50, 10, 10),))
        build = lambda insets: job_mod.build(imported=page.artwork(), use_document_page=True, mark_insets_mm=insets)
        with self.assertRaisesRegex(ValueError, "no room between the marks"):
            build((60, 10, 60, 10))
        build((40, 10, 40, 10))


class TestDroppedProjectGuard(unittest.TestCase):
    """A project replaces the design, so it is only opened when dropped on its own."""

    def test_a_project_with_other_files_or_a_second_project_is_refused(self):
        from pathlib import Path
        from cutline import design_tools
        for paths in ([Path("a.scc-template"), Path("b.svg")],
                      [Path("a.scc-template"), Path("b.scc-template")],
                      [Path("a.png"), Path("a.scc-template")]):
            with self.subTest(paths=paths):
                drop = design_tools.sort_drop(paths)
                self.assertIn("on its own", drop.refusal)
                self.assertEqual((drop.project, drop.artwork, drop.images), (None, (), ()))

    def test_a_lone_project_and_plain_artwork_are_allowed(self):
        from pathlib import Path
        from cutline import design_tools
        for paths in ([Path("a.scc-template")], [Path("a.svg"), Path("b.png")]):
            with self.subTest(paths=paths):
                self.assertEqual(design_tools.sort_drop(paths).refusal, "")


class TestEmptyDesignHandoff(unittest.TestCase):
    def test_refuses_empty_edits_to_the_current_send_job(self):
        blank = editor_model.Project(279.4, 215.9)
        line = editor_model.Shape("Line", 30, 30, 10, 0)
        applied = editor_model.Project(279.4, 215.9, (line,))
        for shapes in ((), (editor_model.Shape("Line", 30, 30, 10, 0, action="None"),),
                       (editor_model.Shape("Line", 30, 30, 10, 0, visible=False),)):
            with self.subTest(shapes=shapes):
                project = editor_model.Project(279.4, 215.9, shapes)
                verdict, detail = editor_model.send_handoff(project, blank, applied)
                self.assertEqual(verdict, "invalid")
                self.assertIn("No cut paths in this design", detail)

    def test_an_independent_send_job_is_still_accessible(self):
        blank = editor_model.Project(279.4, 215.9)
        origin = editor_model.Project(279.4, 215.9, (editor_model.Shape("Line", 30, 30, 10, 0),))
        self.assertEqual(editor_model.send_handoff(blank, origin, None), ("empty", None))

    def test_another_tabs_design_in_send_is_refused_even_when_the_two_are_equal(self):
        from types import SimpleNamespace
        from cutline import open_designs, send_sections

        project = editor_model.Project(279.4, 215.9, (editor_model.Shape("Line", 30, 30, 10, 0),))
        shown, other = open_designs.Document(project), open_designs.Document(project)
        design = SimpleNamespace(document=shown, project=project)
        for document, reason, verdict in ((other, send_sections.OTHER_DESIGN, "apply"), (shown, "", "keep")):
            with self.subTest(reason=reason):
                self.assertEqual(open_designs.pending_reason(design, project, document), reason)
                self.assertEqual(open_designs.handoff(design, origin=project, origin_document=shown, sent=project,
                                                      sent_document=document)[0], verdict)


class TestWirelessVerification(unittest.TestCase):
    def test_refuses_bluetooth_until_this_target_answers(self):
        connection = ("bluetooth", "AA:BB:CC:00:11:22", None)
        self.assertIn("Check the cutter", cutters.wireless_refusal(connection, None))
        self.assertTrue(cutters.wireless_refusal(connection, ("bluetooth", "CC:00:11:AA:BB:22", None)))
        self.assertFalse(cutters.wireless_refusal(connection, connection))
        self.assertFalse(cutters.wireless_refusal(("auto", (1, 2), None), None))


# --------------------------------------------------------------------------
# mask hints
# --------------------------------------------------------------------------

class TestMaskHintsFire(unittest.TestCase):
    """The crowding detector, which drives a real operator instruction."""

    def test_it_fires_on_the_layouts_that_are_known_to_crowd(self):
        # Letter and A4 at a full sheet: three cards each, ~1.2 mm clear.
        for sheet, portrait, inset in (("Letter", False, 10.0),
                                       ("Letter", True, 3.5),
                                       ("A4", False, 10.0)):
            with self.subTest(sheet=sheet, portrait=portrait):
                grid = geometry.scm_layout(sheet, "standard", portrait, inset)
                mk = regmarks.for_grid(grid, inset_mm=inset)
                hints = regmarks.mask_hints(grid, mk)
                self.assertEqual(len(hints), 3)
                self.assertLess(hints[0]["gap_mm"], 2.0)

    def test_it_stays_silent_on_the_layout_that_does_not_crowd(self):
        grid = geometry.scm_layout("Legal", "standard", True, 10.0)
        mk = regmarks.for_grid(grid, inset_mm=10.0)
        self.assertEqual(regmarks.mask_hints(grid, mk), [])

    def test_a_hint_names_the_card_the_mark_and_the_gap(self):
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        mk = regmarks.for_grid(grid, inset_mm=10.0)
        h = regmarks.mask_hints(grid, mk)[0]
        self.assertEqual(set(h), {"index", "row", "col", "mark", "gap_mm",
                                  "text"})
        self.assertIn(h["mark"], ("top-left", "top-right", "bottom-left",
                                  "bottom-right"))
        self.assertIn("mm", h["text"])
        self.assertNotIn("cover", h["text"])

    def test_hints_come_back_closest_first(self):
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        mk = regmarks.for_grid(grid, inset_mm=10.0)
        gaps = [h["gap_mm"] for h in regmarks.mask_hints(grid, mk)]
        self.assertEqual(gaps, sorted(gaps))

    def test_skipping_a_card_silences_its_hint(self):
        job = job_mod.build(sheet="Letter", portrait=False,
                            preset_name="Plain paper test")
        self.assertTrue(job.mask_hints)
        crowded = tuple(h["index"] for h in job.mask_hints)
        quiet = job_mod.build(sheet="Letter", portrait=False,
                              preset_name="Plain paper test", skip=crowded)
        self.assertEqual(quiet.mask_hints, [])

    def test_only_the_bottom_left_card_is_to_be_covered(self):
        # Every full Letter sheet has three cards near a mark, but only the one
        # by the bottom-left mark needs covering for the scan; the others are
        # kept as places to look when a scan fails.
        job = job_mod.build(sheet="Letter", portrait=False, preset_name="Plain paper test")
        self.assertEqual(len(job.near_marks), 3)
        self.assertEqual({h["mark"] for h in job.mask_hints}, {"bottom-left"})
        self.assertLess(len(job.mask_hints), len(job.near_marks))
        note = job.cover_note()
        self.assertIn(f"card {job.mask_hints[0]['index'] + 1}", note)
        self.assertIn("bottom-left", note)
        failed = " ".join(job.registration_notes())
        self.assertIn("top-", failed)

    def test_a_wider_clearance_catches_more(self):
        grid = geometry.scm_layout("Legal", "standard", True, 10.0)
        mk = regmarks.for_grid(grid, inset_mm=10.0)
        self.assertEqual(regmarks.mask_hints(grid, mk), [])
        self.assertTrue(regmarks.mask_hints(grid, mk, clearance_mm=60.0))


# --------------------------------------------------------------------------
# transports
# --------------------------------------------------------------------------

class FakeTransport(transport.Transport):
    """A transport that answers however the test needs it to."""

    name = "fake"
    can_read = True

    def __init__(self, replies=()):
        self.written = []
        self.replies = list(replies)

    def write(self, data):
        self.written.append(data)
        return len(data)

    def read(self, size=64, timeout_ms=10000):
        if not self.replies:
            raise transport.TransportError("nothing left to say")
        return self.replies.pop(0)


class TestMachineCalibrationGuards(unittest.TestCase):
    """Values written into the cutter stay there for every program, so each
    refusal is fired, and each allowed case is shown to pass."""

    def test_values_beyond_studios_rulers_are_refused(self):
        M = calibration.MachineCalibration
        for bad in (M(41, 0, 0, 0), M(0, -41, 0, 0), M(0, 0, 205, 0), M(0, 0, 0, -205), M(0.5, 0, 0, 0)):
            with self.subTest(bad=bad):
                self.assertTrue(calibration.value_errors(bad))
        self.assertEqual(calibration.value_errors(M(40, -40, 204, -204)), [])

    def test_only_studios_calibrating_models_with_a_readable_link_are_accepted(self):
        cameo4 = graphtec.device_by_name("Silhouette Cameo 4")
        for device, readable in ((graphtec.device_by_name("Silhouette Cameo 3"), True),
                                 (graphtec.device_by_name("Silhouette Portrait 3"), True),
                                 (None, True), (cameo4, False)):
            with self.subTest(device=device, readable=readable):
                self.assertTrue(calibration.machine_errors(device, readable))
        for name in ("Silhouette Cameo 4", "Silhouette Cameo 5", "Silhouette Cameo 5 Alpha"):
            with self.subTest(name=name):
                self.assertEqual(calibration.machine_errors(graphtec.device_by_name(name), True), [])

    def test_a_value_the_cutter_does_not_read_back_is_refused(self):
        from tests.test_calibration import SimulatedCutter
        M = calibration.MachineCalibration
        self.assertEqual(calibration.readback_errors(M(10), M(10)), [])
        self.assertTrue(calibration.readback_errors(M(10), M(0)))
        with self.assertRaises(ValueError):
            calibration.write(SimulatedCutter(ignore_writes=True), M(10), sleep=lambda s: None)
        self.assertEqual(calibration.write(SimulatedCutter(), M(10), sleep=lambda s: None), M(10))

    def test_untouched_readings_are_not_stored(self):
        for kind, readings in (("offset", dict(x=0.0, y=0.0)), ("offset", dict(x=0.01, y=0.0)),
                               ("distance", dict(across=200.0, along=200.0)),
                               ("distance", dict(across=None, along=200.0))):
            with self.subTest(kind=kind, readings=readings):
                self.assertTrue(calibration.nothing_measured(kind, **readings))
        for kind, readings in (("offset", dict(x=0.05, y=0.0)), ("distance", dict(across=200.0, along=199.0)),
                               ("reset", {})):
            with self.subTest(kind=kind, readings=readings):
                self.assertFalse(calibration.nothing_measured(kind, **readings))

    def test_a_refused_write_sends_nothing(self):
        from tests.test_calibration import SimulatedCutter
        for cutter, target in ((SimulatedCutter(), calibration.MachineCalibration(99)),
                               (SimulatedCutter("Silhouette Cameo 3"), calibration.MachineCalibration(1)),
                               (SimulatedCutter(can_read=False), calibration.MachineCalibration(1))):
            with self.subTest(cutter=cutter.device.name, target=target):
                with self.assertRaises(ValueError):
                    calibration.write(cutter, target, sleep=lambda s: None)
                self.assertEqual(cutter.written, [])


class TestInstalledTools(unittest.TestCase):
    def cutter(self, *replies):
        cutter = FakeTransport(replies)
        cutter.device = graphtec.device_by_name("Silhouette Cameo 4")
        return cutter

    def test_requires_detected_autoblade_before_any_depth_job_motion(self):
        plan = [Step("write", b"M0,0\x03"), Step("write", b"FX1,1\x03TF0,1\x03")]
        for reply in (b" 0, 0\x03", b" 4, 2\x03", b"255,0\x03", b"29,0\x03",
                      b"2,0", b"2,x\x03", b"2\x03", b"2,256\x03"):
            with self.subTest(reply=reply):
                cutter = self.cutter(reply)
                with self.assertRaises(transport.TransportError):
                    cutter.run(plan)
                self.assertEqual(cutter.written, [b"\x1b\x15"])
        cutter = self.cutter(b" 2, 0\x03")
        cutter.run(plan)
        self.assertEqual(cutter.written, [b"\x1b\x15"] + [step.data for step in plan])

    def test_manual_depth_and_scan_only_use_original_writes(self):
        cutter = self.cutter()
        for data in (b"FX20,1\x03M0,0\x03", b"TB123,3918,5188,118,118\x03"):
            cutter.run([Step("write", data)])
        self.assertEqual(len(cutter.written), 2)
        self.assertNotIn(b"\x1b\x15", cutter.written)

    def test_status_preserves_unknown_ids_and_labels_each_holder(self):
        for raw, labels in ((b" 2, 0\x03", ("AutoBlade", "Empty")),
                            (b" 3, 4\x03", ("Deep-cut blade", "Kraft blade")),
                            (b"77,255\x03", ("Unknown tool (ID 77)", "No tool detected"))):
            cutter = self.cutter(b"2\x03", raw)
            self.assertEqual(cutter.status_with_tools(),
                             f"unloaded · Holder 1: {labels[0]} · Holder 2: {labels[1]}")
            self.assertEqual(cutter.written, [b"\x1b\x05", b"\x1b\x15"])
        old = self.cutter(b"0\x03")
        old.device = graphtec.device_by_name("Silhouette Cameo 3")
        self.assertIn("unavailable", old.status_with_tools())
        self.assertEqual(old.written, [b"\x1b\x05"])

    def test_status_and_tools_return_the_same_reply_without_polling_a_moving_cutter(self):
        cutter = self.cutter(b"0\x03", b"2,0\x03")
        self.assertEqual(cutter.status_and_tools(), ("ready · Holder 1: AutoBlade · Holder 2: Empty", (2, 0)))
        self.assertEqual(cutter.written, [b"\x1b\x05", b"\x1b\x15"])
        moving = self.cutter(b"1\x03")
        self.assertEqual(moving.status_and_tools(), ("moving", None))
        self.assertEqual(moving.written, [b"\x1b\x05"])

    def test_only_dual_carriage_models_accept_holder_two(self):
        settings = CutSettings(holder=2)
        self.assertEqual(settings.clamped(self.cutter().device).holder, 2)
        with self.assertRaisesRegex(ValueError, "holder 2"):
            settings.clamped(graphtec.device_by_name("Silhouette Portrait 3"))


class TestTransportRunFires(unittest.TestCase):
    """The expectation check between writing and cutting."""

    def _steps(self):
        return [
            Step("write", b"setup\x03", note="settings"),
            Step("expect", expect=graphtec.RESP_REGMARK_OK, note="marks found"),
            Step("write", b"cut\x03", note="paths"),
        ]

    def test_a_good_reply_lets_the_job_through(self):
        t = FakeTransport([graphtec.RESP_REGMARK_OK])
        sent = t.run(self._steps())
        self.assertEqual(sent, len(b"setup\x03") + len(b"cut\x03"))
        self.assertEqual(len(t.written), 2)

    def test_a_bad_reply_stops_before_the_cut(self):
        # The whole point: marks not found must not be followed by cutting.
        t = FakeTransport([b"    1\x03"])
        with self.assertRaises(transport.RegistrationFailed) as ctx:
            t.run(self._steps())
        self.assertIn("did not report which mark", str(ctx.exception))
        self.assertIn("No cut paths were sent", str(ctx.exception))
        self.assertEqual(len(t.written), 1)

    def test_silence_stops_before_the_cut_too(self):
        t = FakeTransport([])
        with self.assertRaises(transport.TransportError):
            t.run(self._steps())
        self.assertEqual(len(t.written), 1)

    def test_a_write_only_transport_refuses_to_pretend_it_read(self):
        class WriteOnly(transport.Transport):
            name = "writeonly"
            can_read = False

            def write(self, data):
                return len(data)

        with self.assertRaises(transport.TransportError):
            WriteOnly().read()

    def test_status_of_a_write_only_transport_is_unknown_not_ready(self):
        class WriteOnly(transport.Transport):
            name = "writeonly"
            can_read = False

            def write(self, data):
                return len(data)

        self.assertEqual(WriteOnly().status(), "unknown")

    def test_status_decodes_the_machine_states(self):
        for raw, word in ((b"0\x03", "ready"), (b"1\x03", "moving"),
                          (b"2\x03", "unloaded")):
            with self.subTest(state=word):
                self.assertEqual(FakeTransport([raw]).status(), word)

    def test_an_unterminated_status_is_reported_not_guessed(self):
        self.assertIn("unparsed", FakeTransport([b"xyz"]).status())


class TestFileTransportDoesNotFakeSuccess(unittest.TestCase):

    def test_it_records_the_unchecked_expectation_rather_than_passing_it(self):
        import tempfile
        import pathlib
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "spool.bin"
            logged = []
            with transport.FileTransport(path) as t:
                t.run([Step("write", b"a\x03"),
                       Step("expect", expect=graphtec.RESP_REGMARK_OK,
                            note="marks found")],
                      log=logged.append)
            self.assertTrue(any("not checked" in m for m in logged))
            self.assertEqual(path.read_bytes(), b"a\x03")

    def test_it_never_claims_it_can_read(self):
        import tempfile
        import pathlib
        with tempfile.TemporaryDirectory() as tmp:
            with transport.FileTransport(pathlib.Path(tmp) / "s.bin") as t:
                self.assertFalse(t.can_read)
                with self.assertRaises(transport.TransportError):
                    t.read()


class TestOpenTransportFires(unittest.TestCase):

    def test_an_unknown_preference_is_rejected(self):
        with self.assertRaises(transport.TransportError):
            transport.open_transport("carrier-pigeon")

    def test_the_file_transport_needs_a_path(self):
        with self.assertRaises(transport.TransportError):
            transport.open_transport("file")

    def test_no_cutter_produces_a_message_naming_every_route_tried(self):
        with mock.patch.object(transport, "PyUsbTransport",
                               side_effect=transport.NotFound("no cutter")), \
             mock.patch.object(transport, "find_devices", return_value=[]), \
             self.assertRaises(transport.NotFound) as ctx:
            transport.open_transport("auto")
        said = str(ctx.exception)
        self.assertIn("pyusb", said)
        self.assertIn("usblp", said)

    def test_windows_no_cutter_reports_pyusb_and_usbprint_routes(self):
        with mock.patch.object(transport.sys, "platform", "win32"), \
             mock.patch.object(transport, "PyUsbTransport",
                               side_effect=transport.TransportError("Operation not supported")), \
             mock.patch.object(transport, "_windows_usbprint_devices", return_value=[]), \
             self.assertRaises(transport.NotFound) as ctx:
            transport.open_transport("auto")
        said = str(ctx.exception)
        self.assertIn("pyusb", said)
        self.assertIn("usbprint", said)


class TestJobRefusalFires(unittest.TestCase):
    """job.blocked has to be non-empty for each thing it guards against."""

    def test_an_over_long_mark_blocks(self):
        j = job_mod.build(preset_name="Plain paper test",
                          mark_length_mm=regmarks.MAX_LENGTH_MM)
        self.assertTrue(j.blocked)

    def test_a_sheet_too_wide_for_the_cutter_blocks(self):
        j = job_mod.build(sheet="Letter", portrait=False,
                          cutter="Silhouette Portrait 2",
                          preset_name="Plain paper test")
        self.assertTrue(j.blocked)

    def test_a_clean_job_is_not_blocked(self):
        j = job_mod.build(sheet="Legal", portrait=True,
                          preset_name="Plain paper test")
        self.assertEqual(j.blocked, [])

    def test_imported_cross_mode_blocks(self):
        from cutline import importer
        art = importer.Imported(
            paths=(template.CutPath(((20, 20), (83, 20), (83, 108), (20, 108)), True),),
            width_mm=63.0, height_mm=88.0, source='test', scale_note='1:1')
        j = job_mod.build(preset_name="Plain paper test", imported=art, mode="cross")
        self.assertTrue(any("Cross-cut mode" in e for e in j.blocked), j.blocked)


class TestMatrixCopyRegistration(unittest.TestCase):
    """One printed sheet has one printed design: the other copies would cut where nothing is printed."""

    def build(self, copies, registration):
        path = template.CutPath(((60, 60), (80, 60), (80, 80), (60, 80)), True)
        return job_mod.build(imported=importer.Imported((path,), 100, 100, "part.svg", "mm"), copies=copies,
                             registration=registration)

    def test_only_several_copies_with_marks_are_refused(self):
        two = matrix_copy.Options(2, 1)
        self.assertIn(matrix_copy.REGISTRATION_ERROR, self.build(two, True).blocked)
        self.assertEqual(self.build(two, False).blocked, [])
        self.assertEqual(self.build(matrix_copy.Options(1, 1), True).blocked, [])
        self.assertEqual(self.build(matrix_copy.Options(1, 1, total=3, sheet=3), True).blocked, [],
                         "the same printed sheet, three times")
        self.assertEqual(self.build(matrix_copy.Options(2, 2, total=1), True).blocked, [], "one copy, left in place")
        self.assertIn(matrix_copy.REGISTRATION_ERROR, self.build(matrix_copy.Options(2, 1, total=3, sheet=2), True).blocked)
        self.assertEqual(self.build(None, True).blocked, [])
        moved = matrix_copy.Options(gap_x=200, gap_y=200, fill=True)   # one copy, moved to the margin
        self.assertIn(matrix_copy.REGISTRATION_ERROR, self.build(moved, True).blocked)

    def test_a_copy_that_runs_off_the_sheet_is_refused(self):
        self.assertTrue(self.build(matrix_copy.Options(20, 1), False).blocked)


class TestNestJobRegistration(unittest.TestCase):
    """Nesting moves the cuts away from where they were printed."""

    def test_a_nested_job_with_marks_is_refused(self):
        path = template.CutPath(((60, 60), (80, 60), (80, 80), (60, 80)), True)
        artwork = importer.Imported((path,), 100, 100, "part.svg", "mm")
        blocked = [job_mod.build(imported=artwork, nest=nest, registration=marks).blocked
                   for nest, marks in ((nest_job.Options(margin=60), True), (nest_job.Options(margin=60), False),
                                       (None, True))]
        self.assertIn(nest_job.REGISTRATION_ERROR, blocked[0])
        self.assertEqual(blocked[1:], [[], []])


class TestMarkZonesNeedRegistration(unittest.TestCase):
    """A shape over a mark's corner zone stops a job that scans the marks, and only that job."""

    BLOCK = "overlaps a registration-mark exclusion zone"

    def test_a_card_over_a_mark_zone_is_refused_only_when_the_marks_are_scanned(self):
        scanned = job_mod.build(bleed_mm=6.0)
        self.assertTrue(any(self.BLOCK in reason for reason in scanned.blocked))
        unscanned = job_mod.build(bleed_mm=6.0, registration=False)
        self.assertEqual(unscanned.collisions, [])
        self.assertEqual(unscanned.blocked, [])

    def test_a_mark_off_the_sheet_is_refused_only_when_the_marks_are_scanned(self):
        off = "a registration mark"
        scanned = job_mod.build(mark_insets_mm=(0, 0, 0, 0))
        self.assertTrue(any(off in reason for reason in scanned.blocked))
        unscanned = job_mod.build(mark_insets_mm=(0, 0, 0, 0), registration=False)
        self.assertFalse(any(off in reason for reason in unscanned.blocked))
        # A card off the sheet still stops the job either way.
        cards = regmarks.off_sheet(dataclasses.replace(unscanned.grid, cards=(geometry.Rect(-5, 10, 20, 20),)),
                                   unscanned.marks, marks=False)
        self.assertEqual(len(cards), 1)

    def test_an_imported_shape_in_a_page_corner_cuts_with_registration_off(self):
        import contextlib
        import io
        import tempfile
        from cutline import cli
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" viewBox="0 0 279.4 215.9">'
               '<rect x="4" y="4" width="40" height="30" fill="none" stroke="black" stroke-width="0.1"/></svg>')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "corner.svg"
            path.write_text(svg)
            for extra, code, blocked in (([], 1, True), (["--no-registration"], 0, False)):
                out = io.StringIO()
                with self.subTest(extra=extra), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    try:
                        result = cli.main(["cut", "--from", str(path), "--dry-run", *extra])
                    except SystemExit as stop:
                        result = stop.code
                    self.assertEqual(result, code)
                    self.assertEqual(self.BLOCK in out.getvalue(), blocked)


class TestUntestedMarkGeometry(unittest.TestCase):
    """Marks outside what Cutline sent before 2026-12-10 are allowed, with a warning
    wherever the job is described, and never a refusal by themselves."""

    WARNING = "have not been tested on a cutter"

    def warned(self, plan):
        return any(self.WARNING in w for w in plan.warnings)

    def test_every_earlier_sheet_builds_without_it(self):
        from cutline import layout_presets
        borderless = layout_presets.available()["scm-letter-standard-borderless"].options()
        for options in ({}, dict(sheet="A4"), borderless, dict(mark_inset_mm=3.5, portrait=True),
                        dict(mark_inset_mm=2.0, mark_thickness_mm=1.0), dict(mark_insets_mm=(10, 12, 10, 12)),
                        dict(mark_thickness_mm=0.5, mark_length_mm=8), dict(mark_square_mm=5.0, mark_anchor="center")):
            with self.subTest(options=options):
                self.assertFalse(self.warned(job_mod.build(**options)))

    def test_each_new_value_warns(self):
        for options, phrase in ((dict(mark_inset_mm=0.0), "inset 0 mm"), (dict(mark_inset_mm=1.9), "inset 1.9 mm"),
                                (dict(mark_thickness_mm=1.5), "1.5 mm lines"), (dict(mark_thickness_mm=1.05), "1.05 mm lines"),
                                (dict(mark_square_mm=6.0), "6 mm square"),
                                (dict(mark_anchor=regmarks.OUTER), "outer edge"),
                                (dict(mark_insets_mm=(10, 1, 10, 10)), "inset 1 mm")):
            with self.subTest(options=options):
                plan = job_mod.build(**options)
                warning = next(w for w in plan.warnings if self.WARNING in w)
                self.assertIn(phrase, warning)
                self.assertIn("Test Registration", warning)

    def test_a_cutter_not_told_the_marks_shape_says_so(self):
        options = dict(mark_thickness_mm=1.5, mark_length_mm=8)
        cameo4 = next(w for w in job_mod.build(**options).warnings if self.WARNING in w)
        self.assertNotIn("scans for", cameo4, "a Cameo 4 is told the arm and line")
        cameo3 = next(w for w in job_mod.build(cutter="Silhouette Cameo 3", **options).warnings if self.WARNING in w)
        self.assertIn("scans for 20 mm arms and 0.5 mm lines", cameo3)

    def test_it_never_blocks_a_job_by_itself(self):
        from pathlib import Path
        from cutline import stencilcraft
        sheet = Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "oracle" / "print-cut.stencilcraft"
        plan = job_mod.build(imported=stencilcraft.load(sheet), use_document_page=True)
        self.assertTrue(self.warned(plan))
        self.assertEqual(plan.blocked, [])

    def test_unregistered_jobs_do_not_warn(self):
        self.assertFalse(self.warned(job_mod.build(mark_thickness_mm=1.5, registration=False)))

    def test_the_command_line_summary_shows_it(self):
        import contextlib
        import io
        from cutline import cli
        for args, shown in (([], False), (["--mark-thickness", "1.5"], True)):
            out = io.StringIO()
            with self.subTest(args=args), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(cli.main(["cut", "--dry-run", *args]), 0)
                self.assertEqual(self.WARNING in out.getvalue(), shown)


class TestMarkLimitRefusal(unittest.TestCase):
    """The command line takes the same mark limits as Page Setup and Send (regmarks)."""

    def parse(self, *args):
        import contextlib
        import io
        from cutline import cli
        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(cli, "cmd_cut", return_value=0) as cut:
            try:
                cli.main(["cut", "--dry-run", *args])
            except SystemExit as stop:
                return stop.code
        return cut.call_args.args[0] if cut.called else None

    def test_values_outside_the_limits_are_refused(self):
        # The inset's ceiling on the command line is job.build's, regmarks.MAX_INSET_MM (86.36).
        for args in (["--mark-inset", "-0.5"], ["--mark-inset", "86.5"], ["--mark-thickness", "1.6"],
                     ["--mark-thickness", "0.4"], ["--mark-length", "20.5"], ["--mark-square", "6.5"],
                     ["--mark-square", "4.9"], ["--mark-insets", "10", "10", "87", "10"], ["--mark-anchor", "middle"]):
            with self.subTest(args=args):
                self.assertEqual(self.parse(*args), 2)

    def test_values_inside_the_limits_are_taken(self):
        for args, field, value in ((["--mark-inset", "0"], "mark_inset", 0.0),
                                   (["--mark-inset", "40"], "mark_inset", 40.0),
                                   (["--mark-thickness", "1.5"], "mark_thickness", 1.5),
                                   (["--mark-square", "6"], "mark_square", 6.0),
                                   (["--mark-anchor", "outer"], "mark_anchor", "outer")):
            with self.subTest(args=args):
                parsed = self.parse(*args)
                self.assertNotIn(parsed, (None, 2))
                self.assertEqual(getattr(parsed, field), value)

    def test_insets_job_build_takes_are_taken_and_warn(self):
        """Before 2026-12-10 the command line took insets up to 86.36 mm and sent them; past
        Page Setup's 40 mm they still build, with the never-cut-tested warning."""
        for args, field, value in ((["--mark-inset", "45"], "mark_inset", 45.0),
                                   (["--mark-inset", "86.36"], "mark_inset", 86.36),
                                   (["--mark-insets", "45", "10", "10", "10"], "mark_insets", [45.0, 10.0, 10.0, 10.0])):
            with self.subTest(args=args):
                parsed = self.parse(*args)
                self.assertNotIn(parsed, (None, 2))
                self.assertEqual(getattr(parsed, field), value)
        from cutline import cli
        with mock.patch.object(cli, "say") as say:
            self.assertEqual(cli.main(["cut", "--dry-run", "--sheet", "Letter", "--mark-inset", "45",
                                       "--mark-length", "8"]), 0)
        said = "\n".join(str(call.args[0]) for call in say.call_args_list if call.args)
        self.assertIn("inset 45 mm", said)
        self.assertIn("have not been tested on a cutter", said)


class TestDryRunEndsOnItsWarnings(unittest.TestCase):
    """A dry run whose job carries a warning never ends on the all-clear."""

    def last_line(self, *args):
        from cutline import cli
        with mock.patch.object(cli, "say") as say:
            self.assertEqual(cli.main(["cut", "--dry-run", *args]), 0)
        return str(say.call_args_list[-1].args[0])

    def test_the_last_line_says_a_warning_stands(self):
        warned = self.last_line("--mark-thickness", "1.5")      # marks never cut-tested
        self.assertIn("1 warning", warned)
        self.assertNotIn("everything checks out", warned)
        self.assertIn("Dry run passed", self.last_line())


class TestLayoutPresetMarkOptions(unittest.TestCase):
    """--layout-preset cuts against the marks its sheet prints: a mark option typed with it that
    the preset sets otherwise is not used, and the job's warnings say which (cli.build_from_args)."""

    def said(self, *args):
        from cutline import cli
        with mock.patch.object(cli, "say") as say:
            self.assertEqual(cli.main(["cut", "--layout-preset", "mtg-cameo-letter", "--dry-run", *args]), 0)
        return "\n".join(str(call.args[0]) for call in say.call_args_list if call.args)

    def test_mark_options_the_preset_overrides_are_named(self):
        said = self.said("--mark-square", "6", "--mark-anchor", "outer", "--mark-inset", "0")
        self.assertIn("! --layout-preset mtg-cameo-letter uses its own printed marks; "
                      "ignored --mark-inset, --mark-square, --mark-anchor.", said)

    def test_no_word_when_nothing_typed_is_overridden(self):
        """PASSES ON BASE: the silent half; the base says nothing in either case. It fails when
        the warning fires for options the preset does not change."""
        for args in ((), ("--mark-inset", "10")):      # the preset's own inset
            with self.subTest(args=args):
                self.assertNotIn("were not used", self.said(*args))
                self.assertNotIn("was not used", self.said(*args))


class TestApplyKerfWidth(unittest.TestCase):
    """--apply-kerf takes a width from 0 to 10 mm, or none for the document's own."""

    FRAME = Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "stencil-frame.stencilcraft"

    def said(self, *args):
        from cutline import cli
        with mock.patch.object(cli, "say") as say:
            try:
                code = cli.main(["cut", "--from", str(self.FRAME), "--no-registration", "--mark-inset", "3.5",
                                 "--sheet", "Letter", "--dry-run", *args])
            except SystemExit as stop:
                code = stop.code
        return code, "\n".join(str(call.args[0]) for call in say.call_args_list if call.args)

    def test_a_negative_width_is_refused_not_taken_for_the_document_s(self):
        code, said = self.said("--apply-kerf", "-1")
        self.assertEqual(code, 1)
        self.assertIn("kerf width must be from 0 to 10 mm", said)
        self.assertNotIn("compensated for kerf", said)

    def test_a_zero_width_says_it_was_asked_for(self):
        _code, said = self.said("--apply-kerf", "0")
        self.assertIn("Document kerf (0.2 mm) ignored: kerf set to 0.", said)
        self.assertNotIn("Kerf compensation applied", said)
        self.assertNotIn("compensated for kerf", said)


class TestStencilCraftSaveNotes(unittest.TestCase):
    """Saving as .stencilcraft names what StencilCraft has no field for (stencilcraft._not_written)."""

    def notes(self, project):
        from cutline import stencilcraft
        return stencilcraft.document(project)[1]

    def test_each_thing_not_written_is_named(self):
        box = editor_model.Shape("Rectangle", 10, 10, 20, 20)
        plain = editor_model.Project(200, 200, (box,))
        for change, phrase in (
                (dict(registration=editor_model.Registration(10.0, 10.0, 1.0, regmarks.THREE)), "registration marks"),
                (dict(shapes=(editor_model.Shape("Rectangle", 10, 10, 20, 20, line_style="dashed"),)), "line style"),
                (dict(shapes=(editor_model.Shape("Rectangle", 10, 10, 20, 20, shadow=(1.0, 1.0, "#000000", 50)),)),
                 "shadow"),
                (dict(shapes=(editor_model.Shape("Rectangle", 10, 10, 20, 20, sketch=(2.0, 45, False, True)),)),
                 "sketch fill"),
                (dict(mat=next(iter(graphtec.MATS))), "cutting mat")):
            with self.subTest(phrase):
                notes = self.notes(dataclasses.replace(plain, **change))
                self.assertTrue(any(phrase in note and ("not saved" in note or "saved as solid" in note) for note in notes),
                        notes)

    def test_an_outline_a_sketch_fill_leaves_out_is_not_cut_there_either(self):
        from cutline import editor_model, stencilcraft
        box = editor_model.Shape("Rectangle", 10, 10, 20, 20, sketch=(2.0, 45, False, True))
        for outline in (True, False):
            shape = dataclasses.replace(box, sketch=(2.0, 45, False, outline))
            document, notes = stencilcraft.document(editor_model.Project(200, 200, (shape,)))
            self.assertEqual([op["kind"] for op in document["operations"]], ["cut"] if outline else [])
            self.assertEqual(any("do not cut" in note for note in notes), not outline)

    def test_a_design_stencilcraft_holds_whole_saves_without_a_note(self):
        """PASSES ON BASE: the half that must stay quiet; the base says nothing either way. It
        fails when a note is given for a design StencilCraft can hold."""
        box = editor_model.Shape("Rectangle", 10, 10, 20, 20, stroke="#ff0000", line_width_mm=0.5)
        self.assertEqual(self.notes(editor_model.Project(200, 200, (box,), layers=(editor_model.Layer("A"),))), [])


class TestSketchFillDensity(unittest.TestCase):
    """A sketch fill with too many lines is refused before it is worked out (sketch._work)."""

    def setUp(self):
        from cutline import sketch
        sketch._cache.clear()   # lines already worked out are not refused

    def shape(self, spacing):
        return editor_model.Shape("Ellipse", 10, 10, 190, 190, sketch=(spacing, 45, True, True))

    def test_too_many_lines_are_refused(self):
        from cutline import sketch
        with mock.patch.object(sketch, "MAX_WORK", 20_000):
            dense = self.shape(0.2)
            with self.assertRaisesRegex(ValueError, "Increase its line spacing"):
                editor_model.set_sketch((dataclasses.replace(dense, sketch=()),), (0,), dense.sketch)
            project = editor_model.Project(215.9, 279.4, (dense,))
            verdict, reason = editor_model.send_handoff(project, None, None)
            self.assertEqual(verdict, "invalid")
            self.assertIn("Increase its line spacing", reason)

    def test_too_many_dashes_waves_or_rings_are_refused(self):
        for fill in (("dashes", 0.2, 0, True), ("waves", 0.2, 0, True), ("concentric", 0.2, 0, True)):
            with self.subTest(fill=fill):
                shape = editor_model.Shape("Rectangle", 10, 10, 190, 190, sketch=fill)
                project = editor_model.Project(215.9, 279.4, (shape,))
                verdict, reason = editor_model.send_handoff(project, None, None)
                self.assertEqual(verdict, "invalid")
                self.assertIn("Increase its line spacing", reason)
                project = dataclasses.replace(project, shapes=(dataclasses.replace(shape, sketch=(fill[0], 5, 0, True)),))
                self.assertEqual(editor_model.send_handoff(project, None, None), ("apply", "Cut"))

    def test_an_ordinary_sketch_is_not(self):
        project = editor_model.Project(215.9, 279.4, (self.shape(10.0),))
        self.assertEqual(editor_model.send_handoff(project, None, None), ("apply", "Cut"))
        self.assertGreater(len(project.artwork().paths), 20)


class TestSketchEdgeDensity(unittest.TestCase):
    """A sketch edge with too many dots or points, or dots that would overlap, is refused (sketch_edge.marks)."""

    def verdict(self, *edge, width=190):
        editor_model._edge_marks.cache_clear()   # an edge already worked out is not refused
        shape = editor_model.Shape("Rectangle", 10, 10, width, 190, edge=edge)
        return editor_model.send_handoff(editor_model.Project(215.9, 279.4, (shape,)), None, None)

    def test_too_much_is_refused(self):
        for edge, reason in ((("dots", 0.2, 0.2), "Increase its dot spacing"), (("dots", 2, 3), "too large"),
                             (("sketch", 10, 0.1), "Lower its strokes")):
            with self.subTest(edge=edge), mock.patch.object(sketch_edge, "MAX_DOTS", 3000), \
                    mock.patch.object(sketch_edge, "MAX_POINTS", 20_000):
                verdict, said = self.verdict(*edge)
                self.assertEqual(verdict, "invalid")
                self.assertIn(reason, said)

    def test_many_outlines_shorter_than_the_spacing_are_counted(self):
        rings = [(((x, y), (x + 1, y), (x, y + 1)), True) for x in range(0, 200, 2) for y in range(0, 200, 2)]
        with self.assertRaisesRegex(ValueError, "Increase its dot spacing"):
            sketch_edge.marks(rings, ("dots", 100, 0.2))
        self.assertEqual(len(sketch_edge.marks(rings[:4000], ("dots", 100, 0.2))), 4000)
        # The two ends of a line shorter than a dot share one.
        lines = [((ring[0], (ring[0][0] + 0.1, ring[0][1])), False) for ring, _closed in rings[:4000]]
        self.assertEqual(len(sketch_edge.marks(lines, ("dots", 100, 0.2))), 4000)

    def test_ordinary_edges_are_not(self):
        for edge in (("dots", 2, 0.8), ("stipple", 2, 0.8), ("sketch", 3, 0.4)):
            with self.subTest(edge=edge):
                self.assertEqual(self.verdict(*edge), ("apply", "Cut"))


class TestStippleDensity(unittest.TestCase):
    """A stipple fill with too many dots, or dots that would overlap, is refused (stipple.dots)."""

    def setUp(self):
        from cutline import sketch
        sketch._cache.clear()   # dots already worked out are not refused

    def verdict(self, density, size):
        shape = editor_model.Shape("Rectangle", 10, 10, 190, 190, sketch=("stipple", density, size, True))
        return editor_model.send_handoff(editor_model.Project(215.9, 279.4, (shape,)), None, None)

    def test_too_many_dots_are_refused(self):
        verdict, reason = self.verdict(400, 0.2)
        self.assertEqual(verdict, "invalid")
        self.assertIn("Lower its density", reason)

    def test_dots_that_overlap_are_refused(self):
        verdict, reason = self.verdict(5, 9)
        self.assertEqual(verdict, "invalid")
        self.assertIn("too large", reason)

    def test_an_ordinary_stipple_fill_is_not(self):
        self.assertEqual(self.verdict(5, 0.8), ("apply", "Cut"))


class TestUnopenableProjectGuard(unittest.TestCase):
    """Cutline never writes a project file it would refuse to open (editor_model.unsaveable)."""

    def setUp(self):
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / "design.scc-template"

    def test_a_project_that_would_not_open_is_not_written(self):
        self.target.write_text("old")
        kept = editor_model.Project(100, 100, (editor_model.Shape("Rectangle", 10, 10, 20, 20),),
                                    extra='{"images": [{"png_base64": "' + "A" * 64 + '"}]}')
        wide = editor_model.Project(100, 100, (), kerf=editor_model.Kerf(15.0, True))
        # Kept data that is not one JSON object: project_from_document would refuse it.
        listed = editor_model.Project(100, 100, (editor_model.Shape("Rectangle", 10, 10, 20, 20, extra="[1, 2]"),))
        for project, patch, phrase in ((kept, 32, "larger than"), (wide, editor_model.MAX_EXTRA_CHARS, "kerf"),
                                       (listed, editor_model.MAX_EXTRA_CHARS, "is not valid")):
            with self.subTest(phrase), mock.patch.object(editor_model, "MAX_EXTRA_CHARS", patch), \
                    self.assertRaisesRegex(ValueError, f"cannot be saved as a Cutline project.*{phrase}"):
                editor_model.save_project(self.target, project)
            self.assertEqual(self.target.read_text(), "old")

    def test_a_project_that_opens_again_is_written(self):
        """PASSES ON BASE: the half that must still save; the base saves every project. It fails
        when the guard refuses a project Cutline can open again."""
        project = editor_model.Project(100, 100, (editor_model.Shape("Rectangle", 10, 10, 20, 20),),
                                       kerf=editor_model.Kerf(0.2, True), extra='{"meta": {"title": "x"}}')
        editor_model.save_project(self.target, project)
        self.assertEqual(editor_model.load_project(self.target), project)

    def test_a_stencilcraft_kerf_cutline_cannot_use_is_named_and_kept_aside(self):
        import json
        from cutline import stencilcraft
        frame = Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "stencil-frame.stencilcraft"
        doc = json.loads(frame.read_text())
        doc["kerf"]["width_mm"] = 15.0
        project, notes = stencilcraft.to_project(frame, json.dumps(doc).encode())
        self.assertIsNone(project.kerf)
        self.assertIn("kerf of 15 mm is not used", notes)
        self.assertEqual(editor_model.unsaveable(project), "")

    def test_a_design_too_big_for_a_project_says_so_when_it_opens(self):
        from cutline import stencilcraft
        features = Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "oracle" / "features.stencilcraft"
        with mock.patch.object(editor_model, "MAX_EXTRA_CHARS", 64):
            _project, notes = stencilcraft.to_project(features)
        self.assertIn("too large to save as a Cutline design", notes)
        _project, notes = stencilcraft.to_project(features)
        self.assertNotIn("not as a Cutline project", notes)


class TestHiddenContoursAreCounted(unittest.TestCase):
    """Contours a StencilCraft shape hides (production.hidden_contours) are left out, and counted."""

    FEATURES = Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "oracle" / "features.stencilcraft"

    def opened(self, hidden):
        import json
        from cutline import stencilcraft
        doc = json.loads(self.FEATURES.read_text())
        if hidden is not None:
            # Shape 7, the 30 mm square with its 14 mm hole: hide the hole (contour 1).
            next(s for s in doc["shapes"] if s["id"] == 7)["production"]["hidden_contours"] = hidden
        data = json.dumps(doc).encode()
        # Send and `cutline cut --from` read through load(); Design through to_project().
        return stencilcraft.load(self.FEATURES, data=data).warnings, stencilcraft.to_project(self.FEATURES, data)[1]

    def test_a_hidden_contour_is_counted_where_it_is_left_out(self):
        warnings, notes = self.opened([1, 9])         # 9 names no contour, so it removes nothing
        self.assertIn("1 hidden contour not cut.", warnings)
        self.assertIn("1 hidden contour left out.", notes)

    def test_nothing_hidden_nothing_counted(self):
        """PASSES ON BASE: the half that must stay quiet. It fails when the count is given for
        a document that hides nothing."""
        warnings, notes = self.opened(None)
        self.assertFalse(any("hidden_contours" in w for w in warnings))
        self.assertNotIn("hidden_contours", notes)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------
# the verifier proving itself
# --------------------------------------------------------------------------

class TestVerifierLiveness(unittest.TestCase):
    """The check that the checks are running at all.

    `expectations_met` printing an all-clear table is the last thing between
    a wrong stream and the blade. A verifier that always returned ok would
    print exactly the same table, so each job corrupts its own stream four
    ways and confirms the checks reject it, in the same run.
    """

    def setUp(self):
        self.job = job_mod.build(preset_name="Plain paper test")
        from cutline import verify
        self.verify = verify
        self.args = (self.job.grid, self.job.marks, self.job.settings,
                     self.job.device, self.job.mode)
        self.kwargs = dict(cards=self.job.grid.cards,
                           offset_mm=self.job.offset_mm)

    def test_a_healthy_verifier_catches_every_probe(self):
        missed = self.verify.liveness_failures(
            self.job.stream, *self.args, **self.kwargs)
        self.assertEqual(missed, [])

    def test_every_probe_actually_changes_the_stream(self):
        # A probe that silently no-ops would report "caught" forever.
        for label, corrupt in self.verify.PROBES:
            with self.subTest(probe=label):
                broken = corrupt(self.job.stream)
                self.assertIsNotNone(broken, f"{label} produced nothing")
                self.assertNotEqual(broken, self.job.stream)

    def _real_rows(self):
        """The row set a healthy run produces, so a mock can keep its shape.

        A mock returning no rows would look like a run where none of the
        checks exist, and every probe would be skipped as inapplicable
        rather than reported - which is the correct behavior for an
        unregistered job and the wrong answer here.
        """
        _, rows = self.verify.expectations_met(
            self.job.stream, *self.args, **self.kwargs)
        return rows

    def test_a_blind_verifier_is_detected(self):
        # The case the whole mechanism exists for: every check says yes, no
        # matter what it is given.
        import unittest.mock as mock
        rows = self._real_rows()
        with mock.patch.object(self.verify, "expectations_met",
                               return_value=(True, rows)):
            missed = self.verify.liveness_failures(
                self.job.stream, *self.args, **self.kwargs)
        self.assertEqual(len(missed), len(self.verify.PROBES))
        self.assertTrue(all("still passed" in m for m in missed))

    def test_a_verifier_that_raises_is_detected_not_swallowed(self):
        # The leading control meets it first, so the whole run is declared
        # unattributable rather than reporting each probe separately.
        import unittest.mock as mock
        with mock.patch.object(self.verify, "expectations_met",
                               side_effect=RuntimeError("boom")):
            missed = self.verify.liveness_failures(
                self.job.stream, *self.args, **self.kwargs)
        self.assertTrue(missed)
        self.assertIn("raised", missed[0])

    def test_each_probe_is_caught_by_the_check_it_targets(self):
        """Not merely rejected - rejected by the right check.

        A probe caught by some other check looks live while the one it was
        written for stays unproven. The position probe used to do exactly
        that: shifting only the path's start point broke the loop, so
        `closed loops` objected and `card position error` was never
        consulted.
        """
        for label, corrupt in self.verify.PROBES:
            with self.subTest(probe=label):
                broken = corrupt(self.job.stream)
                self.assertIsNotNone(broken)
                ok, rows = self.verify.expectations_met(
                    broken, *self.args, **self.kwargs)
                self.assertFalse(ok)
                failed = {r.label for r in rows if not r.ok}
                self.assertIn(label, failed,
                              f"{label!r} was rejected by {failed} instead")

    def test_a_probe_caught_by_the_wrong_check_is_reported(self):
        # Synthesize the shape: rejected, but never by the named check.
        import unittest.mock as mock
        Row = self.verify.Row
        # Every real check present and passing, plus one unrelated failure:
        # rejected, but never by the check any probe names.
        rows = self._real_rows() + [Row("something else", "x", "y", False)]
        with mock.patch.object(self.verify, "expectations_met",
                               return_value=(False, rows)):
            missed = self.verify.liveness_failures(
                self.job.stream, *self.args, **self.kwargs)
        self.assertEqual(len(missed), len(self.verify.PROBES))
        self.assertTrue(all("still unproven" in m for m in missed))

    def test_the_position_probe_keeps_the_card_closed_and_its_size(self):
        # If it did not, it would be caught by closure or size instead.
        broken = self.verify._corrupt_position(self.job.stream)
        d = self.verify.decode(broken).trimmed()   # Software Overcut's leads off, as the verifier judges it
        self.assertEqual(len(d.closed_paths), len(d.paths))
        for box in d.path_bboxes():
            self.assertAlmostEqual(box.w, 63.0, delta=0.1)
            self.assertAlmostEqual(box.h, 88.0, delta=0.1)

    def test_the_size_probe_keeps_the_card_closed_and_its_origin(self):
        broken = self.verify._corrupt_size(self.job.stream)
        clean = self.verify.decode(self.job.stream).trimmed().path_bboxes()[0]
        d = self.verify.decode(broken).trimmed()
        self.assertEqual(len(d.closed_paths), len(d.paths))
        grown = d.path_bboxes()[0]
        self.assertAlmostEqual(grown.x, clean.x, delta=0.01)
        self.assertAlmostEqual(grown.y, clean.y, delta=0.01)
        self.assertAlmostEqual(grown.h, clean.h + 1.0, delta=0.05)

    def test_every_load_bearing_check_has_a_probe(self):
        # The checks whose failure would ruin a sheet or the mat.
        targeted = {label for label, _ in self.verify.PROBES}
        for needed in ("blade force", "speed", "card position error",
                       "card size error", "cuts inside the marks",
                       "cut paths", "registration preamble",
                       "scan window length"):
            self.assertIn(needed, targeted)

    def test_a_check_already_failing_gives_its_probe_no_free_pass(self):
        """The leading control.

        A check stuck failing on a healthy stream would be "hit" by its own
        probe without the probe doing anything, and the liveness report
        would read clean while that check was broken open.
        """
        import unittest.mock as mock
        real = self.verify.expectations_met
        Row = self.verify.Row

        def stuck(stream, *a, **k):
            ok, rows = real(stream, *a, **k)
            rows = [Row(r.label, r.want, r.got, False)
                    if r.label == "card size error" else r for r in rows]
            return all(r.ok for r in rows), rows

        with mock.patch.object(self.verify, "expectations_met", stuck):
            missed = self.verify.liveness_failures(
                self.job.stream, *self.args, **self.kwargs)
        self.assertTrue(any("already failing" in m and "card size" in m
                            for m in missed))

    def test_a_raising_baseline_makes_the_whole_run_inconclusive(self):
        import unittest.mock as mock
        with mock.patch.object(self.verify, "expectations_met",
                               side_effect=RuntimeError("boom")):
            missed = self.verify.liveness_failures(
                self.job.stream, *self.args, **self.kwargs)
        self.assertEqual(len(missed), 1)
        self.assertIn("nothing in this run is attributable", missed[0])

    def test_state_left_behind_by_a_probe_is_caught(self):
        """The trailing control: the same stream must verify the same way
        after the probes as before them."""
        import unittest.mock as mock
        real = self.verify.expectations_met
        calls = {"n": 0}

        def drifting(stream, *a, **k):
            calls["n"] += 1
            ok, rows = real(stream, *a, **k)
            # Healthy on the way in, broken on the way out.
            if stream == self.job.stream and calls["n"] > 1:
                rows = [self.verify.Row(r.label, r.want, r.got, False)
                        for r in rows]
                return False, rows
            return ok, rows

        with mock.patch.object(self.verify, "expectations_met", drifting):
            missed = self.verify.liveness_failures(
                self.job.stream, *self.args, **self.kwargs)
        self.assertTrue(any("left state behind" in m for m in missed))

    def test_the_controls_are_clean_on_a_healthy_run(self):
        missed = self.verify.liveness_failures(
            self.job.stream, *self.args, **self.kwargs)
        self.assertEqual(missed, [])

    def test_liveness_failures_block_the_job(self):
        j = job_mod.build(preset_name="Plain paper test")
        self.assertEqual(j.blocked, [])
        j.liveness_failures = ["blade force: still passed"]
        self.assertTrue(j.blocked)
        self.assertIn("not trustworthy", j.blocked[0])

    def test_a_blind_cut_start_guard_blocks_unregistered_jobs_and_samples(self):
        from cutline import cli, testcut
        options = dict(registration=False, start_offset_mm=(3, 5), min_start_y_mm=25)
        healthy = job_mod.build(**options)
        self.assertEqual(healthy.blocked, [])
        # The controls must not make a valid cut depend on room for a larger probe sheet.
        small = dataclasses.replace(healthy.device, width_mm=10, length_mm=10)
        sample = testcut.build(small, healthy.settings, sheet_w_mm=10, sheet_h_mm=10, size_mm=4,
                               margin_mm=2, start_offset_mm=(1, 1))
        self.assertEqual(sample.start_shift_mm, (1, 1))
        for guard, labels in (("start_shift_errors", ["near edge", "far edge", "sheet end", "existing overrun"]),
                              ("start_height_errors", ["fixed start height"])):
            with self.subTest(guard=guard), mock.patch.object(graphtec, guard, return_value=[]):
                blind = job_mod.build(**options)
                self.assertEqual([failure.split(":")[0] for failure in blind.liveness_failures], labels)
                self.assertIn("not trustworthy", blind.blocked[0])
                # The CLI must count pre-plot probes alongside the stream probes, not just their failures.
                total = len(self.verify.applicable_probes(blind.rows)) + 5
                with mock.patch.object(cli, "say") as output:
                    cli.show_checks(blind)
                lines = [call.args[0] for call in output.call_args_list if call.args]
                self.assertIn(f"{total - len(labels)}/{total} probes caught", "\n".join(lines))
                with self.assertRaisesRegex(ValueError, "not trustworthy"):
                    testcut.build(healthy.device, healthy.settings, **options)
                self.assertEqual(job_mod.build(registration=True).blocked, [])

    def test_an_unregistered_job_verifies_and_probes_cleanly(self):
        """`--no-registration` used to be unsendable.

        The verifier asserted the registration preamble, the mark type, the
        scan command and the scan window unconditionally, and measured
        positions against the mark origin. None of that exists on a job that
        cuts a blank sheet in sheet coordinates, so six checks failed and
        the job could never be sent. The leading control surfaced it: a
        probe cannot prove a check that was already red.
        """
        j = job_mod.build(preset_name="Plain paper test", registration=False)
        self.assertEqual(j.liveness_failures, [])
        self.assertEqual([r.label for r in j.rows if not r.ok], [])

    def test_an_unregistered_job_sends_no_scan_commands(self):
        j = job_mod.build(preset_name="Plain paper test", registration=False)
        from cutline import verify
        d = verify.decode(j.stream)
        self.assertIsNone(d.scan_command)
        self.assertFalse(d.preamble_present)

    def test_probes_for_checks_that_do_not_run_are_not_counted_missed(self):
        # The scan-window probe has nothing to aim at without registration.
        j = job_mod.build(preset_name="Plain paper test", registration=False)
        self.assertEqual(j.liveness_failures, [])


class TestEveryForceIsChecked(unittest.TestCase):
    """The hole a liveness probe found on its first run."""

    def test_a_wrong_force_anywhere_in_the_stream_is_caught(self):
        from cutline import verify
        job = job_mod.build(preset_name="Plain paper test")
        # The Cameo 4 dialect sends the pressure twice. Corrupting only the
        # first used to pass, because the check read only the last.
        broken = verify._corrupt_force(job.stream)
        ok, rows = verify.expectations_met(
            broken, job.grid, job.marks, job.settings, job.device, job.mode,
            cards=job.grid.cards, offset_mm=job.offset_mm)
        self.assertFalse(ok)
        self.assertTrue(any(r.label == "blade force" and not r.ok
                            for r in rows))

    def test_the_decoder_records_every_force_not_just_the_last(self):
        from cutline import verify
        job = job_mod.build(preset_name="Plain paper test")
        d = verify.decode(job.stream)
        self.assertGreater(len(d.forces), 1)
        self.assertEqual(set(d.forces), {job.settings.force})


class TestLockedObjectGuard(unittest.TestCase):
    """Locked shapes are refused by the shared lock check; unlocked ones pass."""

    def test_locked_selection_fires_and_unlocked_selection_passes(self):
        from cutline import editor_model
        shapes = (
            editor_model.Shape("Rectangle", 10, 10, 40, 30, locked=True),
            editor_model.Shape("Ellipse", 70, 10, 30, 30, locked=False),
        )
        self.assertTrue(editor_model.has_locked(shapes, (0,)))
        self.assertTrue(editor_model.has_locked(shapes, (0, 1)))
        self.assertFalse(editor_model.has_locked(shapes, (1,)))
        self.assertFalse(editor_model.has_locked(shapes, ()))
        # Eraser also leaves locked objects intact.
        out, changed = editor_model.erase(shapes, (0,), ((5, 25), (55, 25)), 3.0)
        self.assertFalse(changed)
        self.assertEqual(out, shapes)


class TestWarpImageGuard(unittest.TestCase):
    def test_a_placed_image_refuses_the_warp_and_its_absence_does_not(self):
        from cutline import sticker_assets, warp
        photo = editor_model.Shape("Sticker", 0, 0, 10, 10, sticker=sticker_assets.Sticker("", "photo.png"))
        shapes = (editor_model.Shape("Rectangle"), photo)
        with self.assertRaisesRegex(ValueError, "Placed images"):
            warp.warp_selection(shapes, (0, 1), "arch", 50)
        out, _made = warp.warp_selection(shapes, (0,), "arch", 50)
        self.assertNotEqual(out[0], shapes[0])
        self.assertIs(out[1], photo)


class TestRhinestoneGuards(unittest.TestCase):
    def refuses(self, message, shapes, **settings):
        from cutline import rhinestone
        with self.assertRaisesRegex(ValueError, message):
            rhinestone.add_stones(shapes, range(len(shapes)), rhinestone.Settings(**settings))

    def test_stones_that_cannot_be_placed_are_refused_and_others_are_not(self):
        from cutline import rhinestone, sticker_assets
        box = editor_model.Shape("Rectangle", 10, 10, 40, 40)
        line = editor_model.Shape("Line", 10, 10, 40, 40)
        photo = editor_model.Shape("Sticker", 0, 0, 10, 10, sticker=sticker_assets.Sticker("", "photo.png"))
        out, made = rhinestone.add_stones((box, line), (0, 1), rhinestone.Settings())
        self.assertEqual(len(made), 2)
        self.refuses("Select a shape", ())
        self.refuses("Select a shape", (out[made[0]],))
        self.refuses("placed image", (box, photo))
        self.refuses("closed shape", (line,), place="linear")
        self.refuses("No stone fits", (editor_model.Shape("Rectangle", 0, 0, 2, 40),), place="linear")
        self.refuses("No stone fits", (editor_model.Shape("Rectangle", 0, 0, 2, 40),), place="radial")
        self.refuses("hole diameter", (box,), hole_mm=0)
        self.refuses("hole diameter", (box,), hole_mm=float("nan"))
        self.refuses("spacing", (box,), spacing_mm=0.1)
        big = editor_model.Shape("Rectangle", 0, 0, 900, 900)
        rhinestone.add_stones((big,), (0,), rhinestone.Settings(hole_mm=1))
        for place in ("linear", "radial"):
            self.refuses("more than", (big,), hole_mm=1, place=place)
        stone = ("SS6", 2.6)
        self.refuses("up to 12", (box,), pattern=(stone,) * 13)
        rhinestone.add_stones((box,), (0,), rhinestone.Settings(pattern=(stone,) * 12))
        self.refuses("hole diameter", (box,), pattern=(stone, ("SS6", 0)))

    def test_single_stones_that_cannot_be_placed_or_removed_are_refused(self):
        from dataclasses import replace
        from cutline import rhinestone

        def click(shapes, point, **settings):
            return rhinestone.click(editor_model.Project(216, 279, shapes), point, rhinestone.Settings(**settings))[0]

        shapes = click((), (50, 50))
        with self.assertRaisesRegex(ValueError, "Too close"):
            click(shapes, (53, 50))
        self.assertEqual(len(rhinestone.holes(click(shapes, (54, 50))[0])), 2)
        with self.assertRaisesRegex(ValueError, "Unlock"):
            click((replace(shapes[0], locked=True),), (50, 50))
        self.assertEqual(click(shapes, (50, 50)), ())
        with self.assertRaisesRegex(ValueError, "hole diameter"):
            click((), (50, 50), hole_mm=0)
        with mock.patch.object(rhinestone, "MAX_STONES", 1), self.assertRaisesRegex(ValueError, "the most"):
            click(shapes, (90, 50))

    def test_own_stones_that_cannot_be_saved_are_refused(self):
        from cutline import rhinestone
        self.assertEqual(rhinestone.check_stone("Pearl", 4, 4), ("Pearl", 4.0, 4.0))
        for message, name, stone, hole in (("stone name", " ", 4, 4.4), ("stone name", "x" * 41, 4, 4.4),
                                           ("standard size", "ss10", 4, 4.4), ("stone diameter", "Pearl", 0.5, 4.4),
                                           ("hole diameter", "Pearl", 4, 21), ("smaller than", "Pearl", 4, 3.9)):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                rhinestone.check_stone(name, stone, hole)


class TestEmbossGuards(unittest.TestCase):
    def refuses(self, message, shapes, **settings):
        from cutline import emboss
        with self.assertRaisesRegex(ValueError, message):
            emboss.add_lines(shapes, range(len(shapes)), emboss.Settings(**settings))

    def test_lines_that_cannot_be_pressed_are_refused_and_others_are_not(self):
        from cutline import emboss, sticker_assets
        box = editor_model.Shape("Rectangle", 10, 10, 40, 40)
        line = editor_model.Shape("Line", 10, 10, 40, 40)
        narrow = editor_model.Shape("Rectangle", 0, 0, 2, 40)
        photo = editor_model.Shape("Sticker", 0, 0, 10, 10, sticker=sticker_assets.Sticker("", "photo.png"))
        out, made = emboss.add_lines((box, line), (0, 1), emboss.Settings())
        self.assertEqual(len(made), 2)
        self.refuses("Select a shape", ())
        self.refuses("Select a shape", (out[made[0]],))
        self.refuses("placed image", (box, photo))
        self.refuses("closed shape", (line,), pattern="lines")
        self.refuses("closed shape", (line,), score=True)
        self.refuses("No emboss line fits", (narrow,), score=True, tip="wide")
        self.assertTrue(emboss.add_lines((narrow,), (0,), emboss.Settings(score=True))[1])
        self.refuses("spacing", (box,), spacing_mm=0.1)
        self.refuses("spacing", (box,), spacing_mm=float("nan"))
        self.refuses("emboss lines", (box,), score=True, passes=11)
        big = editor_model.Shape("Rectangle", 0, 0, 900, 900)
        for pattern in ("concentric", "spiral"):
            self.assertTrue(emboss.add_lines((big,), (0,), emboss.Settings(pattern, 5))[1])
            self.refuses("too many lines", (big,), pattern=pattern, spacing_mm=0.5)

    def test_a_mirrored_design_is_refused_only_with_registration_marks(self):
        from cutline import emboss
        project = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 60, 60, 40, 40),))
        for mirrored, registration in ((False, False), (False, True), (True, False), (True, True)):
            built = job_mod.build(imported=dataclasses.replace(project, mirrored=mirrored).artwork(),
                                  use_document_page=True, registration=registration)
            with self.subTest(mirrored=mirrored, registration=registration):
                self.assertEqual(built.blocked, [emboss.MIRROR_WITH_MARKS] if mirrored and registration else [])


class TestLayerDropGuard(unittest.TestCase):
    """Objects dragged in the Layers panel never land on a hidden or locked layer."""

    def test_drop_onto_hidden_or_locked_layer_fires_and_open_layer_passes(self):
        from cutline import editor_model
        from dataclasses import replace
        shapes = (editor_model.Shape("Rectangle", 10, 10, 40, 30, layer="Open"),
                  editor_model.Shape("Ellipse", 70, 10, 30, 30, layer="Shut"))
        project = editor_model.Project(279.4, 215.9, shapes, layers=(
            editor_model.Layer("Open"), editor_model.Layer("Shut", locked=True), editor_model.Layer("Off", visible=False)))
        for target in ("Shut", "Off"):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "locked|hidden"):
                editor_model.drop_objects(project, (0,), target)
        moved, _ = editor_model.drop_objects(project, (1,), "Open")
        self.assertEqual(moved.shapes[0].layer, "Open")
        self.assertEqual(moved.shapes[1].layer, "Open")
        unlocked = replace(project, layers=(editor_model.Layer("Open"), editor_model.Layer("Shut"),
                                            editor_model.Layer("Off", visible=False)))
        self.assertEqual(editor_model.drop_objects(unlocked, (0,), "Shut")[0].shapes[1].layer, "Shut")


class TestEmbroideryImportGuards(unittest.TestCase):
    """Firing cases for the embroidery reader: a damaged file is refused, never cut in part."""

    FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "embroidery"

    def load(self, suffix, data):
        from cutline import importer
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "design" + suffix)
            path.write_bytes(data)
            return importer.load(path)

    def refused(self, suffix, data, message):
        from cutline import importer
        with self.assertRaisesRegex(importer.ImportError_, message):
            self.load(suffix, data)

    def test_a_file_cut_short_is_refused_at_every_length(self):
        from cutline import importer
        # The bytes after the stitches (PES pictures, XXX colors) are not needed to cut.
        for suffix, start, end in ((".pes", 532, b"\xff\x00"), (".dst", 512, b"\x00\x00\xf3"),
                                   (".jef", 116, b"\x80\x10"), (".xxx", 256, b"\x7f\x7f\x02\x14")):
            data = (self.FIXTURES / f"applique{suffix}").read_bytes()
            stitches_end = data.index(end, start) + len(end)
            self.assertEqual(len(self.load(suffix, data[:stitches_end]).paths), 4)
            for length in range(stitches_end):
                with self.subTest(suffix=suffix, length=length), self.assertRaises(importer.ImportError_):
                    self.load(suffix, data[:length])

    def test_damaged_stitches_and_headers_are_refused(self):
        self.refused(".dst", bytes(512) + b"\x01\x00\x00" + b"\x00\x00\xf3", "damaged stitch at byte 512")
        self.refused(".exp", b"\x05\x05\x05\x05\x05", "ends before its stitches")
        for suffix, data in ((".exp", b"\x05\x05\x80\x55\x00\x00"),
                             (".jef", (116).to_bytes(4, "little") + bytes(112) + b"\x80\x55\x00\x00"),
                             (".xxx", bytes(256) + b"\x7f\x55\x00\x00")):
            self.refused(suffix, data, "unknown stitch command")
        self.refused(".jef", (30).to_bytes(4, "little") + bytes(200), "overlap its header")
        self.refused(".jef", b"\xff" * 200, "thread changes")
        self.refused(".pes", b"PK\x03\x04" + bytes(600), "not a PES file")
        self.refused(".pes", b"#PES0060" + b"\xff" * 600, "outside the file")
        self.refused(".pes", b"#PES0060" + (100).to_bytes(4, "little") + bytes(900), "not where its header says")
        for suffix in (".pes", ".dst", ".exp", ".jef", ".xxx"):
            self.refused(suffix, b"", "PES file|before its stitches|no lines|outside the file")

    def test_oversized_files_are_refused(self):
        from cutline import embroidery
        stitches = (self.FIXTURES / "applique.exp").read_bytes()
        for limit, value, message in (("MAX_BYTES", len(stitches) - 1, "size limit"), ("MAX_PATHS", 3, "separate lines"),
                                      ("MAX_THREADS", 2, "thread changes")):
            with self.subTest(limit=limit):
                self.assertEqual(len(self.load(".exp", stitches).paths), 4)
                with mock.patch.object(embroidery, limit, value):
                    self.refused(".exp", stitches, message)


class TestStencilCraftImportGuards(unittest.TestCase):
    """Firing cases for the StencilCraft reader's refusals: a newer format and an oversized file."""

    def test_a_newer_format_version_and_an_oversized_file_are_refused(self):
        import json
        import pathlib
        import tempfile
        from cutline import importer, stencilcraft

        starter = pathlib.Path(__file__).parent / "fixtures/stencilcraft/starter.stencilcraft"
        self.assertEqual(len(importer.load(starter).paths), 2)   # the engrave line is not cut
        doc = json.loads(starter.read_text())
        doc["stencilcraft"]["version"] = 3
        with tempfile.TemporaryDirectory() as folder:
            newer = pathlib.Path(folder, "newer.stencilcraft")
            newer.write_text(json.dumps(doc))
            with self.assertRaisesRegex(importer.ImportError_, "newer format, version 3"):
                importer.load(newer)
        with mock.patch.object(stencilcraft, "MAX_BYTES", starter.stat().st_size - 1), \
                self.assertRaisesRegex(importer.ImportError_, "size limit"):
            importer.load(starter)


class TestStencilCraftHostileInput(unittest.TestCase):
    """Firing cases for the StencilCraft reader's guards against hostile input: a number too
    large for a float (stencilcraft._finite), the point cap checked while flattening
    (stencilcraft._spend), and a layer's overrides in Cutline's own member
    (stencilcraft._override_pairs). Each test also takes the answer that lets input through."""

    def setUp(self):
        import json
        import pathlib
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.starter = pathlib.Path(__file__).parent / "fixtures/stencilcraft/starter.stencilcraft"
        self.fresh = lambda: json.loads(self.starter.read_text())
        self.dumps = json.dumps

    def write(self, doc, name="doc.stencilcraft"):
        target = self.folder / name
        target.write_text(self.dumps(doc))
        return target

    def test_a_number_too_large_for_a_float_is_refused_or_left_aside(self):
        from cutline import importer, stencilcraft
        self.assertEqual(len(importer.load(self.starter).paths), 2)
        doc = self.fresh()
        doc["board"]["width_mm"] = 10 ** 400
        with self.assertRaisesRegex(importer.ImportError_, "the board: width_mm is not a usable length"):
            importer.load(self.write(doc))
        # Where Design only shows the number (a fill gradient's angle), it is left aside.
        for angle, kept in ((10 ** 400, False), (30, True)):
            doc = self.fresh()
            doc["shapes"][0]["production"] = {"fill_gradient": {"from": "#000000", "to": "#ffffff", "angle_deg": angle}}
            project, _notes = stencilcraft.to_project(self.write(doc))
            with self.subTest(angle=angle):
                self.assertEqual(any(s.gradient for s in project.shapes), kept)

    def test_the_point_cap_refuses_a_document_over_it_and_loads_one_under_it(self):
        from cutline import importer, stencilcraft
        with mock.patch.object(stencilcraft, "MAX_POINTS", 5), \
                self.assertRaisesRegex(importer.ImportError_, "flattens to more than 5 points"):
            importer.load(self.starter)
        self.assertEqual(len(importer.load(self.starter).paths), 2)

    def test_layer_overrides_that_are_not_pairs_are_not_used_and_pairs_are(self):
        from cutline import stencilcraft
        name = self.fresh()["layers"][0]["name"]
        for overrides, used in ((5, ()), ([[{}, 1]], ()), ([["passes"]], ()), ("passes", ()),
                                ([["passes", 2]], (("passes", 2),))):
            doc = self.fresh()
            doc["cutline"] = {"version": 1, "layers": {name: {"overrides": overrides}}}
            target = self.write(doc)
            with self.subTest(overrides=overrides):
                project, notes = stencilcraft.to_project(target)
                self.assertEqual(project.layers[0].overrides, used)
                self.assertEqual("are not valid and were not used" in notes, not used)
                self.assertEqual(stencilcraft.layer_project(target).layers[0].overrides, used)

    def test_a_text_whose_text_is_not_a_string_opens_as_its_outline_with_a_note(self):
        import json
        import pathlib
        from cutline import stencilcraft
        features = pathlib.Path(__file__).parent / "fixtures/stencilcraft/oracle/features.stencilcraft"
        for value in (5, None, {}, [], "Cut me"):
            doc = json.loads(features.read_text())
            doc["shapes"][3]["text"]["text"] = value       # "Cut me", a live text with its outline
            with self.subTest(text=value):
                _project, notes = stencilcraft.to_project(self.write(doc))
                self.assertEqual("Text '' stays an outline: its text is not a string" in notes,
                                 not isinstance(value, str))

    def test_a_print_sheet_margin_too_large_for_a_float_is_not_used_when_writing(self):
        import json
        from cutline import stencilcraft
        box = editor_model.Shape("Rectangle", 20, 20, 10, 10)
        # A project's kept StencilCraft data can say anything: a margin past a float's range is
        # taken as none, and the 12 mm a print-and-cut sheet opens with is taken off the page.
        for label, margin, board in (("10**400", 10 ** 400, 200.0), ("12", 12, 176.0)):
            project = editor_model.Project(200, 200, (box,), extra=json.dumps({stencilcraft.SHEET_KEY: margin}))
            with self.subTest(margin=label):
                doc, _notes = stencilcraft.document(project)
                self.assertEqual(doc["board"]["width_mm"], board)

    def test_closed_contours_too_small_for_a_compound_path_are_named(self):
        from cutline import stencilcraft

        def ring(x0, y0, x1, y1):
            return [{"MoveTo": {"x": x0, "y": y0}}, {"LineTo": {"x": x1, "y": y0}}, {"LineTo": {"x": x1, "y": y1}},
                    {"LineTo": {"x": x0, "y": y1}}, "ClosePath"]
        # A 50 mm ring with a hole and an open line: 0.08 mm high, its closed contours cannot be one
        # compound path (Design's 0.1 mm), and the document's kerf would grow the hole; 8 mm high,
        # they can. Without a kerf that applies, there is nothing to say.
        for high, applies, named in ((0.08, True, True), (8.0, True, False), (0.08, False, False)):
            doc = self.fresh()
            doc["kerf"] = {"width_mm": 0.2, "apply_to_exports": applies}
            doc["shapes"][0]["path"] = (ring(10, 10, 60, 10 + high) + ring(20, 10 + high / 4, 40, 10 + high * 3 / 4)
                                        + [{"MoveTo": {"x": 10, "y": 30}}, {"LineTo": {"x": 20, "y": 30}}])
            with self.subTest(high=high, applies=applies):
                _project, notes = stencilcraft.to_project(self.write(doc))
                self.assertEqual("holes under 0.1 mm across" in notes, named)

    def test_cutline_s_list_of_operations_it_hid_is_used_only_where_it_checks_out(self):
        from cutline import stencilcraft
        doc = self.fresh()
        doc["operations"][0]["visible"] = False     # the starter's cut operation (id 1), hidden
        for record, restored in ((5, False), ("1", False), ([True, "1", 1.5], False), ([1], True)):
            doc["cutline"] = {"version": 1, "layers": {"cut": {"cut": False}}, "cut-off-operations": record}
            with self.subTest(record=record):
                project, _notes = stencilcraft.to_project(self.write(doc))
                self.assertEqual([s.action for s in project.shapes if s.layer == "cut"],
                                 ["Cut", "Cut"] if restored else ["None", "None"])


class TestSvgImportGuards(unittest.TestCase):
    """Firing cases for SVG syntax, unit, and uninterpreted-CSS guards."""

    def test_bad_arc_flag_and_unsupported_length_units_are_refused(self):
        from io import StringIO
        from cutline import importer

        for body in (
                '<path d="M0,0 A10,10 0 2 1 20,0"/>',
                '<rect x="10em" y="0" width="20" height="20"/>',
                '<rect x="0" y="0" width="50%" height="50%"/>'):
            svg = f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>'
            with self.subTest(body=body), self.assertRaises(importer.ImportError_):
                importer.load_svg(StringIO(svg))

    def test_uninterpreted_css_warns_and_is_refused_by_design_import(self):
        from io import StringIO
        from cutline import editor_model, importer

        clean = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">'
            '<style>.cut { fill: none; stroke: red; }</style>'
            '<rect class="cut" x="10" y="10" width="20" height="20"/></svg>'))
        self.assertEqual(clean.warnings, [])
        shapes, _ = editor_model.editable_import(clean)
        self.assertEqual(len(shapes), 1)

        unsupported = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">'
            '<style>.moved { transform: translate(10px, 0); }</style>'
            '<rect class="moved" x="10" y="10" width="20" height="20"/></svg>'))
        self.assertTrue(any("uses CSS" in w for w in unsupported.warnings))
        with self.assertRaisesRegex(ValueError, "uses CSS"):
            editor_model.editable_import(unsupported)


class TestPhase1SafetyGuards(unittest.TestCase):
    """Firing cases for Phase 1 hardware safety, verifier, and transport guards."""

    def test_sketch_pen_emits_no_autoblade_tap_and_pen_depth_is_cleared(self):
        from cutline import graphtec, materials, verify

        table = materials.by_name()
        pen = table["Silhouette Sketch Pen"]
        self.assertIsNone(pen.autoblade_depth)
        self.assertEqual(pen.offset_su, 0)

        for cutter in ("Silhouette Cameo 4", "Silhouette Cameo 3"):
            j = job_mod.build(cutter=cutter, preset_name="Silhouette Sketch Pen")
            self.assertEqual(j.blocked, [], f"{cutter}: {j.blocked}")
            self.assertNotIn(b"TF", j.stream)
            self.assertIsNone(verify.decode(j.stream).depth)

        dev = graphtec.device_by_name("Silhouette Cameo 4")
        req = graphtec.CutSettings(force=15, speed=10, depth=5, blade_diameter_mm=0.0)
        self.assertIsNone(req.clamped(dev).depth)
        self.assertTrue(any("depth" in w.lower() for w in req.warnings(dev)), req.warnings(dev))

    def test_unregistered_generated_layout_blocks_off_sheet_offset(self):
        j = job_mod.build(preset_name="Plain paper test", registration=False,
                          offset_mm=(-100.0, -100.0))
        self.assertTrue(j.blocked)
        self.assertTrue(any(r.label == "cuts inside the sheet" and not r.ok for r in j.rows))

    def test_weed_border_collision_and_grouped_pen_handling(self):
        from io import StringIO
        from cutline import actions, importer

        # Box whose weed border expands into the top-left 10 mm registration mark corner zone.
        near_mark = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
            'viewBox="0 0 279.4 215.9">'
            '<rect x="19" y="19" width="30" height="30" stroke="#ff0000" fill="none"/></svg>'))
        j_hit = job_mod.build(preset_name="Plain paper test", imported=near_mark,
                              weed_border_mm=5.0)
        self.assertTrue(j_hit.blocked)
        self.assertTrue(any("mark" in b.lower() for b in j_hit.blocked), j_hit.blocked)

        # Grouped send: pen + blade attaches weed border to blade group; pen-only refuses.
        two_color = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
            'viewBox="0 0 279.4 215.9">'
            '<rect x="50" y="50" width="30" height="30" stroke="#0000ff" fill="none"/>'
            '<rect x="100" y="50" width="30" height="30" stroke="#ff0000" fill="none"/></svg>'))
        j_ok = job_mod.build(
            preset_name="Plain paper test", imported=two_color, weed_border_mm=3.0,
            send_mode="line",
            assignments=(
                actions.Assignment("#ff0000", "Plain paper test", holder=1),
                actions.Assignment("#0000ff", "Silhouette Sketch Pen", holder=2),
            ))
        self.assertEqual(j_ok.blocked, [], j_ok.blocked)
        self.assertEqual(len(j_ok.action_groups[0].paths), 2)
        self.assertEqual(len(j_ok.action_groups[1].paths), 1)

        with self.assertRaisesRegex(ValueError, "cutting blade"):
            job_mod.build(
                preset_name="Plain paper test", imported=two_color, weed_border_mm=3.0,
                send_mode="line",
                assignments=(
                    actions.Assignment("#0000ff", "Silhouette Sketch Pen", holder=2),
                ))

    def test_staged_light_passes_clamp_and_warn(self):
        from cutline import verify

        j = job_mod.build(preset_name="Plain paper test", passes=3,
                          blade_options={"light_passes": 1, "light_force": 50, "light_speed": 50})
        self.assertEqual(j.blocked, [], j.blocked)
        self.assertNotIn(b"FX50", j.stream)
        self.assertTrue(all(f <= j.device.max_pressure for f in verify.decode(j.stream).forces))
        self.assertTrue(any("clamped" in w.lower() for w in j.warnings), j.warnings)

    def test_verifier_catches_unexpected_tf_holder_mismatch_and_park_feed(self):
        from cutline import verify

        # Unexpected TF on manual-depth job.
        manual = job_mod.build(preset_name="Plain paper test", manual_depth=True)
        self.assertEqual(manual.blocked, [])
        injected_tf = manual.stream.replace(b"\x03FX", b"\x03TF5,1\x03FX", 1)
        ok, rows = verify.expectations_met(
            injected_tf, manual.grid, manual.marks, manual.settings,
            manual.device, manual.mode, cards=manual.grid.cards, offset_mm=manual.offset_mm)
        self.assertFalse(ok)
        self.assertTrue(any(r.label == "autoblade depth" and not r.ok for r in rows))

        # Holder mismatch via J1 -> J2.
        base = job_mod.build(preset_name="Plain paper test")
        bad_holder = verify._corrupt_holder(base.stream)
        self.assertIsNotNone(bad_holder)
        ok, rows = verify.expectations_met(
            bad_holder, base.grid, base.marks, base.settings,
            base.device, base.mode, cards=base.grid.cards, offset_mm=base.offset_mm)
        self.assertFalse(ok)
        self.assertTrue(any(r.label == "tool holder" and not r.ok for r in rows))

        # Default "below" (end_feed_mm=0.0) park trailer corruption.
        below = job_mod.build(preset_name="Plain paper test", end_position="below")
        bad_feed = verify._corrupt_feed_position(below.stream)
        self.assertIsNotNone(bad_feed)
        ok, rows = verify.expectations_met(
            bad_feed, below.grid, below.marks, below.settings,
            below.device, below.mode, cards=below.grid.cards, offset_mm=below.offset_mm,
            end_feed_mm=0.0)
        self.assertFalse(ok)
        self.assertTrue(any(r.label == "feed position" and not r.ok for r in rows))

        # Legacy cutter (Cameo 3) checks active cutter settings.
        c3 = job_mod.build(cutter="Silhouette Cameo 3", preset_name="Plain paper test")
        self.assertEqual(c3.blocked, [])
        self.assertTrue(any(r.label == "active cutter settings" and r.ok for r in c3.rows))

    def test_cross_mode_verifies_shared_edges_and_refuses_skip_or_empty(self):
        from cutline import geometry

        shared = geometry.CenteredGridSettings(
            card_w_mm=63.0, card_h_mm=88.0, bleed_mm=0.0, gap_mm=0.0,
            margin_mm=10.0, cols=4, rows=2, rotation="upright", corner_radius_mm=0.0)
        j_ok = job_mod.build(preset_name="Plain paper test", engine="centered",
                             grid_settings=shared, mode="cross")
        self.assertEqual(j_ok.blocked, [], j_ok.blocked)
        self.assertEqual(j_ok.liveness_failures, [])

        j_skip_cross = job_mod.build(preset_name="Plain paper test", mode="cross", skip=(1,))
        self.assertTrue(j_skip_cross.blocked)
        self.assertTrue(any("skip" in b.lower() for b in j_skip_cross.blocked))

        j_all_skipped = job_mod.build(preset_name="Plain paper test", skip=tuple(range(8)))
        self.assertTrue(j_all_skipped.blocked)
        self.assertTrue(any("no cut paths" in b.lower() for b in j_all_skipped.blocked))

    def test_corner_test_clears_light_passes_picks_blade_and_refuses_pen_only(self):
        from io import StringIO
        from cutline import actions, corner_test, importer

        blade_opts = {"light_passes": 1, "light_force": 10, "light_speed": 8}
        staged = job_mod.build(preset_name="Plain paper test", passes=3,
                               blade_options=blade_opts)
        sample = corner_test.build(staged)
        self.assertEqual(sample.job.blocked, [])
        self.assertEqual(sample.job.settings.light_passes, 0)
        self.assertEqual(sample.job.settings.force, 15)

        drawing = importer.load_svg(StringIO(
            '<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" '
            'viewBox="0 0 279.4 215.9">'
            '<rect x="50" y="50" width="30" height="30" stroke="#0000ff" fill="none"/></svg>'))
        pen_job = job_mod.build(
            preset_name="Plain paper test", imported=drawing,
            send_mode="line",
            assignments=(actions.Assignment("#0000ff", "Silhouette Sketch Pen", holder=2),))
        with self.assertRaisesRegex(ValueError, "cutting blade"):
            corner_test.build(pen_job, drawing)

    def test_calibration_uses_plain_paper_and_validates_inputs(self):
        from cutline import calibration

        opts = calibration.job_options({
            "cutter": "Silhouette Cameo 4", "preset_name": "Coverstock", "passes": 4,
            "force": 33, "speed": 25, "depth": 9,
            "blade_options": {"light_passes": 2},
            "mat": "cameo-12", "end_position": "below", "manual_depth": True,
        })
        self.assertEqual(opts["preset_name"], "Plain paper test")
        self.assertEqual(opts["passes"], 1)
        self.assertEqual(opts["mat"], "cameo-12")
        self.assertTrue(opts["manual_depth"])
        self.assertNotIn("force", opts)
        self.assertNotIn("blade_options", opts)

        with self.assertRaises(ValueError):
            calibration.measured_distance(-10000, 200.0)
        with self.assertRaises(ValueError):
            calibration.distance_lines(20.0, 100.0)

    def test_testcut_checks_legacy_cutter_settings_and_regmark_clearance(self):
        from cutline import graphtec, regmarks, testcut

        c3 = graphtec.device_by_name("Silhouette Cameo 3")
        c3_sheet = testcut.build(
            c3, graphtec.CutSettings(force=12, speed=5, depth=2),
            forces=[12], speeds=[5], registration=False)
        # Corrupt force on Cameo 3 and confirm _check_geometry rejects it.
        bad_stream = c3_sheet.stream.replace(b"FX12", b"FX30")
        groups = [(cell.settings, testcut._cell_paths(cell.rect, c3_sheet.shape))
                  for cell in c3_sheet.cells]
        with self.assertRaisesRegex(ValueError, "settings"):
            testcut._check_geometry(
                bad_stream, groups, c3_sheet.device, (0.0, 0.0), (215.9, 279.4))

        c4 = graphtec.device_by_name("Silhouette Cameo 4")
        reg_sheet = testcut.build(
            c4, graphtec.CutSettings(force=15, speed=10, depth=2),
            forces=[15, 20], speeds=[10], registration=True)
        mk = regmarks.marks(215.9, 279.4)
        mark_zones = (*mk.corner_zones(), *mk.bboxes())
        for cell in reg_sheet.cells:
            self.assertFalse(any(cell.rect.overlaps(zone) for zone in mark_zones))

    def test_transport_batch_boundaries_reply_cap_and_closed_socket(self):
        import unittest.mock as mock
        from cutline import ble, rfcomm, transport

        # Batch splitting prefers pen-up M boundaries over mid-path D cuts.
        p1 = b"M0,0\x03D100,0\x03D100,100\x03"
        p2 = b"M200,200\x03D300,200\x03D300,300\x03"
        written = []

        class FakeTransport(transport.Transport):
            can_read = True
            def write(self, data):
                written.append(data)
                return len(data)
            def read(self, timeout_ms=2000):
                return b"0\x03"

        ft = FakeTransport()
        with mock.patch.object(transport, "PATH_BATCH_BYTES", len(p2) + 5):
            ft._write_paths(p1 + p2)
        self.assertEqual([chunk for chunk in written if chunk != b"\x1b\x05"], [p1, p2])

        # Closed RFCOMM socket raises TransportError cleanly.
        classic = object.__new__(rfcomm.ClassicTransport)
        classic._socket = None
        classic._buffer = bytearray()
        with self.assertRaises(transport.TransportError):
            classic.write(b"FN0\x03")
        with self.assertRaises(transport.TransportError):
            classic.read()

        # BleTransport.__init__ forwards allow_unknown to confirm_firmware without scanning.
        selected = mock.MagicMock(identifier="AA:BB:CC:DD:EE:FF", model="Silhouette Cameo 4")
        def _fake_run(coro, *_args):
            coro.close()
            return selected
        with mock.patch.object(ble.BleTransport, "_run", side_effect=_fake_run), \
             mock.patch.object(ble.BleTransport, "firmware_version", return_value="CAMEO4 V1.12"), \
             mock.patch.object(ble, "confirm_firmware", return_value=mock.MagicMock()) as cf:
            bt = ble.BleTransport(identifier="AA:BB:CC:DD:EE:FF", allow_unknown=True)
            bt.close()
        cf.assert_called_once_with("CAMEO4 V1.12", None, "Silhouette Cameo 4", allow_unknown=True)

    def test_pixscan_studio3_and_sticker_print_math_guards(self):
        from cutline import editor_model, pixscan, sticker_print, studio3

        with self.assertRaises(pixscan.PixScanError):
            pixscan.apply(((1, 0, 0), (0, 1, 0), (1, 0, 0)), (0.0, 0.0))

        with self.assertRaises(studio3.Studio3Error):
            studio3.page_size(b"not a studio3 file")

        giant = editor_model.Shape("Rectangle", 0, 0, 10000, 10000, fill="#ff0000")
        with self.assertRaisesRegex(ValueError, "too large"):
            sticker_print.stamp_fill(giant)


class TestPhase2SecurityAndStabilityGuards(unittest.TestCase):
    """Firing cases for Phase 2 XML/subprocess/ZIP security and stability fixes."""

    def test_svg_entity_declarations_and_exponential_use_clones_are_refused(self):
        from io import BytesIO, StringIO
        from cutline import importer

        # Internal entity / DTD subset refused.
        bomb = (
            '<!DOCTYPE svg [<!ENTITY a "xxxxxxxxxx">]>'
            '<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm">'
            '<rect x="1" y="1" width="10" height="10"/></svg>'
        )
        with self.assertRaisesRegex(importer.ImportError_, "entity"):
            importer.load_svg(StringIO(bomb))

        # Standard SVG 1.1 DOCTYPE without internal entity subset still loads.
        std_svg = (
            '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
            '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
            '<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm" viewBox="0 0 50 50">'
            '<rect x="5" y="5" width="20" height="20" stroke="#000" fill="none"/></svg>'
        )
        loaded = importer.load_svg(BytesIO(std_svg.encode("utf-8")))
        self.assertEqual(len(loaded.paths), 1)

        # Cycle-free exponential <use> DAG refused by MAX_SVG_NODES.
        defs = ['<g id="g0"><rect x="1" y="1" width="2" height="2"/></g>']
        for i in range(1, 19):
            defs.append(f'<g id="g{i}"><use href="#g{i-1}"/><use href="#g{i-1}"/></g>')
        dag_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm" viewBox="0 0 50 50">'
            f'<defs>{"".join(defs)}</defs><use href="#g18"/></svg>'
        )
        with self.assertRaisesRegex(importer.ImportError_, "expansion limit"):
            importer.load_svg(StringIO(dag_svg))

    def test_eps_and_sheet_subprocesses_use_option_terminator_and_handle_timeouts(self):
        import subprocess
        import unittest.mock as mock
        from cutline import importer, sheet

        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("gs", 120)) as run:
            with self.assertRaisesRegex(importer.ImportError_, "timed out"):
                importer.load_eps("-evil.eps")
        self.assertIn("--", run.call_args.args[0])

        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("pdfinfo", 60)) as run:
            with self.assertRaisesRegex(sheet.SheetError, "timed out"):
                sheet.page_size_mm("-evil.pdf")
        self.assertIn("--", run.call_args.args[0])

        # Page rot: 90 swaps width and height to match pdftoppm output.
        fake = subprocess.CompletedProcess(
            ["pdfinfo"], 0,
            stdout="Pages: 1\nPage size: 612 x 792 pts (letter)\nPage rot: 90\n",
            stderr="")
        with mock.patch("subprocess.run", return_value=fake):
            w, h, pages = sheet.page_size_mm("rotated.pdf")
        self.assertEqual(pages, 1)
        self.assertAlmostEqual(w, 279.4, delta=0.1)
        self.assertAlmostEqual(h, 215.9, delta=0.1)

        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(sheet.SheetError, "pdftoppm"):
                sheet.render("sample.pdf")

    def test_sheet_ink_blobs_has_no_pillow_deprecation_warning(self):
        import warnings
        from PIL import Image
        from cutline import geometry, sheet

        im = Image.new("L", (200, 200), 255)
        for y in range(20, 40):
            for x in range(20, 40):
                im.putpixel((x, y), 0)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            blobs = sheet.ink_blobs(im, geometry.Rect(0, 0, 20, 20), dpi=200)
        self.assertEqual(len(blobs), 1)
        self.assertEqual([w for w in caught if issubclass(w.category, DeprecationWarning)], [])

    def test_bundle_and_library_zip_limits_and_zip_slip(self):
        import io
        import pathlib
        import tempfile
        import zipfile
        from cutline import bundle, editor_model, library

        with self.assertRaises(bundle.BundleError):
            bundle._copy_limited(io.BytesIO(b"x" * 200), io.BytesIO(), 100, "test.pdf")

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # Corrupt zip raises ValueError (handled cleanly by GUIs).
            bad = root / "bad.zip"
            bad.write_bytes(b"not a zip")
            with self.assertRaisesRegex(ValueError, "valid library zip"):
                library.import_library(bad, root / "lib")

            # Windows backslash zip-slip is ignored.
            slip = root / "slip.zip"
            doc = editor_model.project_document(
                editor_model.Project(100, 100, (editor_model.Shape("Rectangle", 10, 10, 20, 20),)))
            import json
            with zipfile.ZipFile(slip, "w") as zf:
                zf.writestr("..\\escaped.json", json.dumps(doc))
                zf.writestr("sub/nested.json", json.dumps(doc))
            lib_dir = root / "lib2"
            self.assertEqual(library.import_library(slip, lib_dir), 0)
            self.assertFalse((root / "escaped.json").exists())

            # Same-second saves do not collide or overwrite each other.
            p1 = library.save_to_library("Token", (editor_model.Shape("Rectangle", 10, 10, 20, 20),), directory=lib_dir)
            p2 = library.save_to_library("Token", (editor_model.Shape("Rectangle", 15, 15, 20, 20),), directory=lib_dir)
            self.assertNotEqual(p1, p2)
            self.assertEqual(len(library.list_entries(lib_dir)), 2)

    def test_config_atomic_utf8_and_concurrent_saves(self):
        import pathlib
        import tempfile
        import threading
        import unittest.mock as mock
        from cutline import config

        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp)
            errors = []

            def writer(i):
                try:
                    config.save_cut_offset(float(i), -float(i))
                except Exception as exc:
                    errors.append(exc)

            with mock.patch.object(config, "CONFIG_DIR", cfg):
                threads = [threading.Thread(target=writer, args=(i,)) for i in range(10)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.assertEqual(errors, [])
                self.assertEqual(list(cfg.glob("*.tmp")), [])
                loaded = config.load_settings()
                self.assertIn("cut_offset_mm", loaded)

    def test_qt_update_checked_ignores_canceled_dialog(self):
        try:
            from PySide6.QtWidgets import QApplication, QMainWindow
            from cutline import qt_update, windows_update
        except ImportError:
            self.skipTest("PySide6 not installed")

        app = QApplication.instance() or QApplication([])
        parent = QMainWindow()
        parent.tasks = type("_Tasks", (), {"run": staticmethod(lambda *a: None)})()
        dlg = qt_update.UpdateDialog(parent)
        dlg.status.setText("Checking…")
        dlg.canceled.set()
        release = windows_update.Update("9.9.9", "Cutline-9.9.9-Setup.exe", 1024, "0" * 64)
        dlg.checked(release, None)
        self.assertIsNone(dlg.update_release)
        self.assertEqual(dlg.status.text(), "Checking…")
        dlg.close()
        parent.close()
        app.processEvents()


class TestPackageMaterialProvenance(unittest.TestCase):
    """A .2mf material claiming "measured" must not arrive measured: that origin
    silences the untested-material warning, and the cut was not checked here."""

    def setUp(self):
        import shutil
        import tempfile
        from pathlib import Path
        from cutline import presets
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        patcher = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.studio3 = (Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3").read_bytes()
        self.claimed = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                                      dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9),
                                      "Clean cut checked.")

    def install(self, material):
        from cutline import twomf
        path = self.folder / "deck.2mf"
        twomf.write(path, self.studio3, (material,), material.name)
        return twomf.install(twomf.read(path), source="deck")

    def test_a_measured_claim_from_a_package_is_saved_as_derived(self):
        from cutline import presets
        saved = presets.get(self.install(self.claimed))
        self.assertEqual(saved.origin, "derived")
        self.assertTrue(saved.note.startswith("Added from a .2mf package. Not cut on this machine."))
        self.assertEqual(saved.cut_settings(), self.claimed.cut_settings())

    def test_a_matching_material_measured_here_is_reused_and_stays_measured(self):
        from cutline import presets
        presets.save(self.claimed)
        name = self.install(self.claimed)
        self.assertEqual(name, "Glossy vinyl")
        self.assertEqual(presets.get(name).origin, "measured")


class TestPresetFileImport(unittest.TestCase):
    """Importing a presets file adds materials without changing saved ones,
    saves them as derived, and refuses a file that is not a presets file."""

    def setUp(self):
        import shutil
        import tempfile
        from pathlib import Path
        from cutline import presets
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.user = self.folder / "presets"
        patcher = mock.patch.object(presets, "user_dir", side_effect=lambda: self.user)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.claimed = presets.Preset("Glossy vinyl", "Settings you saved.", "measured",
                                      dict(force=9, speed=5, passes=1, depth=1, blade_diameter_mm=0.9),
                                      "Clean cut checked.")

    def exported(self, *materials, names=None):
        from cutline import preset_files, presets
        for material in materials:
            presets.save(material)
        path = self.folder / "out.json"
        preset_files.export(path, names)
        return path

    def test_round_trip_saves_settings_as_derived(self):
        from cutline import preset_files, presets
        path = self.exported(self.claimed)
        self.user = self.folder / "elsewhere"
        result = preset_files.import_file(path)
        self.assertEqual(result.added, ("Glossy vinyl",))
        saved = presets.get("Glossy vinyl")
        self.assertEqual(saved.origin, "derived")
        self.assertTrue(saved.note.startswith(preset_files.IMPORT_NOTE))
        self.assertEqual(saved.cut_settings(), self.claimed.cut_settings())

    def test_cli_shows_the_saved_material_for_the_selected_cutter(self):
        from cutline import cli, presets
        # On a cutter with a factory Cardstock, the saved copy is Cardstock · Personal.
        presets.save(dataclasses.replace(self.claimed, name="Cardstock"))
        with mock.patch.object(cli, "say") as say:
            cli.main(["presets", "--cutter", "Silhouette Curio 2", "Cardstock"])
        self.assertIn(mock.call("  Settings you saved."), say.call_args_list)

    def test_import_cannot_replace_a_factory_edit_or_inherit_a_tested_name(self):
        from cutline import config, preset_files, presets
        factory = presets.get("Cardstock")
        self.assertTrue(factory.factory_id)
        for name in (factory.factory_id, "Old stock"):
            with self.subTest(name=name), mock.patch.object(config, "CONFIG_DIR", self.folder / "settings"):
                self.user = self.folder / "source"
                path = self.exported(dataclasses.replace(self.claimed, name=name), names=[name])
                self.user = self.folder / "target"
                edited = presets.save(dataclasses.replace(factory, settings=dict(force=27, speed=5)))
                before = edited.read_bytes()
                config.set_preset_tested("Old stock")
                result = preset_files.import_file(path)
                self.assertEqual(edited.read_bytes(), before)
                saved = presets.get(result.names[name])
                self.assertEqual(saved.settings["force"], 9)
                self.assertFalse(config.is_preset_tested(saved))
                self.assertEqual(preset_files.import_file(path).added, ())

    def test_only_the_chosen_presets_are_exported(self):
        import dataclasses
        from cutline import preset_files
        other = dataclasses.replace(self.claimed, name="Kraft", settings=dict(force=20, speed=3))
        path = self.exported(self.claimed, other, names=["Kraft"])
        materials, _ = preset_files.read(path)
        self.assertEqual([m.name for m in materials], ["Kraft"])

    def test_a_different_material_under_a_saved_name_is_renamed(self):
        import dataclasses
        from cutline import preset_files, presets
        path = self.exported(self.claimed)
        presets.save(dataclasses.replace(self.claimed, settings=dict(force=30, speed=5)))
        result = preset_files.import_file(path)
        self.assertEqual(result.names["Glossy vinyl"], "Glossy vinyl (imported)")
        self.assertEqual(presets.get("Glossy vinyl").settings["force"], 30)

    def test_a_file_that_is_not_a_presets_file_is_refused(self):
        import json
        from cutline import preset_files
        path = self.folder / "bad.json"
        for document in ({"format": "other"}, {"format": preset_files.FORMAT, "version": 99, "materials": []},
                         {"format": preset_files.FORMAT, "version": 1,
                          "materials": [{"name": "X", "settings": {"force": 9999}}]}):
            path.write_text(json.dumps(document))
            with self.assertRaises(preset_files.PresetFileError):
                preset_files.import_file(path)
        self.assertFalse(self.user.exists())


class TestStudio3ExportRefusals(unittest.TestCase):
    """What a .studio3 cannot hold yet is refused by name, never written approximately; what it can hold goes."""

    def project(self, *shapes, **changes):
        return editor_model.Project(279.4, 215.9, shapes, **changes)

    def test_a_score_line_never_shares_a_color_that_cuts(self):
        from cutline import studio3_document, studio3_export
        with mock.patch.object(studio3_document, "write_document", wraps=studio3_document.write_document) as write:
            _, notes = studio3_export.document(self.project(
                editor_model.Shape("Rectangle", 20, 20, 30, 30),
                editor_model.Shape("Rectangle", 80, 20, 30, 30, action="Score")))
        cut, score = write.call_args.kwargs["styles"]
        self.assertEqual((cut.cut, score.cut), (True, False))
        self.assertNotEqual(cut.line_rgba, score.line_rgba)
        self.assertTrue(any("Score lines are saved with cutting off" in note for note in notes))

    def test_a_line_color_both_cut_and_not_cut_is_refused(self):
        from cutline import studio3_export
        with self.assertRaisesRegex(studio3_export.ExportError, "#ff0000 mixes Cut and non-Cut"):
            studio3_export.document(self.project(
                editor_model.Shape("Rectangle", 20, 20, 30, 30, stroke="#ff0000"),
                editor_model.Shape("Rectangle", 80, 20, 30, 30, stroke="#ff0000", action="None")))

    def test_an_object_above_or_left_of_the_page_is_refused(self):
        from cutline import studio3_export
        with self.assertRaisesRegex(studio3_export.ExportError, "above or left of the page"):
            studio3_export.document(self.project(editor_model.Shape("Rectangle", -5, 20, 30, 30)))

    def test_a_mat_studio_files_cannot_hold_is_refused(self):
        from cutline import studio3_export
        with self.assertRaisesRegex(studio3_export.ExportError, "cannot be saved in a .studio3"):
            studio3_export.document(self.project(editor_model.Shape("Rectangle", 20, 20, 30, 30),
                                                 mat="cameo-plus-15x15"))

    def test_a_plain_design_is_written(self):
        from cutline import studio3_export
        data, _ = studio3_export.document(self.project(
            editor_model.Shape("Rectangle", 20, 20, 30, 30, stroke="#ff0000"),
            editor_model.Shape("Rectangle", 80, 20, 30, 30, stroke="#0000ff", action="None")))
        self.assertTrue(data.startswith(b"silhouette05;"))


class TestPackageMaterialRanges(unittest.TestCase):
    """A .2mf material with a value no cutter takes is refused on open, naming the field; one in range opens."""

    def setUp(self):
        import shutil
        import tempfile
        from pathlib import Path
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.studio3 = (Path(__file__).parent / "fixtures" / "studio3" / "letter-catan-v2.studio3").read_bytes()

    def package(self, **settings):
        from cutline import presets, twomf
        path = self.folder / "deck.2mf"
        material = presets.Preset("Packed", "", "derived", dict(dict(force=9, speed=5, passes=1), **settings))
        twomf.write(path, self.studio3, (material,), material.name)
        return twomf.read(path)

    def test_force_beyond_every_cutter_is_refused(self):
        from cutline import twomf
        with self.assertRaisesRegex(twomf.TwoMFError, "unusable value for force: 99"):
            self.package(force=99)

    def test_an_unknown_path_order_is_refused(self):
        from cutline import twomf
        with self.assertRaisesRegex(twomf.TwoMFError, "unusable value for path_order"):
            self.package(path_order="sideways")

    def test_values_a_cutter_takes_open(self):
        self.assertEqual(self.package(force=40, speed=30, passes=50).materials[0].settings["force"], 40)


class TestUnknownNamesInTheCli(unittest.TestCase):
    """An unknown card, cutter or preset is a typing mistake, not a crash."""

    def run_cli(self, *argv):
        import contextlib
        import io
        import tempfile
        from cutline import cli
        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as out, contextlib.redirect_stderr(printed), \
                contextlib.redirect_stdout(io.StringIO()), mock.patch.object(cli, "_console", None):
            argv = [a.replace("{out}", out) for a in argv]
            with self.assertRaises(SystemExit) as ctx:
                cli.main(list(argv))
        return ctx.exception.code, printed.getvalue()

    def test_unknown_names_end_in_a_message(self):
        cases = (
            (("template", "--card", "foo", "--out", "{out}"), "unknown card size 'foo'"),
            (("cut", "--dry-run", "--preset", "nosuch"), "unknown preset 'nosuch'"),
            (("testcut", "--dry-run", "--cutter", "nosuch"), "unknown cutter 'nosuch'"),
            (("testcut", "--dry-run", "--preset", "nosuch"), "unknown preset 'nosuch'"),
            (("layouts", "--card", "foo"), "unknown card size 'foo'"),
            (("presets", "nosuch"), "unknown preset 'nosuch'"),
            (("presets", "--cutter", "nosuch"), "unknown cutter 'nosuch'"),
            (("pack", "design.studio3", "out.2mf", "--cutter", "nosuch"), "unknown cutter 'nosuch'"),
        )
        for argv, message in cases:
            with self.subTest(argv=argv):
                code, printed = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertIn(f"x {message}", printed)

    def test_unusable_files_and_values_end_in_a_message(self):
        cases = (
            (("cut", "--dry-run", "--dump", "{out}"), "Is a directory"),
            (("testcut", "--dry-run", "--dump", "{out}"), "Is a directory"),
            (("calibrate", "--x", "nan"), "finite"),
            (("library", "import", "{out}/missing.zip"), "not found"),
            (("library", "save", "x", __file__), "line 1"),
        )
        for argv, message in cases:
            with self.subTest(argv=argv):
                code, printed = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertIn("x ", printed)
                self.assertIn(message, printed)

    def test_a_lost_link_at_the_status_read_ends_in_a_message(self):
        from cutline import transport
        cutter = mock.MagicMock(can_read=True)
        cutter.__enter__.return_value = cutter
        cutter.status.side_effect = transport.TransportError("USB read failed: disconnected")
        with mock.patch.object(transport, "open_transport", return_value=cutter):
            code, printed = self.run_cli("testcut", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("x USB read failed: disconnected", printed)
        cutter.run.assert_not_called()

    def test_ctrl_c_ends_without_a_traceback(self):
        from cutline import cli
        with mock.patch.object(cli, "cmd_layouts", side_effect=KeyboardInterrupt), mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["layouts"]), 130)

    def test_a_skipped_slot_the_sheet_does_not_have_is_refused(self):
        for slot in ("8", "-1"):
            code, printed = self.run_cli("cut", "--dry-run", "--skip", slot)
            self.assertEqual(code, 1)
            self.assertIn(f"--skip {slot}: slots are numbered 0 to 7.", printed)
        from cutline import cli
        with mock.patch.object(cli, "say"), mock.patch.object(cli, "show_summary"), \
                mock.patch.object(cli, "show_checks"):
            self.assertEqual(cli.main(["cut", "--dry-run", "--skip", "7"]), 0)

    def test_a_test_cut_takes_the_size_of_the_blank_on_the_mat(self):
        from cutline import cli
        portrait = ("testcut", "--dry-run", "--cutter", "Silhouette Portrait 3", "--no-track-enhancing")
        for size, message in ((("--sheet", "A4"), "too large for Silhouette Portrait 3"),
                              (("--stock", "210", "200"), "too large for Silhouette Portrait 3"),
                              (("--stock", "180", "0"), "positive width and height"),
                              (("--stock", "nan", "200"), "positive width and height"),
                              (("--stock", "180", "200", "--landscape"), "turns a named sheet")):
            with self.subTest(size=size):
                code, printed = self.run_cli(*portrait, *size)
                self.assertEqual(code, 1)
                self.assertIn(message, printed)
        with tempfile.TemporaryDirectory() as out, mock.patch.object(cli, "say") as say, \
                mock.patch.object(cli.testcut, "build", wraps=cli.testcut.build) as build:
            self.assertEqual(cli.main([*portrait, "--stock", "180", "200", "--out", out]), 0)
            proof = (pathlib.Path(out) / "testcut-map.svg").read_text()
        self.assertTrue(any("180 x 200 mm stock" in str(call.args[0]) for call in say.call_args_list if call.args))
        self.assertEqual((build.call_args.kwargs["sheet_w_mm"], build.call_args.kwargs["sheet_h_mm"]), (180, 200))
        self.assertRegex(proof, r'viewBox="0 0 180(\.0+)? 200(\.0+)?"')

    def test_a_test_cut_axis_that_is_not_a_number_is_refused(self):
        for value in ("25,oops", "inf"):
            code, printed = self.run_cli("testcut", "--dry-run", "--force", value)
            self.assertEqual(code, 2)
            self.assertIn("not a number", printed)

    def test_the_lookup_error_reads_without_quotes(self):
        with self.assertRaises(ValueError) as ctx:
            graphtec.device_by_name("nosuch")
        self.assertIsInstance(ctx.exception, KeyError)
        self.assertTrue(str(ctx.exception).startswith("unknown cutter 'nosuch'"))


class TestSkippedPresetIsLogged(unittest.TestCase):
    def test_an_unreadable_preset_file_is_logged(self):
        import pathlib
        import tempfile
        from cutline import presets
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            (folder / "broken.json").write_text("{not json")
            (folder / "list.json").write_text("[1]")
            with self.assertLogs("cutline.presets", "WARNING") as logged:
                self.assertEqual(list(presets._read_presets(folder)), [])
        self.assertEqual(len(logged.records), 2)

    def test_a_field_of_the_wrong_type_skips_only_that_file(self):
        import json
        import pathlib
        import tempfile
        from cutline import presets
        good = dict(name="Good", settings=dict(force=10, speed=5))
        damaged = (dict(settings=dict(force="x")), dict(settings=dict(bogus=1)), dict(note=[]), dict(description=3),
                   dict(settings=dict(blade_diameter_mm=10**400)), dict(factory_holder="1"))
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            (folder / "good.json").write_text(json.dumps(good))
            for number, change in enumerate(damaged):
                (folder / f"bad{number}.json").write_text(json.dumps({**good, "name": f"Bad {number}", **change}))
            (folder / "nested.json").write_text("[" * 200000)
            with self.assertLogs("cutline.presets", "WARNING") as logged:
                found = [preset.name for _, preset in presets._read_presets(folder)]
        self.assertEqual(found, ["Good"])
        self.assertEqual(len(logged.records), len(damaged) + 1)


class TestBuildRanges(unittest.TestCase):
    def test_a_negative_bleed_cannot_hide_a_cut_through_a_mark(self):
        options = dict(sheet="Letter", portrait=False, mark_length_mm=20, mark_inset_mm=10)
        self.assertTrue(job_mod.build(**options).collisions)
        for bleed in (-20, float("nan"), float("inf")):
            with self.subTest(bleed=bleed), self.assertRaisesRegex(ValueError, "Set the bleed"):
                job_mod.build(**options, bleed_mm=bleed)
        self.assertEqual(job_mod.build(portrait=False, bleed_mm=0.625).blocked, [])

    def test_unusable_radius_and_inset_are_refused(self):
        for key in ("radius_mm", "mark_inset_mm"):
            for value in (-1e9, float("nan"), float("inf")):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "0 mm or more"):
                    job_mod.build(**{key: value})


class TestRunWhenReady(unittest.TestCase):
    def link(self, state, can_read=True):
        return mock.Mock(can_read=can_read, **{"status.return_value": state, "run.return_value": 7})

    def test_a_cutter_that_is_not_ready_is_refused_before_anything_is_sent(self):
        for state, words in (("unloaded", "no media is loaded"), ("moving", "busy"), ("paused", r"not ready \(paused\)")):
            with self.subTest(state=state):
                link = self.link(state)
                with self.assertRaisesRegex(transport.TransportError, words):
                    transport.run_when_ready(link, ())
                link.run.assert_not_called()

    def test_a_ready_or_write_only_cutter_runs(self):
        self.assertEqual(transport.run_when_ready(self.link("ready"), (), wait_done=True), 7)
        write_only = self.link("unknown", can_read=False)
        transport.run_when_ready(write_only, (), wait_done=True)
        write_only.status.assert_not_called()
        write_only.run.assert_called_once_with(())


class TestLayerPauseNeedsControl(unittest.TestCase):
    """A planned pause can only be honored by a sender that can stop and resume."""

    def steps(self):
        return (graphtec.Step("write", b"A\x03"), graphtec.Step("pause", note="Paused after cut group 1."),
                graphtec.Step("write", b"B\x03"))

    def test_a_job_with_a_pause_and_no_control_is_refused_before_any_write(self):
        fake = FakeTransport()
        with self.assertRaisesRegex(transport.TransportError, "pauses after a layer"):
            fake.run(self.steps())
        self.assertFalse(fake.written)

    def test_a_job_without_a_pause_runs_without_control(self):
        fake = FakeTransport()
        fake.run((graphtec.Step("write", b"A\x03"),))
        self.assertTrue(fake.written)


class TestStudio3MarkRefusals(unittest.TestCase):
    """Registration marks Cutline cannot reproduce are refused by name, never cut against default marks."""

    SAVE = pathlib.Path(__file__).parent / "fixtures" / "studio3" / "studio5-registration" / \
        "separate-insets-with-rectangle.studio3"

    def patched(self, offset, value):
        from cutline import studio3_paths
        data = bytearray(self.SAVE.read_bytes())
        data[studio3_paths._page_block(bytes(data))[0] + offset] = value
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = pathlib.Path(folder, "patched.studio3")
        path.write_bytes(bytes(data))
        return importer.load(path)

    def test_inverted_marks_block_a_registered_job(self):
        from cutline import studio3_paths
        art = self.patched(studio3_paths.PAGE_INVERTED, 1)
        blocked = job_mod.build(imported=art, sheet="letter", portrait=False, use_document_page=True).blocked
        self.assertTrue(any("set to Inverted" in reason for reason in blocked))

    def test_an_unseen_mark_kind_blocks_a_registered_job(self):
        from cutline import studio3_paths
        art = self.patched(studio3_paths.REG_KIND, 2)
        blocked = job_mod.build(imported=art, sheet="letter", portrait=False, use_document_page=True).blocked
        self.assertTrue(any("can't be read" in reason for reason in blocked))

    def test_default_marks_are_not_blocked(self):
        art = importer.load(self.SAVE)
        self.assertFalse(job_mod.build(imported=art, sheet="letter", portrait=False, use_document_page=True).blocked)


class TestSoftwareOvercutNoticeForOlderPresets(unittest.TestCase):
    """A preset saved before Software Overcut existed now cuts with it on; the job says so."""

    def setUp(self):
        from cutline import presets
        self.presets = presets
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        patcher = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        patcher.start()
        self.addCleanup(patcher.stop)
        presets.save(presets.Preset("Old card", "Settings you saved.", "derived",
                                    dict(force=20, speed=3, passes=1, depth=3, blade_diameter_mm=0.9)))

    def notices(self, **options):
        built = job_mod.build(sheet="Letter", portrait=False, preset_name="Old card", **options)
        return [w for w in built.warnings if "Software Overcut is now on" in w]

    def test_an_older_preset_with_software_overcut_on_is_reported(self):
        self.assertEqual(len(self.notices()), 1)

    def test_turning_it_off_or_saving_the_choice_silences_the_notice(self):
        self.assertEqual(self.notices(blade_options={"software_overcut": False}), [])
        self.presets.save_blade_settings("Old card", force=20, speed=3, depth=3, passes=1,
                                         blade_options={"software_overcut": True})
        self.assertFalse(self.presets.predates_software_overcut("Old card"))
        self.assertEqual(self.notices(), [])

    def test_bundled_presets_are_not_reported(self):
        self.assertFalse(self.presets.predates_software_overcut(self.presets.STARTING_NAME))


class TestHostileImportFiles(unittest.TestCase):
    """Damaged or hostile files end in the importer's own error, with bounded time and memory."""

    SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" '
           'viewBox="0 0 100 100">{}</svg>')
    DXF = "0\nSECTION\n2\nENTITIES\n{}0\nENDSEC\n0\nEOF\n"

    def setUp(self):
        self.folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def write(self, name, data):
        path = self.folder / name
        (path.write_bytes if isinstance(data, bytes) else path.write_text)(data)
        return path

    def svg(self, body):
        return importer.load_svg(io.StringIO(self.SVG.format(body)))

    def test_unknown_xml_encoding_is_refused(self):
        with self.assertRaisesRegex(importer.ImportError_, "encoding"):
            importer.load_svg(io.BytesIO(b'<?xml version="1.0" encoding="UTF1e308"?>'
                                         + self.SVG.format('<path d="M0 0L1 1"/>').encode()))

    def test_deep_nesting_is_refused_before_any_recursive_pass(self):
        with self.assertRaisesRegex(importer.ImportError_, "nested more than"):
            self.svg("<g>" * 5000 + '<path d="M0 0L1 1"/>' + "</g>" * 5000)

    def test_non_finite_transform_is_refused(self):
        for transform in ("rotate(1e400)", "skewX(1e999)", "matrix(1 0 0 1 1e400 0)"):
            with self.subTest(transform=transform), self.assertRaisesRegex(importer.ImportError_, "not finite"):
                self.svg(f'<path transform="{transform}" d="M0 0L5 5"/>')

    def test_svg_point_budget_is_refused(self):
        with mock.patch.object(importer, "MAX_IMPORT_POINTS", 10):
            with self.assertRaisesRegex(importer.ImportError_, "more than 10 points"):
                self.svg('<path d="M0 0 L1 1 L2 0 L3 1 L4 0 L5 1"/>' * 2)
            with self.assertRaisesRegex(importer.ImportError_, "more than 10 points"):
                self.svg('<polyline points="' + "1,1 2,2 " * 6 + '"/>')
            self.assertEqual(len(self.svg('<path d="M0 0 L1 1 L2 0"/>').paths), 1)

    def test_native_path_point_cap_is_refused(self):
        with self.assertRaisesRegex(importer.ImportError_, "more than 1,000,000 points"):
            importer.parse_path_d("M0 0" + " L1 1 L0 0" * 500_001)

    def test_non_finite_dxf_numbers_are_refused(self):
        for entity in ("0\nCIRCLE\n10\n0\n20\n0\n40\ninf\n", "0\nARC\n10\n0\n20\n0\n40\n5\n50\nnan\n51\n90\n",
                       "0\nLWPOLYLINE\n70\n-inf\n10\n0\n20\n0\n10\n5\n20\n5\n"):
            with self.subTest(entity=entity), self.assertRaisesRegex(importer.ImportError_, "not a finite number"):
                importer.load_dxf(self.write("bad.dxf", self.DXF.format(entity)))

    def test_huge_dxf_radius_flattens_at_the_step_cap(self):
        loaded = importer.load_dxf(self.write("big.dxf", self.DXF.format("0\nCIRCLE\n10\n0\n20\n0\n40\n1e300\n")))
        self.assertEqual(len(loaded.paths[0].points), 400)

    def test_entities_as_a_value_is_not_a_section(self):
        with self.assertRaisesRegex(importer.ImportError_, "no ENTITIES section"):
            importer.load_dxf(self.write("odd.dxf", "1\nENTITIES\n"))

    def test_dxf_size_entity_and_point_limits_are_refused(self):
        lines = self.write("lines.dxf", self.DXF.format("0\nLINE\n10\n0\n20\n0\n11\n5\n21\n5\n" * 3))
        with mock.patch.object(importer, "MAX_DXF_BYTES", 64), \
                self.assertRaisesRegex(importer.ImportError_, "size limit"):
            importer.load_dxf(lines)
        with mock.patch.object(importer, "MAX_DXF_ENTITIES", 2), \
                self.assertRaisesRegex(importer.ImportError_, "more than 2 entities"):
            importer.load_dxf(lines)
        with mock.patch.object(importer, "MAX_IMPORT_POINTS", 5), \
                self.assertRaisesRegex(importer.ImportError_, "more than 5 points"):
            importer.load_dxf(lines)
        self.assertEqual(len(importer.load_dxf(lines).paths), 3)

    def test_native_bulge_point_cap_is_refused(self):
        vertices = "".join(f"10\n{i}\n20\n0\n42\n1\n" for i in range(10_000))
        path = self.write("bulges.dxf", self.DXF.format("0\nLWPOLYLINE\n70\n0\n" + vertices))
        with self.assertRaisesRegex(importer.ImportError_, "more than 1,000,000 points"):
            importer.load_dxf(path, tolerance=1e-12)

    def test_studio3_size_and_point_limits_are_refused(self):
        circle = Path(__file__).parent / "fixtures/studio3/studio5/08-circle.studio3"
        with mock.patch.object(importer, "MAX_STUDIO3_BYTES", 1024), \
                self.assertRaisesRegex(importer.ImportError_, "size limit"):
            importer.load_studio3(circle)
        with mock.patch.object(importer, "MAX_IMPORT_POINTS", 5), \
                self.assertRaisesRegex(importer.ImportError_, "more than 5 points"):
            importer.load_studio3(circle)
        from cutline import studio3_paths
        with mock.patch.object(studio3_paths, "MAX_VERTICES", 1), \
                self.assertRaisesRegex(importer.ImportError_, "more than 1 points"):
            importer.load_studio3(circle)
        self.assertTrue(importer.load_studio3(circle).paths)

    def test_studio3_scan_stays_linear_when_records_overlap(self):
        import struct
        import time
        from cutline import studio3, studio3_paths

        # 50,000 shape records whose properties blocks all end at one shared outline, with no image
        # marker: a scan that searches each block for the marker reads about 7.5 GB and takes seconds.
        records, unit = 50_000, 6
        page = bytes(0x29) + struct.pack("<ff", 210, 297) + bytes(8)
        head = b"\x01" + struct.pack("<I", 4) + b"\x01" + struct.pack("<I", 4 + len(page)) + page
        base = 0x412 + len(head)
        shared = base + records * unit
        body = b"".join(b"\x00\x01" + struct.pack("<I", shared - (base + i * unit) - 2) for i in range(records))
        tail = (bytes(65) + b"\x01" + struct.pack("<I", 4) + b"\x01" + bytes(8) + b"\x01" + struct.pack("<I", 4)
                + struct.pack("<I", 1) + b"a" + bytes(16))
        content = head + body + tail
        document = studio3.MAGIC + b"\x01" + struct.pack("<I", 4 + len(content)) + content
        header = studio3.MAGIC.ljust(0x10, b"\0") + struct.pack("<Q", len(document))
        data = header.ljust(0x400, b"\0") + document
        began = time.perf_counter()
        shapes = studio3_paths.scan_shapes(data)
        self.assertLess(time.perf_counter() - began, 2.0)   # about 0.06 s linear, 7.7 s quadratic
        self.assertEqual(len(shapes), records)

    def test_damaged_images_raise_the_plain_error(self):
        import struct
        import zlib
        from PIL import Image
        from cutline import pixscan, sticker_assets

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        stream = io.BytesIO()
        Image.new("RGBA", (64, 64), "red").save(stream, "PNG")
        png = stream.getvalue()
        start = png.find(b"IDAT") - 4
        size = struct.unpack(">I", png[start:start + 4])[0]
        pixels = png[start + 8:start + 8 + size]
        broken_png = (png[:start] + chunk(b"IDAT", pixels[:size // 2]) + chunk(b"\xf6+\xc8C", pixels[size // 2:])
                      + png[start + 12 + size:])                  # Pillow raises SyntaxError
        stream = io.BytesIO()
        Image.new("RGBA", (4, 4)).save(stream, "TIFF")
        tiff = bytearray(stream.getvalue())
        ifd = struct.unpack_from("<I", tiff, 4)[0]
        struct.pack_into("<I", tiff, ifd + 2 + 12 * struct.unpack_from("<H", tiff, ifd)[0], 2)   # TypeError
        for name, data in (("broken.png", broken_png), ("broken.tif", bytes(tiff))):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "^Could not open"):
                sticker_assets.load(self.write(name, data))
        with self.assertRaisesRegex(ValueError, "^Could not open"):
            pixscan.import_photo(self.folder / "broken.png")
        import base64
        with self.assertRaisesRegex(ValueError, "^Could not read the sticker image"):
            sticker_assets._image(base64.b64encode(broken_png).decode("ascii"))

    def test_oversized_image_files_are_refused(self):
        from cutline import pixscan, sticker_assets
        path = self.write("big.png", bytes(100))
        with mock.patch.object(sticker_assets, "MAX_FILE_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "image file under"):
                sticker_assets.load(path)
            with self.assertRaisesRegex(ValueError, "photo file under"):
                pixscan.import_photo(path)
