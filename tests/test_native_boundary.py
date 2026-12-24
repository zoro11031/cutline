"""Hostile inputs at the native boundary.

Each case runs in a child process, so a call that aborts the process or never
returns fails one test instead of taking down the test runner. The calls go
through the ctypes bindings the modules set up, with the argument types they
declare.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from cutline import _native

_ROOT = Path(__file__).resolve().parent.parent

_PRELUDE = """
import ctypes, json, math
from ctypes import byref, c_double, c_size_t, c_uint8, c_uint32, c_void_p
from cutline import _native
results = {}
def out_buffer():
    return c_void_p(), c_size_t()
def release(lib, ptr, n):
    if ptr.value:
        lib.cutline_core_free_buffer(ptr, n.value)
"""


def _run(code: str, timeout: float = 60.0) -> dict:
    """Run `code` in a child interpreter and return the `results` dict it builds."""
    script = _PRELUDE + textwrap.dedent(code) + "\nprint(json.dumps(results))\n"
    # These cases test the library itself, so the verify fallback switch does not apply.
    env = {key: value for key, value in os.environ.items() if key != "CUTLINE_DISABLE_NATIVE"}
    proc = subprocess.run(
        [sys.executable, "-c", script], cwd=_ROOT, capture_output=True, text=True,
        timeout=timeout, env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"child process exited with {proc.returncode}\n{proc.stderr[-2000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


class TestNativeBoundary(unittest.TestCase):
    def test_geometry(self):
        r = _run("""
            from cutline import geometry
            lib = geometry._native_geometry()
            D = c_double
            pts = (D * 8)(0, 0, 1, 0, 1, 1, 0, 1)
            nan = float("nan")
            rects = (D * 8)()
            counts = (c_uint32 * 2)(2, 3)
            results["batch_mismatch"] = lib.cutline_geom_batch_bounds(pts, 4, counts, 2, rects)
            counts = (c_uint32 * 2)(0xFFFFFFFF, 0xFFFFFFFF)
            results["batch_huge"] = lib.cutline_geom_batch_bounds(pts, 4, counts, 2, rects)
            results["batch_null"] = lib.cutline_geom_batch_bounds(None, 0, counts, 2, rects)
            results["bounds_overflow"] = lib.cutline_geom_bounds(pts, 2**64 - 1, rects)
            out = (c_uint8 * 2)()
            q = (D * 4)(nan, nan, float("inf"), 0.5)
            results["pip_nan"] = lib.cutline_geom_points_in_polygon(q, 2, pts, 4, out)
            results["pip_null_out"] = lib.cutline_geom_points_in_polygon(q, 2, pts, 4, None)
            results["pip_one_nan"] = lib.cutline_geom_point_in_polygon(nan, nan, pts, 4)
            idx = (c_uint32 * 4)()
            results["simplify_nan"] = lib.cutline_geom_simplify_polyline(pts, 4, nan, 1, idx, 4)
            results["simplify_short_out"] = lib.cutline_geom_simplify_polyline(pts, 4, 0.1, 0, idx, 3)
            results["distance_null"] = math.isnan(
                lib.cutline_geom_point_to_polyline_distance(0.0, 0.0, None, 3, 0))
        """)
        self.assertEqual(r, {
            "batch_mismatch": 0, "batch_huge": 0, "batch_null": 0, "bounds_overflow": 0,
            "pip_nan": 1, "pip_null_out": 0, "pip_one_nan": 0, "simplify_nan": 2,
            "simplify_short_out": 0, "distance_null": True,
        })

    def test_toolpath(self):
        r = _run("""
            from cutline import toolpath
            order_fn, depths_fn = toolpath._native_functions()
            coords = (c_double * 6)(0, 0, 10, 0, 10, 10)
            offsets = (c_uint32 * 3)(0, 2, 5)
            closed = (c_uint8 * 2)(1, 1)
            out = (c_uint32 * 2)()
            results["past_coords"] = depths_fn(coords, 6, offsets, closed, 2, out)
            offsets = (c_uint32 * 3)(0, 1, 3)
            results["count_wraps"] = depths_fn(coords, 6, offsets, closed, 2**64 - 1, out)
            results["bad_mode"] = order_fn(coords, 6, offsets, closed, 2, 99, 0, 0.0, 0.0, out)
            results["nan_start"] = order_fn(coords, 6, offsets, closed, 2, 1, 1, float("nan"), 0.0, out)
            coords[2] = float("inf")
            results["inf_coord"] = order_fn(coords, 6, offsets, closed, 2, 1, 1, 0.0, 0.0, out)
        """)
        self.assertEqual(r, {"past_coords": 3, "count_wraps": 3, "bad_mode": 2,
                             "nan_start": 4, "inf_coord": 4})

    def test_nest(self):
        r = _run("""
            from cutline import transforms, editor_model as model
            lib = transforms._native_nest()
            coords = (c_double * 8)(0, 0, 10, 0, 10, 10, 0, 10)
            offsets = (c_uint32 * 2)(0, 4)
            placed, angles, rects = (c_uint8 * 1)(), (c_double * 1)(), (c_double * 4)()
            def pack(n_coords, count, rotations):
                return lib.cutline_nest_pack(coords, n_coords, offsets, count, 0.0, 0.0,
                                             100.0, 100.0, 1.0, rotations, placed, angles, rects)
            results["rotations_max"] = pack(8, 1, 2**32 - 1)
            results["mismatch"] = pack(6, 1, 4)
            results["count_wraps"] = pack(8, 2**64 - 1, 4)
            shapes = (model.Shape("Rectangle", 0, 0, 10, 10),)
            try:
                transforms.nest(shapes, (0,), (0, 0, 100, 100), rotations=10**12)
                results["nest_raises"] = None
            except ValueError as exc:
                results["nest_raises"] = type(exc).__name__
        """)
        self.assertEqual(r, {"rotations_max": 4, "mismatch": 2, "count_wraps": 2,
                             "nest_raises": "ValueError"})

    def test_encode_decode_and_perforate(self):
        r = _run("""
            from cutline import graphtec, perforation, verify, template
            encode_fn, free_fn = graphtec._native_encoder()
            pts = (c_double * 4)(0, 0, 1, 1)
            lens = (c_uint32 * 2)(2, 5)
            p, n = out_buffer()
            results["encode_counts"] = encode_fn(pts, 2, lens, 2, 0.0, 0.0, byref(p), byref(n))
            results["encode_nan_origin"] = encode_fn(pts, 2, lens, 1, float("nan"), 0.0, byref(p), byref(n))
            results["encode_null"] = encode_fn(None, 2, lens, 1, 0.0, 0.0, byref(p), byref(n))
            results["encode_no_buffer"] = p.value is None
            decode_fn, _ = verify._native_decoder()
            results["decode_null"] = decode_fn(None, 4, byref(p), byref(n))
            results["decode_parse"] = decode_fn(b"M99999999999999999999,0\\x03", 24, byref(p), byref(n))
            perf_fn, _ = perforation._native_perforator()
            far = (c_double * 4)(0, 0, 1e17, 0)
            pattern = (c_double * 2)(1.0, 1.0)
            results["perforate_far"] = perf_fn(far, 2, 0, pattern, 2, byref(p), byref(n))
            tiny = (c_double * 2)(1e-300, 1e-300)
            results["perforate_tiny"] = perf_fn(pts, 2, 0, tiny, 2, byref(p), byref(n))
            path = template.CutPath(((0.0, 0.0), (1e17, 0.0)), False)
            try:
                perforation.perforate(path, (1.0, 1.0))
                results["perforate_raises"] = None
            except ValueError as exc:
                results["perforate_raises"] = type(exc).__name__
        """)
        self.assertEqual(r, {
            "encode_counts": 2, "encode_nan_origin": 2, "encode_null": 1,
            "encode_no_buffer": True, "decode_null": 1, "decode_parse": 2,
            "perforate_far": 4, "perforate_tiny": 4, "perforate_raises": "ValueError",
        })

    def test_raster(self):
        r = _run("""
            import array
            from cutline import studio3_derived as D
            lib = D._native_raster_lib()
            def coverage(coords, counts, w, h, width):
                c = array.array("d", coords)
                k = array.array("Q", counts)
                out = array.array("d", [0.0]) * (w * h)
                return lib.cutline_core_line_coverage(
                    c.buffer_info()[0], len(c), k.buffer_info()[0], len(k), w, h, width,
                    out.buffer_info()[0], w * h)
            results["far_end"] = coverage([0.0, 8.5, 1e15, 8.5], [2], 64, 64, 1.5)
            results["huge_span"] = coverage([-1e300, -1e300, 1e300, 1e300], [2], 64, 64, 1.0)
            results["huge_width"] = coverage([4, 4, 5, 5], [2], 64, 64, 1e300)
            results["counts_past_coords"] = coverage([0, 0, 1, 1], [3], 8, 8, 1.0)
            results["nan_width"] = coverage([0, 0, 1, 1], [2], 8, 8, float("nan"))
        """)
        self.assertEqual(r, {"far_end": 0, "huge_span": 0, "huge_width": 0,
                             "counts_past_coords": -1, "nan_width": -1})

    def test_sheet(self):
        r = _run("""
            from cutline import sheet
            lib = sheet._native_sheet()
            gray = bytes(64)
            def match(x0, x1, ell, thickness):
                return lib.cutline_sheet_mark_ink_matches(
                    gray, 64, 8, 8, 1, x0, 0, x1, 8, 200, 128, ell, 1, 1, thickness)
            results["wide_box"] = match(-2**31, 2**31 - 1, 0, 0.0)
            results["wide_ell"] = match(-2**31, 2**31 - 1, 1, 1.0)
            results["thick_ell"] = match(0, 8, 1, 1e300)
            results["nan_ell"] = match(0, 8, 1, float("nan"))
            p, n = out_buffer()
            results["blobs_overflow"] = lib.cutline_sheet_ink_blobs(
                gray, 64, 2**32 - 1, 2**32 - 1, 4, 0, 0, 8, 8, 0, 0, 200, 128, byref(p), byref(n))
        """)
        self.assertEqual(r, {"wide_box": -2, "wide_ell": -2, "thick_ell": -2,
                             "nan_ell": -1, "blobs_overflow": -2})

    def test_trace(self):
        r = _run("""
            import base64, io
            from PIL import Image
            from cutline import sticker_trace, sticker_assets, editor_model as model
            lib = sticker_trace._native_trace_lib()
            rgba = bytes([128]) * (6 * 5 * 4)
            def panel(threshold, smoothing):
                p, n = out_buffer()
                rc = lib.cutline_trace_panel_mask(
                    rgba, 6, 5, threshold, 1, smoothing, 1, -2**31, -2**31, 2**31 - 1, 2**31 - 1,
                    byref(p), byref(n))
                release(lib, p, n)
                return rc
            results["smoothing_huge"] = panel(128, 1e10)
            results["smoothing_nan"] = panel(128, float("nan"))
            results["threshold_min"] = panel(-2**31, 0.0)
            p, n = out_buffer()
            results["bad_source"] = lib.cutline_trace_rgba(rgba, 6, 5, 9, 128, 1, byref(p), byref(n))
            results["null_mask"] = lib.cutline_trace_outline_mask(None, 6, 5, 1, byref(p), byref(n))
            data = io.BytesIO()
            Image.new("RGBA", (6, 5), (0, 0, 0, 255)).save(data, "PNG")
            sticker = sticker_assets.Sticker(base64.b64encode(data.getvalue()).decode("ascii"), "t.png")
            shape = model.Shape("Sticker", 0.0, 0.0, 6.0, 5.0, sticker=sticker)
            try:
                sticker_trace.trace_mask(shape, smoothing=1e10)
                results["trace_mask_raises"] = None
            except ValueError as exc:
                results["trace_mask_raises"] = type(exc).__name__
        """)
        self.assertEqual(r, {"smoothing_huge": -3, "smoothing_nan": -1, "threshold_min": 0,
                             "bad_source": -1, "null_mask": -1,
                             "trace_mask_raises": "ValueError"})

    def test_pixscan(self):
        r = _run("""
            from cutline import pixscan
            lib = pixscan._native_pixscan_lib()
            gray = bytes([200]) * (16 * 9)
            dst = (c_uint8 * (16 * 9))()
            results["radius_max"] = lib.cutline_pixscan_dark_mask(gray, 16, 9, 2**32 - 1, 28, dst)
            p, n = out_buffer()
            results["detect_radius_max"] = lib.cutline_pixscan_detect_segments(
                gray, 16, 9, 2**32 - 1, 28, byref(p), byref(n))
            release(lib, p, n)
            results["zero_width"] = lib.cutline_pixscan_dark_mask(gray, 0, 9, 4, 28, dst)
            src = bytes(4 * 4 * 3)
            warped = (c_uint8 * (5 * 5 * 3))()
            for name, value in (("nan", float("nan")), ("inf", float("inf"))):
                coeffs = (c_double * 8)(*([value] * 8))
                results["warp_" + name] = lib.cutline_pixscan_warp_perspective(
                    src, 4, 4, warped, 5, 5, coeffs, 1, 255, 255, 255)
            coeffs = (c_double * 8)(1, 0, 0, 0, 1, 0, 0, 0)
            results["warp_bad_resample"] = lib.cutline_pixscan_warp_perspective(
                src, 4, 4, warped, 5, 5, coeffs, 7, 0, 0, 0)
        """)
        self.assertEqual(r, {"radius_max": 0, "detect_radius_max": 0, "zero_width": -1,
                             "warp_nan": 0, "warp_inf": 0, "warp_bad_resample": -1})

    def test_svgpath(self):
        r = _run("""
            from cutline import importer
            lib = importer._native_svgpath()
            dptr = ctypes.POINTER(c_double)
            p, n = dptr(), c_size_t()
            results["parse_nan_tolerance"] = lib.cutline_svgpath_parse(
                b"M0 0 C1 1 2 2 3 3", 17, float("nan"), byref(p), byref(n))
            results["parse_null_text"] = lib.cutline_svgpath_parse(None, 4, 0.1, byref(p), byref(n))
            pts = (c_double * 4)(0, 0, 1, 0)
            bulge = (c_double * 1)(1.0)
            results["bulge_count_overflow"] = lib.cutline_svgpath_expand_bulges(
                pts, 2**63, bulge, 1, 0, 0.1, byref(p), byref(n))
            results["bulge_inf_tolerance"] = lib.cutline_svgpath_expand_bulges(
                pts, 2, bulge, 1, 0, float("inf"), byref(p), byref(n))
        """)
        self.assertEqual(r, {"parse_nan_tolerance": 0, "parse_null_text": 0,
                             "bulge_count_overflow": 0, "bulge_inf_tolerance": 0})


@unittest.skipUnless(sys.platform.startswith("linux"), "the running-window crash is specific to Linux")
class RebuildTests(unittest.TestCase):
    def test_a_rebuild_leaves_the_library_a_running_window_has_loaded(self):
        # Writing over a mapped library clears its relocated pointers, and the
        # next call into it crashes the process. The old file must stay intact.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("tools", "cutline", "bin", "rust/cutline_core/target/release"):
                (root / name).mkdir(parents=True)
            shutil.copy(_ROOT / "tools/build-native.sh", root / "tools")
            cargo = root / "bin/cargo"
            cargo.write_text("#!/bin/sh\n")
            cargo.chmod(0o755)
            (root / "rust/cutline_core/target/release/libcutline_core.so").write_bytes(b"new")
            staged = root / "cutline/libcutline_core.so"
            staged.write_bytes(b"old")
            with staged.open("rb") as loaded:
                subprocess.run(["sh", str(root / "tools/build-native.sh")], check=True, capture_output=True,
                               env={**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}"})
                self.assertEqual(loaded.read(), b"old")
            self.assertEqual(staged.read_bytes(), b"new")
            self.assertEqual([path.name for path in staged.parent.iterdir()], [staged.name])


if __name__ == "__main__":
    unittest.main()
