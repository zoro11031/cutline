"""Machine calibration stored in the cutter, as Silhouette Studio stores it.

The command bytes and units are pinned to Studio 5.0.556.1 traffic captured
on a Cameo 4 (firmware 1.20) on 2026-11-29; see docs/studying-studio.md. The
simulated cutter below holds the values the way the real one was seen to:
TB72 and FB set them without a reply, TB71 and FA read them back.
"""

import io
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cutline import calibration, cli, geometry, graphtec, transport, verify
from cutline.calibration import MachineCalibration


class SimulatedCutter(transport.Transport):
    """Stores TB72 and FB, answers TB71, FA and status like the Cameo 4 did."""

    name = "simulated"
    can_read = True

    def __init__(self, model="Silhouette Cameo 4", stored=MachineCalibration(), *, ignore_writes=False,
                 busy_polls=1, can_read=True):
        self.device = graphtec.device_by_name(model)
        self.stored = stored
        self.ignore_writes = ignore_writes
        self.busy_polls = busy_polls
        self.busy = 0
        self.can_read = can_read
        self.written = []
        self.replies = []

    def write(self, data):
        self.written.append(data)
        text = data.decode()
        if data == graphtec.CMD_ESC + graphtec.ESC_ENQ:
            self.replies.append(b"1\x03" if self.busy else b"0\x03")
            self.busy = max(0, self.busy - 1)
        elif text == "TB71\x03":
            self.replies.append(f"{self.stored.offset_y:5d},{self.stored.offset_x:5d}\x03".encode())
        elif text == "FA\x03":
            self.replies.append(f"{self.stored.stretch_y:5d},{self.stored.stretch_x:5d}\x03".encode())
        elif match := re.fullmatch(r"TB72,(-?\d+),(-?\d+)\x03", text):
            self.busy = self.busy_polls
            if not self.ignore_writes:
                y, x = map(int, match.groups())
                self.stored = MachineCalibration(x, y, self.stored.stretch_x, self.stored.stretch_y)
        elif match := re.fullmatch(r"FB(-?\d+),(-?\d+)\x03", text):
            self.busy = self.busy_polls
            if not self.ignore_writes:
                y, x = map(int, match.groups())
                self.stored = MachineCalibration(self.stored.offset_x, self.stored.offset_y, x, y)
        return len(data)

    def read(self, size=64, timeout_ms=10000):
        if not self.replies:
            raise transport.TransportError("nothing left to say")
        return self.replies.pop(0)

    def commands(self):
        return [w for w in self.written if w[:1] != graphtec.CMD_ESC and w not in (b"TB71\x03", b"FA\x03")]


