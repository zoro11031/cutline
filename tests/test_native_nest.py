"""Tests for the native Rust nesting kernel."""

from __future__ import annotations

import ctypes
import json
import unittest
from pathlib import Path

from cutline import editor_model as model, template, transforms

GOLDEN = Path(__file__).parent / "fixtures" / "golden" / "nest" / "cases.json"


def _rows(result):
    out, placed, left = result
    rows = []
    for shape in out:
        box = model.bounds((shape,))
        rows.append([shape.rotation, box.x, box.y, box.w, box.h])
    return {"placed": list(placed), "left_out": list(left), "shapes": rows}


def _cases():
    """Named nesting calls; GOLDEN holds their results from the Python implementation."""
    cases = {}
    grid = (
        model.Shape("Rectangle", 200, 200, 30, 20),
        model.Shape("Rectangle", 210, 220, 12, 45),
        model.Shape("Rectangle", 220, 240, 25, 18),
        model.Shape("Rectangle", 230, 260, 18, 25),
        model.Shape("Rectangle", 240, 280, 120, 90),  # too large for area
        model.Shape("Rectangle", 250, 300, 15, 15),
    )
    for rotations in (1, 4, 8):
        for padding in (0.0, 2.5):
            cases[f"grid-r{rotations}-p{padding}"] = lambda r=rotations, p=padding: transforms.nest(
                grid, range(len(grid)), (12.5, 18.0, 100.0, 60.0), padding=p, rotations=r)

    # A diagonal bar spans 37x37 axis-aligned but fits a 12x58 slot at 45 degrees.
    bar = model.Shape("Path", 150.0, 150.0, 35.0, 35.0,
                      points=((0.0, 0.0), (1.0, 1.0), (0.94, 1.0), (0.0, 0.06)), closed=True)
    for rotations in (4, 8):
        cases[f"diagonal-r{rotations}"] = lambda r=rotations: transforms.nest(
            (bar,), (0,), (10.0, 20.0, 12.0, 58.0), padding=1.0, rotations=r)

    border = model.Shape("Rectangle", 5.0, 10.0, 120.0, 80.0)
    mixed = (
        model.Shape("Rectangle", 200.0, 200.0, 20.0, 10.0, group=1),
        model.Shape("Ellipse", 222.0, 200.0, 12.0, 12.0, group=1),
        model.Shape("Rounded rectangle", 250.0, 200.0, 16.0, 34.0, radius=3.0),
        model.styled_contours(
            (template.CutPath(((280.0, 200.0), (305.0, 200.0), (305.0, 222.0), (280.0, 222.0)), closed=True),),
            model.Shape("Rectangle", 280.0, 200.0, 25.0, 22.0),
            compound=True,
        ),
        border,
    )
    cases["selection"] = lambda: transforms.nest_selection(
        mixed, (0, 1, 2, 3, 4), "selected", (0.0, 0.0, 10.0, 10.0), padding=1.5, rotations=4)
    cases["cut"] = lambda: transforms.nest_selection(
        mixed[:4], (0, 1, 2, 3), "cut", (0.0, 0.0, 90.0, 90.0), padding=1.0, rotations=2)

    turned = (
        model.Shape("Rectangle", 100.0, 100.0, 30.0, 12.0, rotation=30.0, flip_x=True),
        model.Shape("Rounded rectangle", 150.0, 120.0, 24.0, 14.0, radius=2.0, rotation=15.0, flip_y=True),
        model.Shape("Ellipse", 190.0, 140.0, 28.0, 10.0, rotation=60.0),
    )
    cases["pre-rotated"] = lambda: transforms.nest(
        turned, (0, 1, 2), (0.0, 0.0, 95.0, 75.0), padding=1.0, rotations=8)
    return cases


