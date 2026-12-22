"""Tests for gzip-compressed SVG (.svgz) import."""

import gzip
import pathlib
import tempfile
import unittest
from unittest import mock

from cutline import importer
from cutline.importer import ImportError_


SAMPLE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="80mm" viewBox="0 0 100 80">'
    '<rect x="10" y="10" width="50" height="30" fill="none" stroke="#ff0000"/>'
    '<path d="M 10 50 L 60 50" fill="none" stroke="#0000ff"/>'
    '</svg>'
)


class TestSvgzImport(unittest.TestCase):

    def _write_temp(self, data: bytes, suffix: str) -> pathlib.Path:
        with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False) as fh:
            fh.write(data)
            path = pathlib.Path(fh.name)
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def test_valid_svgz_matches_svg(self):
        svg_path = self._write_temp(SAMPLE_SVG.encode("utf-8"), ".svg")
        svgz_path = self._write_temp(gzip.compress(SAMPLE_SVG.encode("utf-8")), ".svgz")

        from_svg = importer.load(svg_path)
        from_svgz = importer.load(svgz_path)

        self.assertEqual(from_svgz.paths, from_svg.paths)
        self.assertEqual(from_svgz.width_mm, from_svg.width_mm)
        self.assertEqual(from_svgz.height_mm, from_svg.height_mm)
        self.assertEqual(from_svgz.page_size_mm, from_svg.page_size_mm)
        self.assertEqual(from_svgz.scale_note, from_svg.scale_note)
        self.assertEqual(from_svgz.warnings, from_svg.warnings)
        self.assertEqual(from_svgz.bounds, from_svg.bounds)

    def test_uppercase_svgz_extension_works(self):
        svg_path = self._write_temp(SAMPLE_SVG.encode("utf-8"), ".svg")
        svgz_path = self._write_temp(gzip.compress(SAMPLE_SVG.encode("utf-8")), ".SVGZ")

        from_svg = importer.load(svg_path)
        from_svgz = importer.load(svgz_path)

        self.assertEqual(from_svgz.paths, from_svg.paths)
        self.assertEqual(from_svgz.bounds, from_svg.bounds)

    def test_corrupt_gzip_is_refused(self):
        not_gzip = self._write_temp(SAMPLE_SVG.encode("utf-8"), ".svgz")
        with self.assertRaises(ImportError_) as ctx:
            importer.load(not_gzip)
        self.assertIn("SVGZ", str(ctx.exception))

        compressed = gzip.compress(SAMPLE_SVG.encode("utf-8"))
        truncated = self._write_temp(compressed[: max(1, len(compressed) // 2)], ".svgz")
        with self.assertRaises(ImportError_) as ctx:
            importer.load(truncated)
        self.assertIn("SVGZ", str(ctx.exception))

    def test_oversized_decompressed_payload_is_refused(self):
        bomb = gzip.compress(b" " * (256 * 1024))
        bomb_path = self._write_temp(bomb, ".svgz")

        with mock.patch.object(importer, "MAX_SVG_BYTES", 4096):
            with self.assertRaises(ImportError_) as ctx:
                importer.load(bomb_path)
        self.assertIn("limit", str(ctx.exception).lower())
