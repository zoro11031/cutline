"""Kerf compensation, StencilCraft's way.

StencilCraft defines it in crates/kerf (commit 274cccb8572be54529b23f58beaa56059e720b23):
each closed contour of a cut shape moves by half the kerf, outward when solid and
inward when it is a hole, corners mitred (beveled past the corner limit), rounded
or beveled. The expected outlines are StencilCraft's own: its nightly command-line
tool compensated the documents in tests/fixtures/stencilcraft/oracle/ with
"run --apply-kerf 1.0 --kerf-join J --kerf-limit L --export X.svg" (README.txt
there lists each run) and those SVGs are compared here. Other values are worked out
by hand.
"""

import json
import math
import pathlib
import tempfile
import unittest
from unittest import mock

from cutline import actions, cli, config, editor_model, holder_settings, importer, job, kerf, stencilcraft, template, tooling, verify
from cutline.importer import parse_path_d
from tests.exact_cuts import without_software_overcut

ORACLE = pathlib.Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "oracle"
FIXTURES = ORACLE.parent


def theirs(name):
    import re
    svg = (ORACLE / f"{name}.svg").read_text()
    return [sub for d in re.findall(r'<path d="([^"]+)"', svg) for sub in parse_path_d(d)]


def ours(document, join, limit, width=1.0):
    doc = json.loads((ORACLE / f"{document}.stencilcraft").read_text())
    cut = {m for op in doc["operations"] if op["kind"] == "cut" for m in op["members"]}
    out = []
    for shape in doc["shapes"]:
        contours = stencilcraft._contours(stencilcraft._elements(shape["path"], "test"), 0.025)
        out += kerf.compensate(contours, width, join, limit) if shape["id"] in cut else contours
    return out


