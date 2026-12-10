"""Kerf compensation, StencilCraft's way.

StencilCraft defines it in crates/kerf (commit 274cccb8572be54529b23f58beaa56059e720b23):
each closed contour of a cut shape moves by half the kerf, outward when solid and
inward when it is a hole, corners mitred (bevelled past the corner limit), rounded
or bevelled. The expected outlines are StencilCraft's own: its nightly command-line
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

from cutline import cli, editor_model, importer, kerf, stencilcraft, verify
from cutline.importer import parse_path_d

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

    def test_a_hole_s_corner_past_the_limit_is_bevelled_as_a_solid_s_is(self):
        # Moving a hole in opens its reflex corners: a star-shaped hole's inner corners (miter
        # 1.32 times the offset) and a thin tooth of material pointing into a square hole.
        # Past the corner limit the corner is bevelled, the same outline as bevel joins draw;
        # within the limit it keeps its whole miter. No oracle covers a hole's reflex corner:
        # this is the rule StencilCraft's kerf documents (see the module docstring), not its output.
        star = [(40 * (1 if k % 2 == 0 else 0.3) * math.cos(math.pi / 2 + k * math.pi / 5),
                 40 * (1 if k % 2 == 0 else 0.3) * math.sin(math.pi / 2 + k * math.pi / 5)) for k in range(10)]
        tooth = [(-20, -20), (20, -20), (20, 20), (-20, 20), (-20, 0.8), (5, 0), (-20, -0.8)]
        frame = self.square(-100, -100, 200)
        for name, ring, past, within in (("star", star, 1.2, 1.5), ("tooth", tooth, 4, 100)):
            def hole(join, limit):
                return kerf.compensate([(frame, True), (ring, True)], 2.0, join, limit)[1][0]
            with self.subTest(name):
                bevelled, bevel = hole("miter", past), hole("bevel", 4)
                self.assertEqual(len(bevelled), len(bevel))
                self.assertLessEqual(to_outline(bevelled, bevel), 1e-9)
                self.assertLessEqual(to_outline(bevel, bevelled), 1e-9)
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
        off = importer.load(self.frame(apply_to_exports=False))
        self.assertEqual(off.paths[0].points, ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)))
        self.assertTrue(any("kerf of 0.2 mm is not applied" in w for w in off.warnings), off.warnings)
        asked = importer.load(self.frame(apply_to_exports=False), kerf=(0.4, "miter", 4.0))
        self.assertEqual(asked.paths[0].points, ((-0.2, -0.2), (100.2, -0.2), (100.2, 100.2), (-0.2, 100.2)))
        self.assertTrue(any("Kerf compensation applied (as asked): 0.4 mm" in w for w in asked.warnings))
        with self.assertRaises(importer.ImportError_):
            importer.load(FIXTURES / "starter.stencilcraft".replace("stencilcraft", "svg"), kerf=(0.4, "miter", 4.0))

    def test_only_plain_cut_passes_are_compensated(self):
        doc = json.loads(self.frame().read_text())
        doc["operations"][0]["kind"] = "kiss-cut"
        target = self.folder / "kiss.stencilcraft"
        target.write_text(json.dumps(doc))
        drawing = importer.load(target)
        self.assertEqual(drawing.paths[0].points, ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)))

    def test_a_design_with_a_kerf_that_applies_is_compensated_when_sent_and_says_so(self):
        shape = editor_model.Shape("Rectangle", 10, 10, 40, 30)
        project = editor_model.Project(100, 100, (shape,), kerf=editor_model.Kerf(0.5, True))
        drawing = project.artwork()
        xs = [x for x, _ in drawing.paths[0].points]
        self.assertEqual((min(xs), max(xs)), (9.75, 50.25))
        self.assertTrue(any("Kerf compensation applied to 1 object(s)" in w for w in drawing.warnings))
        unapplied = editor_model.Project(100, 100, (shape,), kerf=editor_model.Kerf(0.5, False)).artwork()
        self.assertEqual(unapplied.paths, editor_model.Project(100, 100, (shape,)).artwork().paths)
        self.assertEqual(unapplied.warnings, [])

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
        self.assertIn("does not say it applies to output", said)
        code, said, widest = self.cut(moved, "--apply-kerf")
        self.assertEqual(code, 0)
        self.assertAlmostEqual(widest, 100.2, delta=0.06)
        self.assertIn("Kerf compensation applied (as asked): 0.2 mm", said)

    def test_a_bare_apply_kerf_on_a_document_with_no_kerf_is_refused_for_that(self):
        code, said, widest = self.cut(FIXTURES / "starter.stencilcraft", "--apply-kerf")
        self.assertEqual((code, widest), (1, None))
        self.assertIn("The document has no kerf width; give one, as in --apply-kerf 0.2.", said)


if __name__ == "__main__":
    unittest.main()