class TestNativeNest(unittest.TestCase):
    def test_results_match_recorded_python_results(self):
        # The golden file was produced by the Python implementation before it
        # was removed. Rotations, positions and sizes agree to 1e-9.
        want = json.loads(GOLDEN.read_text())
        cases = _cases()
        self.assertEqual(sorted(cases), sorted(want))
        for name, run in cases.items():
            with self.subTest(case=name):
                got = _rows(run())
                self.assertEqual(got["placed"], want[name]["placed"])
                self.assertEqual(got["left_out"], want[name]["left_out"])
                self.assertEqual(len(got["shapes"]), len(want[name]["shapes"]))
                for g, w in zip(got["shapes"], want[name]["shapes"]):
                    for gv, wv in zip(g, w):
                        self.assertAlmostEqual(gv, wv, delta=1e-9)

    def test_diagonal_bar_rotates_to_fit(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        bar = model.Shape("Path", 150.0, 150.0, 35.0, 35.0,
                          points=((0.0, 0.0), (1.0, 1.0), (0.94, 1.0), (0.0, 0.06)), closed=True)
        area = (10.0, 20.0, 12.0, 58.0)
        fits = transforms.nest((bar,), (0,), area, padding=1.0, rotations=8)
        self.assertEqual(fits[1], (0,))
        self.assertAlmostEqual(fits[0][0].rotation, 45.0, delta=1e-9)
        self.assertEqual(transforms.nest((bar,), (0,), area, padding=1.0, rotations=4)[2], (0,))

    def test_c_abi_direct_buffer_and_error_guards(self):
        lib = transforms._native_nest()

        coords = (ctypes.c_double * 8)(10.0, 20.0, 30.0, 20.0, 30.0, 30.0, 10.0, 30.0)
        offsets = (ctypes.c_uint32 * 2)(0, 4)
        out_placed = (ctypes.c_uint8 * 1)()
        out_angles = (ctypes.c_double * 1)()
        out_rects = (ctypes.c_double * 4)()

        status = lib.cutline_nest_pack(
            coords, 8, offsets, 1, 0.0, 0.0, 50.0, 50.0, 2.0, 4,
            out_placed, out_angles, out_rects,
        )
        self.assertEqual(status, 0)
        self.assertEqual(out_placed[0], 1)
        self.assertEqual(out_angles[0], 0.0)
        # best_x = 0.0, best_y = 0.0; dx = 0 + 1 - 10 = -9.0; dy = 0 + 1 - 20 = -19.0.
        self.assertAlmostEqual(out_rects[0], 0.0, delta=1e-12)
        self.assertAlmostEqual(out_rects[1], 0.0, delta=1e-12)
        self.assertAlmostEqual(out_rects[2], -9.0, delta=1e-12)
        self.assertAlmostEqual(out_rects[3], -19.0, delta=1e-12)

        # Empty unit count succeeds immediately.
        self.assertEqual(
            lib.cutline_nest_pack(
                None, 0, None, 0, 0.0, 0.0, 10.0, 10.0, 0.0, 1, None, None, None,
            ),
            0,
        )
        # Null pointer with unit_count > 0 returns STATUS_NULL_PTR (1).
        self.assertEqual(
            lib.cutline_nest_pack(
                None, 0, offsets, 1, 0.0, 0.0, 10.0, 10.0, 0.0, 1,
                out_placed, out_angles, out_rects,
            ),
            1,
        )
        # Non-increasing offsets returns STATUS_INVALID_OFFSETS (2).
        bad_offsets = (ctypes.c_uint32 * 2)(0, 0)
        self.assertEqual(
            lib.cutline_nest_pack(
                coords, 8, bad_offsets, 1, 0.0, 0.0, 10.0, 10.0, 0.0, 1,
                out_placed, out_angles, out_rects,
            ),
            2,
        )
        # Non-finite area returns STATUS_NON_FINITE (3).
        self.assertEqual(
            lib.cutline_nest_pack(
                coords, 8, offsets, 1, 0.0, 0.0, float("nan"), 10.0, 0.0, 1,
                out_placed, out_angles, out_rects,
            ),
            3,
        )


class TestNestEdgeCases(unittest.TestCase):
    def test_empty_selection_and_unfit_shapes(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        shapes = (model.Shape("Rectangle", 50.0, 60.0, 100.0, 100.0),)
        with self.assertRaisesRegex(ValueError, "Select the objects"):
            transforms.nest(shapes, (), (0.0, 0.0, 20.0, 20.0))
        out, placed, left = transforms.nest(shapes, (0,), (0.0, 0.0, 20.0, 20.0), padding=1.0, rotations=4)
        self.assertEqual(placed, ())
        self.assertEqual(left, (0,))
        self.assertEqual(out[0], shapes[0])


class TestNestReference(unittest.TestCase):
    """Placements must match those recorded before the overlap index was added."""

    def test_placements_match_recorded_reference(self):
        from tests import nest_reference

        path = Path(__file__).parent / "fixtures" / "nest-reference.json"
        expected = json.loads(path.read_text())
        self.assertEqual(len(expected), len(nest_reference.CASES))
        for case, want in zip(nest_reference.CASES, expected):
            with self.subTest(case=case):
                self.assertEqual(nest_reference.run_case(case), want)


if __name__ == "__main__":
    unittest.main()