def to_outline(points, outline, closed=True):
    """Largest distance from these points to the outline (a polyline)."""
    ring = list(outline) + ([outline[0]] if closed else [])

    def segment(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = dx * dx + dy * dy
        t = 0 if length == 0 else max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
        return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
    return max(min(segment(p, a, b) for a, b in zip(ring, ring[1:])) for p in points)


class TestAgainstStencilCraft(unittest.TestCase):
    CASES = (  # (oracle export, document, join, limit, largest deviation allowed in mm)
        ("kerf-squares-miter", "kerf-squares", "miter", 4, 1e-6),
        ("kerf-squares-bevel", "kerf-squares", "bevel", 4, 1e-6),
        ("kerf-squares-round", "kerf-squares", "round", 4, 0.006),
        ("kerf-sharp-miter-limit2", "kerf-sharp", "miter", 2, 1e-6),
        ("kerf-sharp-miter-limit4", "kerf-sharp", "miter", 4, 1e-6),
        ("kerf-sharp-miter-limit10", "kerf-sharp", "miter", 10, 1e-6),
        ("kerf-sharp-bevel", "kerf-sharp", "bevel", 4, 1e-6),
        ("kerf-sharp-round", "kerf-sharp", "round", 4, 0.01),
    )

    def test_every_join_and_corner_limit_matches(self):
        for name, document, join, limit, allowed in self.CASES:
            with self.subTest(name):
                expected, got = theirs(name), ours(document, join, limit)
                self.assertEqual(len(got), len(expected))
                for (want, _), (have, _) in zip(expected, got):
                    self.assertLessEqual(to_outline(want, have), allowed)
                    self.assertLessEqual(to_outline(have, want), allowed)

    def test_a_curved_ring_grows_outside_and_its_hole_shrinks(self):
        # The rosette's ring: circles of radius 185 and 177 round (240,220). StencilCraft's own
        # export flattens its offset curves 32 steps to a segment, so its chords sag up to 0.24 mm
        # off the true circles; its vertices, which lie on them, are compared.
        expected, got = theirs("kerf-ring-miter"), ours("kerf-ring", "miter", 4)
        self.assertEqual(len(got), 2)
        for (want, _), (have, _), radius in zip(expected, got, (185.5, 176.5)):
            self.assertLessEqual(to_outline(want, have), 0.005)
            for x, y in have:
                # The source circles are four cubics each, true to 0.027 % of the radius (0.05 mm here).
                self.assertAlmostEqual(math.hypot(x - 240, y - 220), radius, delta=0.06)


class TestRules(unittest.TestCase):
    def square(self, x, y, side):
        return ((x, y), (x + side, y), (x + side, y + side), (x, y + side))

    def test_holes_move_in_and_outlines_out(self):
        moved = kerf.compensate([(self.square(0, 0, 60), True), (self.square(15, 15, 30), True)], 1.0)
        # Half the 1 mm kerf: the outline to -0.5..60.5, the hole to 15.5..44.5.
        self.assertEqual(moved[0][0], ((-0.5, -0.5), (60.5, -0.5), (60.5, 60.5), (-0.5, 60.5)))
        self.assertEqual(moved[1][0], ((15.5, 15.5), (44.5, 15.5), (44.5, 44.5), (15.5, 44.5)))

    def test_an_island_in_a_hole_is_solid_again(self):
        rings = [(self.square(0, 0, 60), True), (self.square(10, 10, 40), True), (self.square(20, 20, 20), True)]
        moved = kerf.compensate(rings, 1.0)
        self.assertEqual(moved[2][0], ((19.5, 19.5), (40.5, 19.5), (40.5, 40.5), (19.5, 40.5)))

    def test_open_lines_and_a_hole_too_narrow_stay_as_drawn(self):
        slot = ((5.0, 10.0), (5.0, 10.3), (15.0, 10.3), (15.0, 10.0))
        line = ((0.0, 30.0), (20.0, 30.0))
        moved = kerf.compensate([(self.square(0, 0, 20), True), (slot, True), (line, False)], 0.5)
        # A 0.5 mm kerf would close the 0.3 mm slot; StencilCraft cuts it on its drawn line.
        self.assertEqual(moved[1], (slot, True))
        self.assertEqual(moved[2], (line, False))

    def test_unusable_settings_are_refused(self):
        for args in ((-0.1,), (math.nan,), (11.0,), (0.2, "square"), (0.2, "miter", 0.5), (True,)):
            with self.subTest(args), self.assertRaises(ValueError):
                kerf.check(*args)

    def test_a_number_too_large_for_a_float_is_refused_not_a_crash(self):
        # A JSON integer of 400 digits once overflowed in math.isfinite instead of being refused.
        for args in ((10 ** 400,), (0.2, "miter", 10 ** 400), (-10 ** 400,)):
            with self.subTest(args), self.assertRaises(ValueError):
                kerf.check(*args)

    def test_a_hole_s_corner_past_the_limit_is_beveled_as_a_solid_s_is(self):
        # Moving a hole in opens its reflex corners: a star-shaped hole's inner corners (miter
        # 1.32 times the offset) and a thin tooth of material pointing into a square hole.
        # Past the corner limit the corner is beveled, the same outline as bevel joins draw;
        # within the limit it keeps its whole miter. No oracle covers a hole's reflex corner:
        # this is the rule StencilCraft's kerf documents (see the module docstring), not its output.
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        star = [(40 * (1 if k % 2 == 0 else 0.3) * math.cos(math.pi / 2 + k * math.pi / 5),
                 40 * (1 if k % 2 == 0 else 0.3) * math.sin(math.pi / 2 + k * math.pi / 5)) for k in range(10)]
        tooth = [(-20, -20), (20, -20), (20, 20), (-20, 20), (-20, 0.8), (5, 0), (-20, -0.8)]
        frame = self.square(-100, -100, 200)
        for name, ring, past, within in (("star", star, 1.2, 1.5), ("tooth", tooth, 4, 100)):
            def hole(join, limit):
                return kerf.compensate([(frame, True), (ring, True)], 2.0, join, limit)[1][0]
            with self.subTest(name):
                beveled, bevel = hole("miter", past), hole("bevel", 4)
                self.assertEqual(len(beveled), len(bevel))
                self.assertLessEqual(to_outline(beveled, bevel), 1e-9)
                self.assertLessEqual(to_outline(bevel, beveled), 1e-9)
                if name == "star":
                    mitred, whole = hole("miter", within), hole("miter", 100)
                    self.assertEqual(len(mitred), len(whole))
                    self.assertLessEqual(to_outline(mitred, whole), 1e-9)
                    self.assertGreater(to_outline(whole, bevel), 0.1)

    def test_contours_apart_are_not_ray_cast_against_each_other(self):
        # A perforation: 400 small squares in one shape. Whether one lies in another is settled
        # by their boxes first; the vertex-by-vertex ray cast runs only where a box holds
        # another's, and here none does. Each square is solid, so each grows.
        squares = [(self.square(x * 2.0, y * 2.0, 0.5), True) for x in range(20) for y in range(20)]
        with mock.patch.object(kerf, "_inside", wraps=kerf._inside) as inside:
            moved = kerf.compensate(squares, 0.2)
            depths = stencilcraft._depths([points for points, _closed in squares])
        self.assertEqual(inside.call_count, 0)
        self.assertEqual(depths, [0] * 400)
        self.assertEqual(len(moved), 400)
        for points, _closed in moved:
            xs = [x for x, _y in points]
            self.assertAlmostEqual(max(xs) - min(xs), 0.7, places=9)

    def test_a_hole_whose_box_touches_its_outline_s_box_is_still_a_hole(self):
        # A triangle with a corner on the square's left edge: the ray cast counts that corner
        # inside, so the triangle is a hole, though the two boxes share their left side. The box
        # shortcut must not skip a box that only touches.
        square, triangle = self.square(0, 0, 10), [(0.0, 5.0), (5.0, 3.0), (5.0, 7.0)]
        self.assertEqual(stencilcraft._depths([square, triangle]), [0, 1])
        moved = kerf.compensate([(square, True), (triangle, True)], 1.0)
        self.assertGreater(min(x for x, _y in moved[1][0]), 0.0, "the hole moves in, off the edge")


class TestWhereItApplies(unittest.TestCase):
    def setUp(self):
        without_software_overcut(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def frame(self, **kerf_fields):
        doc = json.loads((FIXTURES / "stencil-frame.stencilcraft").read_text())
        doc["kerf"].update(kerf_fields)
        target = self.folder / "frame.stencilcraft"
        target.write_text(json.dumps(doc))
        return target

    def test_only_when_the_document_says_or_when_asked(self):
        square = ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))
        # Read as drawn either way. The kerf rides along only when the document says it applies.
        off = importer.load(self.frame(apply_to_exports=False))
        self.assertEqual(off.paths[0].points, square)
        self.assertIsNone(off.kerf)
        self.assertTrue(any("kerf of 0.2 mm is not applied" in w for w in off.warnings), off.warnings)
        on = importer.load(self.frame())
        self.assertEqual(on.paths[0].points, square)
        self.assertEqual(on.kerf, (0.2, "miter", 4.0))
        self.assertFalse(any("Kerf" in w for w in on.warnings), on.warnings)
        # Asked for: the job cuts with the tool holder's kerf, whatever the document says.
        built = job.build(imported=off, registration=False, holder_kerf={1: kerf.Setting(0.4, source="as asked")})
        self.assertTrue(any("2 objects on Tool Holder 1 compensated for kerf 0.4 mm" in w and "as asked" in w
                            for w in built.warnings), built.warnings)
        moved = kerf.compensate_paths(off.paths, kerf.Setting(0.4))[0]
        self.assertEqual(moved[0].points, ((-0.2, -0.2), (100.2, -0.2), (100.2, 100.2), (-0.2, 100.2)))
        # A kerf wider than Cutline takes is not taken, and the file says why.
        wide = importer.load(self.frame(width_mm=15.0))
        self.assertIsNone(wide.kerf)
        self.assertTrue(any("kerf of 15 mm is not used" in w for w in wide.warnings), wide.warnings)

    def test_only_plain_cut_passes_are_compensated(self):
        square = ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))
        doc = json.loads(self.frame().read_text())
        doc["operations"][0]["kind"] = "kiss-cut"
        target = self.folder / "kiss.stencilcraft"
        target.write_text(json.dumps(doc))
        drawing = importer.load(target)
        self.assertEqual(drawing.kerf, (0.2, "miter", 4.0))
        # A kiss-cut pass says no kerf may move it, and none does; the plain cut pass moves.
        self.assertEqual([p.kerf for p in drawing.paths], [False] * len(drawing.paths))
        moved, _origins, objects = kerf.compensate_paths(drawing.paths, kerf.Setting(*drawing.kerf))
        self.assertEqual((moved[0].points, objects), (square, 0))
        plain = importer.load(self.frame())
        self.assertEqual([p.kerf for p in plain.paths], [True] * len(plain.paths))
        self.assertNotEqual(kerf.compensate_paths(plain.paths, kerf.Setting(*plain.kerf))[0][0].points, square)

    def test_a_design_with_a_kerf_that_applies_is_compensated_when_sent_and_says_so(self):
        shape = editor_model.Shape("Rectangle", 10, 10, 40, 30)
        project = editor_model.Project(100, 100, (shape,), kerf=editor_model.Kerf(0.5, True))
        drawing = project.artwork()
        # Design hands over what is drawn, with the kerf it asks for; nothing is moved yet.
        xs = [x for x, _ in drawing.paths[0].points]
        self.assertEqual((min(xs), max(xs)), (10, 50))
        self.assertEqual(drawing.kerf, (0.5, "miter", 4.0))
        self.assertEqual(drawing.warnings, [])
        # Sent with that kerf on the tool holder: the outline grows by it, and the job says so.
        built = job.build(imported=drawing, registration=False, use_document_page=True,
                          holder_kerf={1: kerf.Setting(*drawing.kerf)})
        self.assertTrue(any("1 object on Tool Holder 1 compensated" in w for w in built.warnings),
                        built.warnings)
        self.assertAlmostEqual(max(b.w for b in verify.decode(built.stream).path_bboxes()), 40.5, delta=0.06)
        plain = job.build(imported=drawing, registration=False, use_document_page=True)
        self.assertAlmostEqual(max(b.w for b in verify.decode(plain.stream).path_bboxes()), 40.0, delta=0.06)
        self.assertFalse(any("Kerf" in w for w in plain.warnings), plain.warnings)
        unapplied = editor_model.Project(100, 100, (shape,), kerf=editor_model.Kerf(0.5, False)).artwork()
        self.assertEqual(unapplied.paths, editor_model.Project(100, 100, (shape,)).artwork().paths)
        self.assertEqual((unapplied.kerf, unapplied.warnings), (None, []))

    def moved_frame(self, **kerf_fields):
        """The stencil frame moved 20 mm in from the sheet's corner, so its grown outline stays on it."""
        doc = json.loads(self.frame(**kerf_fields).read_text())
        for shape in doc["shapes"]:
            for element in shape["path"]:
                for point in element.values() if isinstance(element, dict) else ():
                    point["x"] += 20
                    point["y"] += 20
        moved = self.folder / "moved.stencilcraft"
        moved.write_text(json.dumps(doc))
        return moved

    def cut(self, source, *extra):
        """`cutline cut --from source --dry-run` with `extra`: its exit code, what it said, and
        the widest path in the stream it dumped (None when it dumped none)."""
        target = self.folder / "cut.bin"
        target.unlink(missing_ok=True)
        with mock.patch.object(cli, "say") as say, mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            try:
                code = cli.main(["cut", "--from", str(source), "--no-registration", "--mark-inset", "3.5",
                                 "--sheet", "Letter", "--dry-run", "--dump", str(target), *extra])
            except SystemExit as stop:
                code = stop.code
        said = "\n".join(str(call.args[0]) for call in say.call_args_list if call.args)
        widest = max(b.w for b in verify.decode(target.read_bytes()).path_bboxes()) if target.exists() else None
        return code, said, widest

    def test_the_cli_cuts_the_compensated_outline(self):
        # The 100 mm square grows by the kerf: 0.2 mm from the document, 0.6 mm when asked.
        moved = self.moved_frame()
        for extra, grown in (([], 100.2), (["--apply-kerf", "0.6"], 100.6)):
            code, _said, widest = self.cut(moved, *extra)
            with self.subTest(extra=extra):
                self.assertEqual(code, 0)
                self.assertAlmostEqual(widest, grown, delta=0.06)

    def test_a_bare_apply_kerf_cuts_with_the_document_s_own_kerf(self):
        # The frame's 0.2 mm kerf, which the document does not say applies to output.
        moved = self.moved_frame(apply_to_exports=False)
        code, said, widest = self.cut(moved)
        self.assertEqual(code, 0)
        self.assertAlmostEqual(widest, 100.0, delta=0.06)
        self.assertIn("does not apply it to output", said)
        code, said, widest = self.cut(moved, "--apply-kerf")
        self.assertEqual(code, 0)
        self.assertAlmostEqual(widest, 100.2, delta=0.06)
        self.assertIn("2 objects on Tool Holder 1 compensated for kerf 0.2 mm", said)
        self.assertIn("the document's, as --apply-kerf asks", said)

    def test_a_bare_apply_kerf_on_a_document_with_no_kerf_is_refused_for_that(self):
        code, said, widest = self.cut(FIXTURES / "starter.stencilcraft", "--apply-kerf")
        self.assertEqual((code, widest), (1, None))
        self.assertIn("The document has no kerf width; give one, as in --apply-kerf 0.2.", said)

    def test_kerf_on_the_command_line_wins_over_the_document_per_holder(self):
        moved = self.moved_frame()        # the document's own 0.2 mm applies
        # --kerf for both holders; for holder 2 alone, holder 1 (which cuts) keeps the document's.
        for extra, grown in ((["--kerf", "0.6"], 100.6), (["--kerf", "2:1"], 100.2), (["--kerf", "1:0.6"], 100.6)):
            code, said, widest = self.cut(moved, *extra)
            with self.subTest(extra=extra):
                self.assertEqual(code, 0)
                self.assertAlmostEqual(widest, grown, delta=0.06)
        # 0 is no compensation, and says the document's kerf was left out.
        code, said, widest = self.cut(moved, "--kerf", "0")
        self.assertEqual(code, 0)
        self.assertAlmostEqual(widest, 100.0, delta=0.06)
        self.assertNotIn("compensated for kerf", said)
        self.assertIn("The document's kerf of 0.2 mm is not applied: a kerf of 0 was asked for.", said)
        # There is no tool holder 3, and a width is a number from 0 to 10.
        for extra, why in ((["--kerf", "3:1"], "--kerf 3:1: the tool holder is 1 or 2."),
                           (["--kerf", "wide"], "--kerf wide: 'wide' is not usable here."),
                           (["--kerf", "11"], "kerf width must be from 0 to 10 mm")):
            code, said, widest = self.cut(moved, *extra)
            with self.subTest(extra=extra):
                self.assertEqual((code, widest), (1, None))
                self.assertIn(why, said)

    def test_a_blade_named_on_the_command_line_brings_the_kerf_saved_for_it(self):
        plain = self.moved_frame(apply_to_exports=False)
        with mock.patch.object(config, "blade_kerf", return_value={"autoblade": 0.6}):
            code, said, widest = self.cut(plain, "--blade", "autoblade")
            self.assertEqual(code, 0)
            self.assertAlmostEqual(widest, 100.6, delta=0.06)
            self.assertIn("the AutoBlade's", said)
            # A blade with nothing saved has no kerf; holder 2's blade does not reach holder 1's cuts.
            for extra in (["--blade", "ratchet"], ["--blade", "2:autoblade"]):
                code, said, widest = self.cut(plain, *extra)
                with self.subTest(extra=extra):
                    self.assertEqual(code, 0)
                    self.assertAlmostEqual(widest, 100.0, delta=0.06)
            # The document's own kerf, when it applies, comes before the blade's; --kerf before both.
            for extra, grown in ((["--blade", "autoblade"], 100.2), (["--blade", "autoblade", "--kerf", "0.4"], 100.4)):
                code, said, widest = self.cut(self.moved_frame(), *extra)
                with self.subTest(extra=extra):
                    self.assertAlmostEqual(widest, grown, delta=0.06)
        code, said, widest = self.cut(plain, "--blade", "laser")
        self.assertEqual((code, widest), (1, None))
        self.assertIn("--blade laser: 'laser' is not usable here.", said)


