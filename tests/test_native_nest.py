"""Parity and fallback tests for native Rust nesting kernel."""

from __future__ import annotations

import ctypes
import os
import unittest
from unittest import mock

from cutline import _native, editor_model as model, template, transforms


def _assert_nest_parity(test: unittest.TestCase, native_res, py_res, *, delta: float = 1e-9):
    n_out, n_placed, n_left = native_res
    p_out, p_placed, p_left = py_res
    test.assertEqual(n_placed, p_placed)
    test.assertEqual(n_left, p_left)
    test.assertEqual(len(n_out), len(p_out))
    for i, (ns, ps) in enumerate(zip(n_out, p_out)):
        with test.subTest(shape=i):
            test.assertAlmostEqual(ns.rotation, ps.rotation, delta=delta)
            nb = model.bounds((ns,))
            pb = model.bounds((ps,))
            test.assertAlmostEqual(nb.x, pb.x, delta=delta)
            test.assertAlmostEqual(nb.y, pb.y, delta=delta)
            test.assertAlmostEqual(nb.w, pb.w, delta=delta)
            test.assertAlmostEqual(nb.h, pb.h, delta=delta)


class TestNativeNestParity(unittest.TestCase):
    """Verify native Rust and pure-Python nesting agree across rotations and shapes."""

    @classmethod
    def setUpClass(cls):
        if not _native.available():
            raise unittest.SkipTest("native cutline_core library is not built")

    def test_rectangle_grid_parity_across_rotations_and_padding(self):
        shapes = (
            model.Shape("Rectangle", 200, 200, 30, 20),
            model.Shape("Rectangle", 210, 220, 12, 45),
            model.Shape("Rectangle", 220, 240, 25, 18),
            model.Shape("Rectangle", 230, 260, 18, 25),
            model.Shape("Rectangle", 240, 280, 120, 90),  # too large for area
            model.Shape("Rectangle", 250, 300, 15, 15),
        )
        area = (12.5, 18.0, 100.0, 60.0)
        for rotations in (1, 2, 4, 8):
            for padding in (0.0, 1.0, 2.5):
                with self.subTest(rotations=rotations, padding=padding):
                    native_res = transforms.nest(
                        shapes, range(len(shapes)), area, padding=padding, rotations=rotations,
                    )
                    with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
                        py_res = transforms.nest(
                            shapes, range(len(shapes)), area, padding=padding, rotations=rotations,
                        )
                    _assert_nest_parity(self, native_res, py_res)

    def test_diagonal_path_45_degree_rotation_parity(self):
        # Diagonal bar at 45 degrees: axis-aligned span is 37x37, but rotated 45 deg
        # it becomes a ~4x52 vertical strip that fits into a 12x58 slot.
        pts = ((0.0, 0.0), (1.0, 1.0), (0.94, 1.0), (0.0, 0.06))
        bar = model.Shape("Path", 150.0, 150.0, 35.0, 35.0, points=pts, closed=True)
        area = (10.0, 20.0, 12.0, 58.0)

        native_8 = transforms.nest((bar,), (0,), area, padding=1.0, rotations=8)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_8 = transforms.nest((bar,), (0,), area, padding=1.0, rotations=8)
        _assert_nest_parity(self, native_8, py_8)
        self.assertEqual(native_8[1], (0,))
        self.assertAlmostEqual(native_8[0][0].rotation, 45.0, delta=1e-9)

        native_4 = transforms.nest((bar,), (0,), area, padding=1.0, rotations=4)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_4 = transforms.nest((bar,), (0,), area, padding=1.0, rotations=4)
        _assert_nest_parity(self, native_4, py_4)
        self.assertEqual(native_4[2], (0,))

    def test_grouped_units_mixed_shapes_and_nest_selection_parity(self):
        border = model.Shape("Rectangle", 5.0, 10.0, 120.0, 80.0)
        grouped_a = model.Shape("Rectangle", 200.0, 200.0, 20.0, 10.0, group=1)
        grouped_b = model.Shape("Ellipse", 222.0, 200.0, 12.0, 12.0, group=1)
        rounded = model.Shape("Rounded rectangle", 250.0, 200.0, 16.0, 34.0, radius=3.0)
        compound = model.styled_contours(
            (template.CutPath(((280.0, 200.0), (305.0, 200.0), (305.0, 222.0), (280.0, 222.0)), closed=True),),
            model.Shape("Rectangle", 280.0, 200.0, 25.0, 22.0),
            compound=True,
        )
        shapes = (grouped_a, grouped_b, rounded, compound, border)

        native_sel = transforms.nest_selection(
            shapes, (0, 1, 2, 3, 4), "selected", (0.0, 0.0, 10.0, 10.0), padding=1.5, rotations=4,
        )
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_sel = transforms.nest_selection(
                shapes, (0, 1, 2, 3, 4), "selected", (0.0, 0.0, 10.0, 10.0), padding=1.5, rotations=4,
            )
        _assert_nest_parity(self, native_sel, py_sel)
        self.assertEqual(native_sel[1], (0, 1, 2, 3))

        native_cut = transforms.nest_selection(
            shapes[:4], (0, 1, 2, 3), "cut", (0.0, 0.0, 90.0, 90.0), padding=1.0, rotations=2,
        )
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_cut = transforms.nest_selection(
                shapes[:4], (0, 1, 2, 3), "cut", (0.0, 0.0, 90.0, 90.0), padding=1.0, rotations=2,
            )
        _assert_nest_parity(self, native_cut, py_cut)

    def test_pre_rotated_and_flipped_shapes_parity(self):
        shapes = (
            model.Shape("Rectangle", 100.0, 100.0, 30.0, 12.0, rotation=30.0, flip_x=True),
            model.Shape("Rounded rectangle", 150.0, 120.0, 24.0, 14.0, radius=2.0, rotation=15.0, flip_y=True),
            model.Shape("Ellipse", 190.0, 140.0, 28.0, 10.0, rotation=60.0),
        )
        area = (0.0, 0.0, 95.0, 75.0)
        native_res = transforms.nest(shapes, (0, 1, 2), area, padding=1.0, rotations=8)
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            py_res = transforms.nest(shapes, (0, 1, 2), area, padding=1.0, rotations=8)
        _assert_nest_parity(self, native_res, py_res)

    def test_c_abi_direct_buffer_and_error_guards(self):
        lib = transforms._native_nest()
        self.assertIsNotNone(lib)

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


