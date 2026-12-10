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

import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

from cutline import (calibration, cutters, editor_model, geometry, graphtec, job as job_mod, regmarks,
                         template, transport)
from cutline import importer
from cutline.graphtec import CutSettings, Step



class TestSeparateInsetGuard(unittest.TestCase):
    def test_separate_insets_must_be_four_sides_in_range(self):
        for insets in ((10, 10, 10), (10, 0, 10, 10), (10, 10, 10, regmarks.MAX_INSET_MM + 1)):
            with self.subTest(insets=insets), self.assertRaisesRegex(ValueError, "separate inset"):
                job_mod.build(sheet="Letter", portrait=False, mark_insets_mm=insets)
        self.assertEqual(job_mod.build(sheet="Letter", portrait=False, mark_insets_mm=(10,) * 4).blocked, [])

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
        self.assertTrue(any("mode='cross'" in e for e in j.blocked), j.blocked)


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


class TestStudio3ExportRefusals(unittest.TestCase):
    """What a .studio3 cannot hold yet is refused by name, never written approximately; what it can hold goes."""

    def project(self, *shapes, **changes):
        return editor_model.Project(279.4, 215.9, shapes, **changes)

    def test_score_is_refused(self):
        from cutline import studio3_export
        with self.assertRaisesRegex(studio3_export.ExportError, "Score"):
            studio3_export.document(self.project(editor_model.Shape("Rectangle", 20, 20, 30, 30, action="Score")))

    def test_a_line_color_both_cut_and_not_cut_is_refused(self):
        from cutline import studio3_export
        with self.assertRaisesRegex(studio3_export.ExportError, "#ff0000 are cut and not cut"):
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
                mock.patch.object(cli, "_console", None):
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
        )
        for argv, message in cases:
            with self.subTest(argv=argv):
                code, printed = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertIn(f"x {message}", printed)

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