def box(x0, y0, x1, y1, **fields):
    return template.CutPath(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), True, **fields)


def span(path):
    xs = [x for x, _y in path.points]
    return min(xs), max(xs)


class TestCompensatePaths(unittest.TestCase):
    """kerf.compensate_paths: a job's paths with one tool holder's kerf applied."""

    def test_one_object_s_hole_moves_in_and_its_outline_out(self):
        outline, hole = box(0, 0, 100, 100, shape=7), box(30, 30, 70, 70, shape=7)
        moved, origins, objects = kerf.compensate_paths((outline, hole), kerf.Setting(1.0))
        self.assertEqual([span(p) for p in moved], [(-0.5, 100.5), (30.5, 69.5)])
        self.assertEqual((origins, objects), ((0, 1), 1))
        # The rest of each path is kept: only its points move.
        self.assertEqual([(p.shape, p.closed) for p in moved], [(7, True), (7, True)])

    def test_paths_with_no_shape_number_are_taken_together_so_a_contour_inside_another_is_a_hole(self):
        # A DXF or Studio file numbers no shapes: a washer is two circles, and its hole must shrink.
        outline, inner, beside = box(0, 0, 100, 100), box(30, 30, 70, 70), box(120, 0, 150, 30)
        moved, origins, objects = kerf.compensate_paths((outline, inner, beside), kerf.Setting(1.0))
        self.assertEqual([span(p) for p in moved], [(-0.5, 100.5), (30.5, 69.5), (119.5, 150.5)])
        self.assertEqual((origins, objects), ((0, 1, 2), 2))
        # An island in the hole is solid again, and an outline left out still makes its hole a hole.
        island = box(45, 45, 55, 55)
        self.assertEqual(span(kerf.compensate_paths((outline, inner, island), kerf.Setting(1.0))[0][2]), (44.5, 55.5))
        moved, _origins, objects = kerf.compensate_paths((inner,), kerf.Setting(1.0), context=(outline,))
        self.assertEqual(([span(p) for p in moved], objects), ([(30.5, 69.5)], 1))
        # Two numbers are two objects as well.
        moved = kerf.compensate_paths((box(0, 0, 100, 100, shape=1), box(30, 30, 70, 70, shape=2)), kerf.Setting(1.0))[0]
        self.assertEqual(span(moved[1]), (29.5, 70.5))

    def test_a_path_a_kerf_must_not_move_and_an_open_line_stay_as_drawn(self):
        score = box(0, 0, 50, 50, kerf=False)
        line = template.CutPath(((0.0, 60.0), (50.0, 60.0)), False)
        cut = box(60, 0, 90, 30)
        moved, origins, objects = kerf.compensate_paths((score, line, cut), kerf.Setting(1.0))
        self.assertIs(moved[0], score)
        self.assertIs(moved[1], line)
        self.assertEqual((span(moved[2]), origins, objects), ((59.5, 90.5), (0, 1, 2), 1))

    def test_no_width_returns_the_paths_as_they_are(self):
        paths = (box(0, 0, 10, 10, shape=1),)
        self.assertEqual(kerf.compensate_paths(paths, kerf.Setting()), (paths, (0,), 0))
        with self.assertRaises(ValueError):
            kerf.compensate_paths(paths, kerf.Setting(11.0))

    def test_a_contour_that_splits_keeps_the_index_it_came_from(self):
        # A hole of two 10 mm squares joined by a 0.4 mm neck: the kerf closes the neck.
        outline = box(0, 0, 100, 100, shape=3)
        hole = template.CutPath(((20, 20), (30, 20), (30, 24.8), (40, 24.8), (40, 20), (50, 20), (50, 30), (40, 30),
                                 (40, 25.2), (30, 25.2), (30, 30), (20, 30)), True, shape=3)
        after = box(200, 200, 210, 210)
        moved, origins, objects = kerf.compensate_paths((outline, hole, after), kerf.Setting(1.0))
        self.assertEqual(origins, (0, 1, 1, 2))
        self.assertEqual(sorted(span(p) for p in moved[1:3]), [(20.5, 29.5), (40.5, 49.5)])
        self.assertEqual(objects, 2)

    def test_a_hole_whose_outline_is_left_out_still_moves_in(self):
        outline, hole = box(0, 0, 100, 100, shape=7), box(30, 30, 70, 70, shape=7)
        moved, origins, objects = kerf.compensate_paths((hole,), kerf.Setting(1.0), context=(outline,))
        self.assertEqual(([span(p) for p in moved], origins, objects), ([(30.5, 69.5)], (0,), 1))
        # Without its outline to say so, it would be taken for a solid part and grow.
        self.assertEqual(span(kerf.compensate_paths((hole,), kerf.Setting(1.0))[0][0]), (29.5, 70.5))
        # An object none of whose paths is cut here adds nothing.
        other = box(200, 200, 210, 210, shape=9)
        self.assertEqual(len(kerf.compensate_paths((hole,), kerf.Setting(1.0), context=(outline, other))[0]), 1)


