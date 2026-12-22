"""Native line coverage, thumbnail and preview against golden fixtures.

The fixtures were generated from the pure-Python rasterizer that the native core replaced, and the
native output matched it bit for bit. Coverage floats are stored with repr, so they compare exactly;
byte outputs are stored as SHA-256."""

import hashlib
import io
import json
import math
import struct
import unittest
import zlib

from PIL import Image

from cutline import studio3_derived as D
from tests.test_studio3_derived import FIXTURES, geometry

SAMPLES = ("02-square", "05-two")


GOLDEN = FIXTURES.parents[1] / "golden" / "studio3" / "raster.json"


def _many_curves_shape():
    """A 24-point wavy closed outline with curve handles, plus an open subpath with a straight run."""
    closed = []
    n = 24
    for i in range(n):
        t = 2 * math.pi * i / n
        r = 40.0 if i % 2 == 0 else 24.0
        x, y = 50 + r * math.cos(t), 50 + r * math.sin(t)
        tx, ty = -math.sin(t), math.cos(t)
        k = 0.4 * r / n * 4
        if i % 5 == 4:
            closed.append((x, y, None, None))      # a corner
        else:
            closed.append((x, y, (-k * tx, -k * ty), (k * tx, k * ty)))
    open_run = [(10.0, 90.0, None, (6.0, -2.0)), (30.0, 85.0, (-2.0, 1.0), (4.0, 3.0)),
                (55.0, 96.0, (-3.0, -2.0), None)]
    return [[(True, closed), (False, open_run)]]


def _document_shapes():
    out = []
    for name in SAMPLES:
        d = (FIXTURES / (name + ".studio3")).read_bytes()
        page, shapes = geometry(d)
        out.append((name, shapes, page))
    out.append(("many-curves", _many_curves_shape(), (100.0, 100.0)))
    return out



COVERAGE_CASES = {
    "horizontal": (20, 12, [[(2.3, 5.7), (17.9, 5.7)]]),
    "vertical": (12, 20, [[(4.25, 1.0), (4.25, 18.5)]]),
    "diagonal-down": (24, 24, [[(0.5, 0.5), (22.5, 19.25)]]),
    "diagonal-up": (24, 24, [[(1.0, 23.0), (20.5, 2.5)]]),
    "zero-length": (16, 16, [[(7.5, 7.5), (7.5, 7.5)]]),
    "partly-outside": (10, 10, [[(-6.0, 4.0), (14.0, 5.5)], [(-3.0, -3.0), (4.0, 13.0)],
                                [(9.5, -4.0), (30.0, 40.0)]]),
    "shared-pixels": (8, 8, [[(1.0, 1.0), (6.0, 1.0), (6.0, 6.0)], [(1.5, 1.0), (1.5, 6.0)], [(3.0, 3.0)]]),
}
WIDTHS = (0.75, 1.5)


GOLDEN_DATA = json.loads(GOLDEN.read_text())


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _decode_png_rgba(png):
    """Parse Cutline's uncompressed-filter RGBA PNG so zlib version changes do not break the golden check."""
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    pos = 8
    chunks = {}
    while pos < len(png):
        length = struct.unpack(">I", png[pos:pos + 4])[0]
        tag = png[pos + 4:pos + 8]
        body = png[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", png[pos + 8 + length:pos + 12 + length])[0]
        assert (zlib.crc32(tag + body) & 0xffffffff) == crc
        chunks.setdefault(tag, []).append(body)
        pos += 12 + length
    width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"][0])
    assert (width, height, bit_depth, color_type, comp, filt, interlace) == (512, 512, 8, 6, 0, 0, 0)
    assert chunks[b"pHYs"] == [struct.pack(">IIB", 2835, 2835, 1)]
    assert chunks[b"IEND"] == [b""]
    raw = zlib.decompress(b"".join(chunks[b"IDAT"]))
    stride = width * 4 + 1
    assert len(raw) == height * stride
    rows = [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]
    assert all(raw[y * stride] == 0 for y in range(height))
    return b"".join(rows)


class TestNativeRaster(unittest.TestCase):
    def test_coverage_matches_golden_floats_exactly(self):
        for name, (W, H, lines) in COVERAGE_CASES.items():
            for width in WIDTHS:
                with self.subTest(name, width=width):
                    self.assertEqual(D._coverage(W, H, lines, width), GOLDEN_DATA["coverage"][f"{name}@{width}"])

    def test_nonfinite_input_raises_value_error(self):
        lines = [[(float("nan"), 1.0), (3.0, 3.0)]]
        with self.assertRaises(ValueError):
            D._coverage(8, 8, lines, 1.5)
        with self.assertRaises(ValueError):
            D._coverage(8, 8, [[(1.0, 1.0), (3.0, 3.0)]], float("inf"))

    def test_thumbnail_and_preview_bytes_match_golden(self):
        for label, shapes, page in _document_shapes():
            with self.subTest(label):
                want = GOLDEN_DATA["documents"][label]
                self.assertEqual(_sha(D._native_thumbnail_rgba(shapes, 512, 512)), want["thumbnail_rgba_512"])
                # Compare decoded PNG pixels and headers so zlib version differences do not fail the test.
                self.assertEqual(_sha(_decode_png_rgba(D.thumbnail_png(shapes))), want["thumbnail_rgba_512"])
                self.assertEqual(_sha(D._native_thumbnail_rgba(shapes, 64, 64)), want["thumbnail_rgba_64"])
                self.assertEqual(_sha(D.preview_rgb565(shapes, page)), want["preview_rgb565"])


if __name__ == "__main__":
    unittest.main()