class TestCapturedEncoding(unittest.TestCase):
    """Each case is a ruler position and the bytes Studio sent for it."""

    def test_offset_rulers(self):
        for x, y, sent in ((0.5, 0.0, "TB72,0,10"), (0.5, -0.3, "TB72,-6,10"),
                           (0.0, -0.3, "TB72,-6,0"), (0.0, 0.0, "TB72,0,0")):
            with self.subTest(x=x, y=y):
                target = MachineCalibration(calibration.offset_units(x), calibration.offset_units(y))
                self.assertEqual(target.commands()[0], sent)

    def test_distance_rulers(self):
        for across, along, sent in ((201.0, 200.0, "FB0,-50"), (201.0, 198.5, "FB76,-50"),
                                    (200.0, 200.0, "FB0,0")):
            with self.subTest(across=across, along=along):
                target = MachineCalibration(stretch_x=calibration.stretch_units(across),
                                            stretch_y=calibration.stretch_units(along))
                self.assertEqual(target.commands()[1], sent)

    def test_replies_read_back_in_y_x_order(self):
        stored = calibration.from_replies("    0,   10", "    0,  -50")
        self.assertEqual(stored, MachineCalibration(offset_x=10, stretch_x=-50))
        self.assertEqual(stored.offset_mm, (0.5, 0.0))
        self.assertEqual(stored.stretch_percent, (-0.5, 0.0))
        self.assertEqual(calibration.from_replies("   -6,   10", "   76,  -50"),
                         MachineCalibration(10, -6, -50, 76))
        for bad in ("", "0", "a,b", "1,2,3"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                calibration.parse_pair(bad)

    def test_studio_shows_a_stored_stretch_as_a_measured_distance(self):
        # Studio read FA = -50 on reconnecting and showed 201.0 mm (-0.50 %).
        self.assertAlmostEqual(calibration.measured_distance(-50), 201.0, places=1)
        self.assertEqual(calibration.measured_distance(0), 200.0)


class TestMeasuringWithACorrectionInPlace(unittest.TestCase):
    def test_a_residual_offset_adds_to_the_stored_one(self):
        self.assertEqual(calibration.adjusted_offset(10, 0.0), 10)
        self.assertEqual(calibration.adjusted_offset(10, -0.5), 0)
        self.assertEqual(calibration.adjusted_offset(-6, 0.1), -4)

    def test_an_exact_distance_keeps_the_stored_stretch(self):
        self.assertEqual(calibration.stretch_units(200.0, current=-50), -50)
        self.assertEqual(calibration.stretch_units(200.0, current=76), 76)
        # Still 0.4 mm long with -0.50 % in place: shrink further.
        self.assertLess(calibration.stretch_units(200.4, current=-50), -50)

    def test_target_for_each_step(self):
        current = MachineCalibration(10, -6, -50, 76)
        self.assertEqual(calibration.target_for(current, "reset"), MachineCalibration())
        self.assertEqual(calibration.target_for(current, "offset", x=-0.5),
                         MachineCalibration(0, -6, -50, 76))
        self.assertEqual(calibration.target_for(current, "offset", x=0.5, absolute=True),
                         MachineCalibration(10, -6, -50, 76))
        self.assertEqual(calibration.target_for(current, "distance", across=201.0, absolute=True),
                         MachineCalibration(10, -6, -50, 76))
        self.assertEqual(calibration.target_for(current, "distance", along=200.0),
                         MachineCalibration(10, -6, -50, 76))
        for kind, readings in (("offset", {}), ("distance", {}), ("other", {"x": 1})):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                calibration.target_for(current, kind, **readings)

    def test_measurements_outside_studios_rulers_are_refused(self):
        for measured in (195.9, 204.1, float("nan"), float("inf")):
            with self.subTest(measured=measured), self.assertRaises(ValueError):
                calibration.stretch_units(measured)
        self.assertFalse(calibration.distance_in_range(200.0, 0.0))
        with self.assertRaisesRegex(ValueError, "positive distance"):
            calibration.stretch_units(200.0, expected_mm=0.0)
        self.assertEqual(calibration.stretch_units(196.0), 204)
        self.assertEqual(calibration.stretch_units(204.0), -196)
        with self.assertRaises(ValueError):
            calibration.offset_units(float("nan"))

    def test_previews_and_studio_ruler_mode(self):
        stored = MachineCalibration(10, -6, -50, 76)
        self.assertTrue(calibration.nothing_measured("offset", x=0.01, y=0.0))
        self.assertTrue(calibration.nothing_measured("offset", x=0.5, y=-0.3, absolute=True, current=stored))
        self.assertFalse(calibration.nothing_measured("offset", x=0.0, y=-0.3, absolute=True, current=stored))
        preview = calibration.store_preview("offset", {"x": 0.2, "y": 0.0}, current=stored)
        self.assertIn("+0.50 → +0.70 mm", preview)
        self.assertIn("+ moves cuts right (X) and down (Y)", preview)
        direct = calibration.store_preview("offset", {"x": 0.0, "y": 0.0}, current=stored, absolute=True)
        self.assertIn("directly to X +0.00 mm", direct)
        with self.assertRaises(ValueError):
            calibration.store_preview("offset", {"x": 2.0, "y": 0.0}, current=stored)
        self.assertIn("-0.50 %", calibration.distance_readout(201.0, 200.0, absolute=True))
        self.assertIn("A–B 201.0 mm", stored.describe_rulers())

    def test_offset_readings_that_add_nothing_offer_the_offset_back_to_zero(self):
        stored = MachineCalibration(10, 0, -50, 0)
        readings, question = calibration.zero_offer("offset", stored)
        self.assertTrue(calibration.nothing_measured("offset", **readings))
        self.assertIn("distance adjustment is kept", question)
        self.assertIn("X +0.50 mm, Y +0.00 mm", question)
        self.assertEqual(calibration.target_for(stored, "offset", absolute=True, **readings),
                         MachineCalibration(0, 0, -50, 0))
        self.assertIsNone(calibration.zero_offer("offset", MachineCalibration(0, 0, -50, 76)))
        self.assertIsNone(calibration.zero_offer("offset", None))
        self.assertIsNone(calibration.zero_offer("reset", stored))
        # Distance readings are exact, so 200 mm clears them directly without zero_offer.
        question = calibration.store_preview("distance", dict(across=200.0, along=200.0),
                                             current=stored, absolute=True)
        self.assertIn("It holds A–B 201.0 mm, 1–2 200.0 mm now. This replaces both.", question)
        self.assertIn("have not been read. This replaces both.",
                      calibration.store_preview("distance", dict(across=200.0, along=200.0), absolute=True))
        self.assertIn("have not been read. This adds to them.",
                      calibration.store_preview("distance", dict(across=199.0, along=200.0)))
        self.assertIsNone(calibration.zero_offer("distance", stored))
        self.assertEqual(calibration.target_for(stored, "distance", absolute=True, across=200, along=200),
                         MachineCalibration(10, 0, 0, 0))
        self.assertFalse(calibration.nothing_measured("offset", x=0, y=0, absolute=True, current=stored))
        self.assertFalse(calibration.nothing_measured("distance", across=200, along=200, absolute=True,
                                                      current=stored))


class TestWritingToTheCutter(unittest.TestCase):
    def test_only_changed_values_are_written_and_then_read_back(self):
        cutter = SimulatedCutter()
        got = calibration.write(cutter, MachineCalibration(10, 0, 0, 0), sleep=lambda s: None)
        self.assertEqual(got, MachineCalibration(10, 0, 0, 0))
        self.assertEqual(cutter.commands(), [b"TB72,0,10\x03"])
        self.assertEqual(cutter.written[-2:], [b"TB71\x03", b"FA\x03"])
        got = calibration.write(cutter, MachineCalibration(10, 0, -50, 76), sleep=lambda s: None, current=got)
        self.assertEqual(cutter.commands(), [b"TB72,0,10\x03", b"FB76,-50\x03"])
        self.assertEqual(got, cutter.stored)

    def test_an_unchanged_target_sends_nothing(self):
        cutter = SimulatedCutter(stored=MachineCalibration(1, 2, 3, 4))
        calibration.write(cutter, MachineCalibration(1, 2, 3, 4), sleep=lambda s: None)
        self.assertEqual(cutter.commands(), [])

    def test_waits_out_the_busy_status_after_a_write(self):
        cutter = SimulatedCutter(busy_polls=3)
        sleeps = []
        calibration.write(cutter, MachineCalibration(0, 1, 0, 0), sleep=sleeps.append)
        self.assertEqual(len(sleeps), 3)

    def test_read_uses_studios_queries(self):
        cutter = SimulatedCutter(stored=MachineCalibration(10, -6, -50, 76))
        self.assertEqual(calibration.read(cutter), MachineCalibration(10, -6, -50, 76))
        self.assertEqual(cutter.written, [b"TB71\x03", b"FA\x03"])


class TestSheets(unittest.TestCase):
    def test_squares_sit_in_each_crosss_upper_left_quadrant(self):
        for name in ("Letter", "A4"):
            w, h = geometry.sheet(name).size(True)
            targets = calibration.targets(w, h)
            self.assertEqual(len(targets), 8)
            for target, path in zip(targets, calibration.calibration_paths(w, h)):
                with self.subTest(sheet=name, target=target.number):
                    xs = [p[0] for p in path.points]
                    ys = [p[1] for p in path.points]
                    self.assertEqual((max(xs), max(ys)), (target.x, target.y))
                    self.assertAlmostEqual(max(xs) - min(xs), calibration.SQUARE_MM)
                    self.assertTrue(path.closed)

    def test_too_small_a_sheet_is_refused(self):
        for size in ((100.0, 150.0), (140.0, 279.4), (215.9, 220.0)):
            with self.subTest(size=size), self.assertRaises(ValueError):
                calibration.targets(*size)
        with self.assertRaises(ValueError):
            calibration.distance_lines(150.0, 150.0)

    def test_cut_summary_highlights_active_settings_and_cautions(self):
        plan = calibration.build_calibration_job(215.9, 279.4, force=12, passes=1, depth=2)
        summary = calibration.cut_summary(plan)
        self.assertIn("Force 12", summary)
        self.assertNotIn("Note:", summary)
        heavy = calibration.build_calibration_job(215.9, 279.4, passes=3, blade_options={"holder": 2})
        heavy_summary = calibration.cut_summary(heavy)
        self.assertIn("Holder 2", heavy_summary)
        self.assertIn("3 passes", heavy_summary)
        self.assertIn("Note:", heavy_summary)
        staged = calibration.build_calibration_job(215.9, 279.4, passes=4, force=25, blade_options={
            "pass_stages": (graphtec.PassStage(8, 4, 2), graphtec.PassStage(16, 3, 4, 2))})
        summary = calibration.cut_summary(staged)
        self.assertIn("4 passes are active", summary)
        for force in (8, 16, 25):
            self.assertIn(f"force {force},", summary)

    def test_the_calibration_cut_verifies_and_decodes_to_the_squares(self):
        plan = calibration.build_calibration_job(215.9, 279.4)
        self.assertEqual(plan.blocked, [])
        self.assertTrue(plan.registration)
        self.assertEqual(plan.offset_mm, (0.0, 0.0))
        decoded = verify.decode(plan.stream)
        ox, oy = plan.marks.origin_mm
        # Compared in the cutter's own 0.05 mm steps, which the stream is rounded to.
        su = graphtec.su
        corners = sorted((su(max(x for x, _ in p)), su(max(y for _, y in p))) for p in decoded.paths)
        wanted = sorted((su(t.x - ox), su(t.y - oy)) for t in calibration.targets(215.9, 279.4))
        self.assertEqual(corners, wanted)

    def test_the_calibration_cut_ignores_the_standing_offset(self):
        with mock.patch("cutline.config.cut_offset", return_value=(1.0, -1.0)):
            plan = calibration.build_calibration_job(215.9, 279.4)
        self.assertEqual(plan.offset_mm, (0.0, 0.0))

    def test_distance_lines_are_cut_the_separation_apart(self):
        lines, plan = calibration.build_distance_job(215.9, 279.4)
        self.assertEqual(plan.blocked, [])
        self.assertFalse(plan.registration)
        decoded = verify.decode(plan.stream)
        self.assertEqual(len(decoded.paths), 4)
        a, b, one, two = decoded.paths
        self.assertAlmostEqual(b[0][0] - a[0][0], 200.0, places=2)
        self.assertAlmostEqual(two[0][1] - one[0][1], 200.0, places=2)
        self.assertAlmostEqual(lines.paths()[1].points[0][0] - lines.paths()[0].points[0][0], 200.0)

    def test_a_calibration_cut_returns_to_origin_by_default(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline fc10a0a; the fork already behaved this way."""
        send = {"cutter": "Silhouette Cameo 4", "mat": "auto", "end_position": "below", "end_feed_mm": 12.0}
        from_a_window = calibration.job_options(send)
        self.assertEqual(from_a_window["cutter"], "Silhouette Cameo 4")
        self.assertNotIn("end_position", from_a_window)
        self.assertNotIn("end_feed_mm", from_a_window)
        plans = {"squares": calibration.build_calibration_job(215.9, 279.4, **from_a_window),
                 "lines": calibration.build_distance_job(215.9, 279.4, **from_a_window)[1]}
        for name, plan in plans.items():
            with self.subTest(cut=name):
                self.assertEqual(plan.blocked, [])
                home = graphtec.frame(graphtec.return_to_start_commands(plan.device))
                self.assertTrue(plan.stream.endswith(home), plan.stream[-40:])
                self.assertNotIn(b"SO0", plan.stream)
        for asked in ({"end_position": "below"}, {"end_feed_mm": 5.0},
                      {"end_position": None, "end_feed_mm": 5.0}):
            with self.subTest(asked=asked):
                for fed in (calibration.build_calibration_job(215.9, 279.4, **asked),
                            calibration.build_distance_job(215.9, 279.4, **asked)[1]):
                    self.assertEqual(fed.blocked, [])
                    self.assertTrue(fed.stream.endswith(graphtec.frame("SO0")), fed.stream[-40:])
        with self.assertRaisesRegex(ValueError, "Select Feed"):
            calibration.build_distance_job(215.9, 279.4, end_position="start", end_feed_mm=5.0)

    def test_the_printed_sheet_carries_the_jobs_own_marks_and_every_cross(self):
        plan = calibration.build_calibration_job(215.9, 279.4)
        svg = calibration.calibration_sheet_svg(plan)
        self.assertIn('width="215.9mm" height="279.4mm"', svg)
        self.assertIn(plan.marks.describe(), svg)
        for target in calibration.targets(215.9, 279.4):
            self.assertIn(f">{target.number}</text>", svg)
        s = plan.marks.square
        self.assertIn(f'<rect x="{calibration._n(s.x)}" y="{calibration._n(s.y)}" '
                      f'width="{calibration._n(s.w)}"', svg)
        self.assertNotIn('id="cut"', svg)

    def test_every_cross_carries_rulers_that_touch_nothing_else(self):
        plan = calibration.build_calibration_job(215.9, 279.4)
        rects, texts = calibration.sheet_items(plan)
        ticks = [r for r in rects if abs(min(r[2], r[3]) - calibration.RULER_TICK_W_MM) < 1e-9]
        per_cross = len(ticks) // 8
        self.assertEqual(len(ticks), per_cross * 8)
        offsets = [offset for offset, _ in calibration.ruler_ticks()]
        # Both sides of Studio's ±2 mm range at every half millimeter, then whole ones to ±5.
        for wanted in (-5, -2, -1.5, -0.5, 1.5, 2, 5):
            self.assertIn(wanted, offsets)
        self.assertNotIn(-3.5, offsets)
        lengths = dict(calibration.ruler_ticks())
        self.assertGreater(lengths[-5.0], lengths[-1.0])
        self.assertGreater(lengths[-1.0], lengths[-0.5])

        def overlaps(a, b):
            return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]

        for target in calibration.targets(215.9, 279.4):
            mine = [r for r in ticks if abs(r[0] - target.x) < 6 and abs(r[1] - target.y) < 6]
            self.assertEqual(len(mine), per_cross)
            square = (target.x - calibration.SQUARE_MM, target.y - calibration.SQUARE_MM,
                      calibration.SQUARE_MM, calibration.SQUARE_MM)
            number = (target.x + 3, target.y + 8 - 4.0, 4.0, 4.0)
            for i, tick in enumerate(mine):
                self.assertFalse(overlaps(tick, square), (target.number, tick))
                self.assertFalse(overlaps(tick, number), (target.number, tick))
                for other in mine[i + 1:]:
                    self.assertFalse(overlaps(tick, other), (target.number, tick, other))
        svg = calibration.calibration_sheet_svg(plan)
        self.assertIn("Ruler ticks: every 0.5 mm", svg)
        self.assertIn("(+ right, - left)", svg)
        self.assertIn("(+ down, - up)", svg)

    @unittest.skipUnless(shutil.which("rsvg-convert"), "rsvg-convert is not installed")
    def test_the_printed_sheet_renders_at_letter_size(self):
        plan = calibration.build_calibration_job(215.9, 279.4)
        with tempfile.TemporaryDirectory() as folder:
            svg, png = Path(folder) / "sheet.svg", Path(folder) / "sheet.png"
            calibration.write_calibration_sheet(svg, plan)
            subprocess.run(["rsvg-convert", "-d", "150", "-p", "150", str(svg), "-o", str(png)], check=True)
            header = png.read_bytes()[16:24]
            self.assertEqual((int.from_bytes(header[:4], "big"), int.from_bytes(header[4:], "big")),
                             (1275, 1650))


class TestPrintedPdf(unittest.TestCase):
    """The PDF is what gets printed, so it is read back by the same mark
    finder `cutline check-sheet` uses, not just inspected as text."""

    def test_pdf_structure_and_page_size(self):
        plan = calibration.build_calibration_job(210.0, 297.0)
        data = calibration.calibration_sheet_pdf(plan)
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"/MediaBox [0 0 595.276 841.89]", data)
        start = int(data.rsplit(b"startxref", 1)[1].split()[0])
        self.assertTrue(data[start:].startswith(b"xref"))
        for offset in re.findall(rb"(\d{10}) 00000 n", data):
            self.assertRegex(data[int(offset):int(offset) + 12], rb"^\d+ 0 obj")

    def test_pdf_and_svg_draw_the_same_rectangles(self):
        plan = calibration.build_calibration_job(215.9, 279.4)
        rects, texts = calibration.sheet_items(plan)
        pdf = calibration.calibration_sheet_pdf(plan)
        svg = calibration.calibration_sheet_svg(plan)
        self.assertEqual(pdf.count(b" re f"), len(rects))
        self.assertEqual(svg.count("<rect "), len(rects))
        self.assertEqual(pdf.count(b"Tj ET"), len(texts))

    @unittest.skipUnless(shutil.which("pdftoppm") and shutil.which("pdfinfo"), "poppler is not installed")
    def test_the_printed_marks_are_where_the_cut_expects_them(self):
        from cutline import sheet
        for name in ("Letter", "A4"):
            w, h = geometry.sheet(name).size(True)
            plan = calibration.build_calibration_job(w, h)
            with self.subTest(sheet=name), tempfile.TemporaryDirectory() as folder:
                pdf = Path(folder) / "cal.pdf"
                calibration.write_calibration_sheet(pdf, plan)
                report = sheet.measure(pdf, plan.marks)
                self.assertAlmostEqual(report.page_w_mm, w, places=1)
                self.assertAlmostEqual(report.page_h_mm, h, places=1)
                self.assertEqual(len(report.found), len(report.marks))
                self.assertLess(report.worst_error_mm, 0.1)


class TestCli(unittest.TestCase):
    def run_cli(self, *args, cutter=None):
        out = io.StringIO()
        patches = [mock.patch.object(cli, "say", lambda msg="", style=None: out.write(f"{msg}\n"))]
        if cutter is not None:
            cutter.__enter__ = lambda self=cutter: self
            patches.append(mock.patch.object(transport, "open_transport", return_value=cutter))
        with contextlib_exit(patches):
            code = cli.main(["calibrate", *args])
        return code, out.getvalue()

    def test_dry_runs_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            sheet = Path(folder) / "cal.pdf"
            self.assertEqual(self.run_cli("sheet", "--out", str(sheet))[0], 0)
            self.assertTrue(sheet.read_bytes().startswith(b"%PDF-1.4"))
            svg = Path(folder) / "cal.svg"
            self.assertEqual(self.run_cli("sheet", "--out", str(svg))[0], 0)
            self.assertIn("<svg", svg.read_text())
        with mock.patch.object(transport, "open_transport") as opened:
            code, out = self.run_cli("cut", "--dry-run", "--force", "12", "--passes", "1", "--depth", "2")
            self.assertEqual(code, 0)
            self.assertIn("Force 12", out)
            self.assertEqual(self.run_cli("distance-cut", "--dry-run", "--sheet", "A4")[0], 0)
            with self.assertRaises(SystemExit):
                self.run_cli("cut", "--dry-run", "--cutter", "Silhouette Cameo 3")
        self.assertEqual(opened.call_count, 0)

    def test_both_cuts_return_to_origin_unless_asked_to_feed(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 4581401; the fork already behaved this way."""
        home = graphtec.frame(graphtec.return_to_start_commands(graphtec.device_by_name("Silhouette Cameo 4")))
        feed = graphtec.frame("SO0")
        with tempfile.TemporaryDirectory() as folder:
            dump = Path(folder) / "cut.bin"
            for cut in ("cut", "distance-cut"):
                for extra, ending in (((), home), (("--end-position", "start"), home),
                                      (("--end-position", "below"), feed), (("--feed-mm", "5"), feed)):
                    with self.subTest(cut=cut, extra=extra):
                        self.assertEqual(self.run_cli(cut, "--dry-run", "--dump", str(dump), *extra)[0], 0)
                        self.assertTrue(dump.read_bytes().endswith(ending), dump.read_bytes()[-40:])

    def test_offset_dry_run_reads_but_does_not_write(self):
        cutter = SimulatedCutter(stored=MachineCalibration(4, 0, 0, 0))
        code, out = self.run_cli("offset", "--x", "0.3", "--dry-run", cutter=cutter)
        self.assertEqual(code, 0)
        self.assertIn("TB72,0,10", out)
        self.assertEqual(cutter.commands(), [])

    def test_distance_writes_studios_bytes_and_reads_them_back(self):
        cutter = SimulatedCutter()
        code, out = self.run_cli("distance", "--across", "201", "--along", "198.5", "-y", cutter=cutter)
        self.assertEqual(code, 0)
        self.assertEqual(cutter.commands(), [b"FB76,-50\x03"])
        self.assertIn("read back", out)

    def test_values_that_add_nothing_say_how_to_store_them_outright(self):
        # Reported 2026-12-13 for the windows: the default values could not take a stored value out.
        cutter = SimulatedCutter(stored=MachineCalibration(10, 0, -50, 0))
        for args in (("offset", "--x", "0", "--y", "0"), ("distance", "--across", "200", "--along", "200")):
            with self.subTest(args=args):
                code, out = self.run_cli(*args, "-y", cutter=cutter)
                self.assertEqual(code, 0)
                self.assertIn("Nothing to change.", out)
                self.assertIn("add --absolute", out)
                self.assertEqual(cutter.commands(), [])
        self.assertEqual(self.run_cli("offset", "--x", "0", "--y", "0", "--absolute", "-y", cutter=cutter)[0], 0)
        self.assertEqual(cutter.stored, MachineCalibration(0, 0, -50, 0))
        # Nothing stored for that pair, or already outright: nothing more to say.
        for args in (("offset", "--x", "0"), ("distance", "--across", "201", "--absolute")):
            with self.subTest(args=args):
                out = self.run_cli(*args, "-y", cutter=cutter)[1]
                self.assertIn("Nothing to change.", out)
                self.assertNotIn("--absolute", out)

    def test_the_test_lines_keep_the_link_until_the_cutter_has_finished(self):
        cutter = SimulatedCutter()
        with mock.patch.object(cutter, "run", return_value=99) as run:      # it stores values, it does not cut
            self.assertEqual(self.run_cli("distance-cut", "--sheet", "A4", "-y", cutter=cutter)[0], 0)
        self.assertEqual(run.call_count, 1)
        self.assertIs(run.call_args.kwargs.get("wait_done"), True)

    def test_both_cuts_return_the_sheet_unless_feed_is_asked_for(self):
        home = graphtec.frame(graphtec.return_to_start_commands(graphtec.device_by_name("Silhouette Cameo 4")))
        with tempfile.TemporaryDirectory() as folder:
            dump = Path(folder) / "job.bin"
            for step in ("cut", "distance-cut"):
                with self.subTest(step=step):
                    self.assertEqual(self.run_cli(step, "--dry-run", "--dump", str(dump))[0], 0)
                    self.assertTrue(dump.read_bytes().endswith(home), dump.read_bytes()[-40:])
                    # A feed distance is a request to feed, with or without Feed named, as it was before
                    # these cuts returned the sheet.
                    for feed in (("--end-position", "below"), ("--feed-mm", "5"),
                                 ("--end-position", "below", "--feed-mm", "5")):
                        dump.unlink()
                        self.assertEqual(self.run_cli(step, *feed, "--dry-run", "--dump", str(dump))[0], 0, feed)
                        self.assertTrue(dump.read_bytes().endswith(graphtec.frame("SO0")), (feed, dump.read_bytes()[-40:]))
            # The sheet to print is the same sheet whatever the cut will do afterwards.
            self.assertEqual(self.run_cli("sheet", "--feed-mm", "5", "--out", str(Path(folder) / "cal.pdf"))[0], 0)

    def test_reset_and_refusals(self):
        cutter = SimulatedCutter(stored=MachineCalibration(10, -6, -50, 76))
        self.assertEqual(self.run_cli("reset", "-y", cutter=cutter)[0], 0)
        self.assertEqual(cutter.stored, MachineCalibration())
        for model in ("Silhouette Cameo 3", "Silhouette Portrait 3"):
            with self.subTest(model=model), self.assertRaises(SystemExit):
                self.run_cli("reset", "-y", cutter=SimulatedCutter(model))
        with self.assertRaises(SystemExit):
            self.run_cli("offset", "--x", "3", "-y", cutter=SimulatedCutter())
        with self.assertRaises(SystemExit):
            self.run_cli("offset", "--x", "0.5", "-y", cutter=SimulatedCutter(ignore_writes=True))


class contextlib_exit:
    def __init__(self, managers):
        self.managers = managers

    def __enter__(self):
        for manager in self.managers:
            manager.__enter__()

    def __exit__(self, *exc):
        for manager in reversed(self.managers):
            manager.__exit__(*exc)


if __name__ == "__main__":
    unittest.main()


class TestDesktopCalibrationState(unittest.TestCase):
    """What both desktop windows show for machine calibration, decided in one place."""

    def test_unavailable_reason_checks_busy_model_and_connection_in_order(self):
        reason = calibration.unavailable_reason
        usb = ("usb", "cutter")
        cameo = "Silhouette Cameo 4"
        self.assertIn("Wait", reason(cameo, cameo, usb, None, busy=True))
        self.assertIn("can't store", reason("Silhouette Curio", cameo, usb, None, busy=False))
        self.assertEqual(reason(cameo, cameo, ("usb", ""), None, busy=False), "Connect a cutter to calibrate.")
        self.assertEqual(reason(cameo, cameo, usb, None, busy=False), "")

    def test_status_text_shows_stored_values_with_an_optional_prefix(self):
        from cutline.desktop_help import MACHINE_CALIBRATION
        cameo = "Silhouette Cameo 4"
        stored = MachineCalibration(offset_x=10, offset_y=-2)
        self.assertTrue(calibration.status_text(cameo, cameo, stored, prefix="In the cutter: ")
                        .startswith("In the cutter: X "))
        self.assertTrue(calibration.status_text(cameo, cameo, stored).startswith("X "))
        self.assertEqual(calibration.status_text(cameo, cameo), MACHINE_CALIBRATION["status"])
        self.assertEqual(calibration.status_text("Silhouette Curio", cameo), MACHINE_CALIBRATION["unsupported"])