class Picked:
    """A blade picked by hand, as tooling.ToolSelection answers."""

    def __init__(self, **choices):
        self.choices = {int(holder[1:]): blade for holder, blade in choices.items()}

    def selected(self, holder):
        return self.choices.get(holder, "")


class TestBladeKerf(unittest.TestCase):
    """Which kerf a tool holder cuts with: tooling.blade_kerf and holder_settings.KerfState."""

    TABLE = {"autoblade": 0.15, "kraft-2mm": 0.3, "rotary": 0.5}

    def test_every_blade_the_picker_names_can_have_a_kerf(self):
        from cutline import graphtec
        cameo = graphtec.device_by_name("Silhouette Cameo 4")
        self.assertEqual({key for key in tooling.tool_choices(cameo) if key}, set(tooling.BLADE_TYPES))
        self.assertTrue(set(tooling.DETECTED_BLADE.values()) <= set(tooling.BLADE_TYPES))

    def test_the_blade_picked_by_hand_then_the_one_the_cutter_reports(self):
        self.assertEqual(tooling.blade_kerf(1, self.TABLE, None, (2, 0)), (0.15, "AutoBlade"))
        self.assertEqual(tooling.blade_kerf(1, self.TABLE, Picked(h1="rotary"), (2, 0)), (0.5, "Rotary blade"))
        self.assertEqual(tooling.blade_kerf(2, self.TABLE, Picked(h1="rotary"), (2, 5)), (0.5, "Rotary blade"))
        # A known blade with nothing saved has a kerf of 0, not an unknown one.
        self.assertEqual(tooling.blade_kerf(1, self.TABLE, None, (1, 0)), (0.0, "Ratchet blade"))
        self.assertEqual(tooling.blade_kerf(1, self.TABLE, Picked(h1="fabric"), ()), (0.0, "Fabric blade"))

    def test_a_blade_that_cannot_be_told_has_no_kerf(self):
        for codes in ((), (0, 0), (7, 0), (255, 0)):
            self.assertEqual(tooling.blade_kerf(1, self.TABLE, None, codes), (None, ""), codes)
        self.assertEqual(tooling.blade_kerf(2, self.TABLE, None, (2,)), (None, ""))     # no reply for holder 2
        # Code 4 is a Kraft blade of either size: known only when both sizes have the same kerf.
        width, name = tooling.blade_kerf(1, self.TABLE, None, (4, 0))
        self.assertEqual((width, name), (None, tooling.KRAFT_UNKNOWN))
        both = {**self.TABLE, "kraft-3mm": 0.3}
        self.assertEqual(tooling.blade_kerf(1, both, None, (4, 0)), (0.3, "Kraft blade"))
        self.assertEqual(tooling.blade_kerf(1, {}, None, (4, 0)), (0.0, "Kraft blade"))

    def test_a_holder_s_override_comes_before_its_blade_and_zero_is_no_kerf(self):
        state = holder_settings.KerfState()
        built = state.settings(self.TABLE, None, (2, 5))
        self.assertEqual({h: (s.width_mm, s.source) for h, s in built.items()},
                         {1: (0.15, "the AutoBlade's"), 2: (0.5, "the Rotary blade's")})
        self.assertEqual(state.note(1, self.TABLE, None, (2, 5)), "AutoBlade: 0.15 mm.")
        state.set(1, 0.4)
        self.assertEqual(state.settings(self.TABLE, None, (2, 5))[1],
                         kerf.Setting(0.4, "miter", 4.0, "this tool holder's override"))
        self.assertEqual(state.note(1, self.TABLE, None, (2, 5)), "Set for this tool holder.")
        state.set(1, 0.0)           # no compensation, whatever the blade's kerf
        self.assertEqual(list(state.settings(self.TABLE, None, (2, 5))), [2])
        self.assertEqual(state.note(1, self.TABLE, None, (2, 5)), "No kerf compensation for this tool holder.")
        state.set(1, None)          # back to the blade's
        self.assertEqual(state.settings(self.TABLE, None, (2, 5))[1].width_mm, 0.15)
        # The corner join and limit are one pair, for both holders.
        state.join, state.limit = "round", 2.0
        self.assertEqual({(s.join, s.limit) for s in state.settings(self.TABLE, None, (2, 5)).values()}, {("round", 2.0)})

    def test_an_unknown_blade_gets_no_kerf_and_the_job_is_told_when_blades_have_one(self):
        state = holder_settings.KerfState()
        self.assertEqual(state.settings({}, None, ()), {})
        self.assertEqual(state.note(1, {}, None, ()), "", "no blade has a kerf: nothing to say")
        self.assertEqual(state.note(1, self.TABLE, None, ()), "Blade not known: no kerf is applied.")
        built = state.settings(self.TABLE, None, ())
        self.assertEqual([s.width_mm for s in built.values()], [0.0, 0.0])
        self.assertIn("No kerf on Tool Holder 1: its blade is not known.", built[1].note)
        # A Kraft blade of unknown size says which choice would settle it.
        self.assertIn("choose the Kraft blade's size", state.settings(self.TABLE, None, (4, 0))[1].note)
        # A known blade with nothing saved is not a problem to report.
        self.assertNotIn(1, state.settings(self.TABLE, None, (1, 0)))

    def test_a_document_s_kerf_is_taken_once_and_goes_with_the_document(self):
        state = holder_settings.KerfState()
        state.set(1, 0.7)
        said = state.take((0.2, "round", 3.0), "frame.stencilcraft")
        self.assertIn("Kerf set to 0.2 mm for both tool holders, from frame.stencilcraft.", said)
        self.assertIn("It was 0.7 mm.", said)
        self.assertEqual((state.override, state.join, state.limit), ({1: 0.2, 2: 0.2}, "round", 3.0))
        self.assertEqual(state.note(2, {}, None, ()), "From frame.stencilcraft.")
        self.assertEqual(state.settings({}, None, ())[2].source, "from frame.stencilcraft")
        # Typed over on one holder, then the same document sent again: nothing changes.
        state.set(1, 0.5)
        self.assertEqual(state.take((0.2, "round", 3.0), "frame.stencilcraft"), "")
        self.assertEqual(state.override, {1: 0.5, 2: 0.2})
        # Other artwork: what the document set goes, with its corners; what was typed stays.
        self.assertEqual(state.take(None, "plain.svg"), "")
        self.assertEqual((state.override, state.join, state.limit), ({1: 0.5, 2: None}, "miter", 4.0))
        # The same document with another kerf is another request.
        state.take((0.2, "miter", 4.0), "frame.stencilcraft")
        self.assertIn("0.3 mm", state.take((0.3, "miter", 4.0), "frame.stencilcraft"))
        self.assertEqual(state.override, {1: 0.3, 2: 0.3})