class TestNestFallbackAndEdgeCases(unittest.TestCase):
    """Verify pure-Python fallback under CUTLINE_DISABLE_NATIVE=1 and edge cases."""

    def test_disable_native_env_uses_pure_python_fallback(self):
        shapes = tuple(model.Shape("Rectangle", 100 + 10 * i, 100, 20, 15) for i in range(4))
        with mock.patch.dict(os.environ, {"CUTLINE_DISABLE_NATIVE": "1"}):
            self.assertIsNone(_native.load())
            self.assertIsNone(transforms._native_nest())
            out, placed, left = transforms.nest(shapes, range(4), (0.0, 0.0, 50.0, 50.0), padding=1.0, rotations=4)
        self.assertEqual(placed, (0, 1, 2, 3))
        self.assertEqual(left, ())
        boxes = [model.bounds((out[i],)) for i in placed]
        for b in boxes:
            self.assertTrue(0 <= b.x and b.x + b.w <= 50.0 and 0 <= b.y and b.y + b.h <= 50.0)
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertFalse(a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h)

    def test_empty_selection_and_unfit_shapes(self):
        shapes = (model.Shape("Rectangle", 50.0, 60.0, 100.0, 100.0),)
        with self.assertRaisesRegex(ValueError, "Select the objects"):
            transforms.nest(shapes, (), (0.0, 0.0, 20.0, 20.0))
        out, placed, left = transforms.nest(shapes, (0,), (0.0, 0.0, 20.0, 20.0), padding=1.0, rotations=4)
        self.assertEqual(placed, ())
        self.assertEqual(left, (0,))
        self.assertEqual(out[0], shapes[0])


if __name__ == "__main__":
    unittest.main()


class TestNestReference(unittest.TestCase):
    """Placements must match those recorded before the overlap index was added."""

    @classmethod
    def setUpClass(cls):
        if not _native.available():
            raise unittest.SkipTest("native cutline_core library is not built")

    def test_placements_match_recorded_reference(self):
        import json
        from pathlib import Path

        from tests import nest_reference

        path = Path(__file__).parent / "fixtures" / "nest-reference.json"
        expected = json.loads(path.read_text())
        self.assertEqual(len(expected), len(nest_reference.CASES))
        for case, want in zip(nest_reference.CASES, expected):
            with self.subTest(case=case):
                self.assertEqual(nest_reference.run_case(case), want)