class TestBladeKerfTable(unittest.TestCase):
    """config.blade_kerf: each blade's kerf in settings.json, key blade_kerf_mm."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(config, "CONFIG_DIR", pathlib.Path(folder.name))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_blade_s_kerf_is_kept_and_zero_takes_it_away(self):
        self.assertEqual(config.blade_kerf(), {})
        config.save_blade_kerf("autoblade", 0.15)
        config.save_blade_kerf("rotary", 0.5)
        self.assertEqual(config.blade_kerf(), {"autoblade": 0.15, "rotary": 0.5})
        self.assertEqual(config.load_settings()["blade_kerf_mm"], {"autoblade": 0.15, "rotary": 0.5})
        config.save_blade_kerf("autoblade", 0)
        self.assertEqual(config.blade_kerf(), {"rotary": 0.5})
        self.assertEqual(config.load_settings()["blade_kerf_mm"], {"rotary": 0.5}, "the key is gone from the file")
        # The other settings are left alone.
        config.save_settings({**config.load_settings(), "last_preset": "Cardstock"})
        config.save_blade_kerf("rotary", 0.4)
        self.assertEqual(config.load_settings()["last_preset"], "Cardstock")

    def test_a_width_that_is_no_kerf_is_refused(self):
        for width in (-0.1, 10.5, float("nan"), float("inf"), "0.2", None, True):
            with self.subTest(width=width), self.assertRaises(ValueError):
                config.save_blade_kerf("autoblade", width)
        with self.assertRaises(ValueError):
            config.save_blade_kerf("", 0.2)
        self.assertEqual(config.blade_kerf(), {})

    def test_a_settings_file_holding_something_else_is_read_as_no_kerf(self):
        for stored in ("0.2", [0.2], {"autoblade": "wide", "rotary": -1, "ratchet": True, "fabric": 99}):
            config.save_settings({"blade_kerf_mm": stored})
            with self.subTest(stored=stored):
                self.assertEqual(config.blade_kerf(), {})
        config.save_settings({"blade_kerf_mm": {"autoblade": "wide", "rotary": 0.5}})
        self.assertEqual(config.blade_kerf(), {"rotary": 0.5})


class TestJobKerf(unittest.TestCase):
    """job.build(holder_kerf=): each tool holder's cuts are compensated for its own kerf."""

    def setUp(self):
        super().setUp()
        without_software_overcut(self)

    def art(self, *paths):
        return importer.Imported(tuple(paths), 215.9, 279.4, "test", "millimeters", [],
                                 page_size_mm=(215.9, 279.4), use_document_page=True)

    def widths(self, built):
        return [round(b.w, 2) for b in verify.decode(built.stream).path_bboxes()]

    def test_a_layer_job_compensates_each_holder_s_cuts_for_its_own_kerf(self):
        art = self.art(box(30, 30, 80, 80, layer=("A",), shape=0), box(110, 30, 150, 70, layer=("B",), shape=1))
        assignments = (actions.Assignment("A", holder=1), actions.Assignment("B", holder=2))
        options = dict(imported=art, send_mode="layer", assignments=assignments, registration=False,
                       cutter="Silhouette Cameo 4")
        self.assertEqual(self.widths(job.build(**options)), [50.0, 40.0])
        built = job.build(**options, holder_kerf={1: kerf.Setting(1.0), 2: kerf.Setting(0.2)})
        self.assertTrue(built.ok, built.rows)
        self.assertEqual([group.settings.holder for group in built.action_groups], [1, 2])
        self.assertEqual(self.widths(built), [51.0, 40.2])
        said = [w for w in built.warnings if "compensated for kerf" in w]
        self.assertEqual(len(said), 2, built.warnings)
        self.assertIn("1 object on Tool Holder 1 compensated for kerf 1 mm", said[0])
        self.assertIn("1 object on Tool Holder 2 compensated for kerf 0.2 mm", said[1])
        # A holder with no kerf cuts on the lines.
        self.assertEqual(self.widths(job.build(**options, holder_kerf={2: kerf.Setting(0.2)})), [50.0, 40.2])

    def test_a_standard_job_uses_the_kerf_of_the_holder_that_cuts(self):
        art = self.art(box(30, 30, 80, 80), box(110, 30, 150, 70))
        options = dict(imported=art, registration=False, cutter="Silhouette Cameo 4")
        self.assertEqual(self.widths(job.build(**options, holder_kerf={1: kerf.Setting(1.0)})), [51.0, 41.0])
        self.assertEqual(self.widths(job.build(**options, holder_kerf={2: kerf.Setting(1.0)})), [50.0, 40.0])
        second = job.build(**options, blade_options={"holder": 2}, holder_kerf={2: kerf.Setting(1.0)})
        self.assertEqual(self.widths(second), [51.0, 41.0])

    def test_a_skipped_path_stays_skipped_and_a_score_line_as_drawn(self):
        art = self.art(box(30, 30, 80, 80), box(110, 30, 150, 70), box(30, 100, 60, 130, kerf=False))
        built = job.build(imported=art, registration=False, skip=(0,), holder_kerf={1: kerf.Setting(1.0)})
        self.assertEqual(built.skip, (0,))
        self.assertEqual(self.widths(built), [41.0, 30.0])

    def test_a_hole_keeps_moving_in_when_its_outline_is_left_out_of_a_layer_job(self):
        art = self.art(box(30, 30, 130, 130, layer=("A",), shape=4), box(60, 60, 100, 100, layer=("A",), shape=4))
        options = dict(imported=art, send_mode="layer", assignments=(actions.Assignment("A", holder=1),),
                       registration=False, cutter="Silhouette Cameo 4", holder_kerf={1: kerf.Setting(1.0)})
        self.assertEqual(self.widths(job.build(**options)), [101.0, 39.0])
        self.assertEqual(self.widths(job.build(**options, skip=(0,))), [39.0])

    def test_the_generated_card_layout_is_not_compensated_and_the_job_says_so(self):
        plain = job.build(registration=False)
        built = job.build(registration=False, holder_kerf={1: kerf.Setting(0.5)})
        self.assertEqual(built.stream, plain.stream)
        self.assertTrue(any("not applied to the card layout" in w for w in built.warnings), built.warnings)
        self.assertFalse(any("Kerf" in w for w in plain.warnings))
        # No kerf to apply, nothing to say.
        quiet = job.build(registration=False, holder_kerf={1: kerf.Setting(note="its blade is not known")})
        self.assertFalse(any("erf" in w or "not known" in w for w in quiet.warnings), quiet.warnings)

    def test_a_published_card_layout_is_not_compensated_either(self):
        from cutline import layout_presets
        published = [preset for preset in layout_presets.available().values() if hasattr(preset, "artwork")]
        self.assertTrue(published)
        for preset in published:
            art = preset.artwork()
            moved, _origins, objects = kerf.compensate_paths(art.paths, kerf.Setting(1.0))
            self.assertEqual((moved, objects), (art.paths, 0), preset.name)

    def test_a_holder_whose_blade_is_not_known_is_named_when_it_cuts(self):
        art = self.art(box(30, 30, 80, 80))
        note = "No kerf on Tool Holder 1: its blade is not known."
        built = job.build(imported=art, registration=False,
                          holder_kerf={1: kerf.Setting(note=note), 2: kerf.Setting(note="about holder 2")})
        self.assertEqual([w for w in built.warnings if "Tool Holder" in w or "holder 2" in w], [note])
        self.assertEqual(self.widths(built), [50.0])


if __name__ == "__main__":
    unittest.main()
