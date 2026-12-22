"""Tests for legacy Silhouette Studio .studio (v2) and bare silhouette05; import."""

from __future__ import annotations

import pathlib
import struct
import tempfile
import unittest

from cutline import importer, studio3, studio3_document, studio3_paths
from cutline.studio3 import MAGIC, MAGIC_V2, Studio3Error
from cutline.studio3_paths import Outline, Vertex


def _rect_shape(x: float, y: float, w: float, h: float, *, stroke: str = "#1b7cb8", fill: str = "#23a954"):
    verts = (
        Vertex((x, y), None, None),
        Vertex((x + w, y), None, None),
        Vertex((x + w, y + h), None, None),
        Vertex((x, y + h), None, None),
    )
    return (Outline("Rectangle", True, verts, stroke=stroke, fill=fill),)


def _build_studio3(shapes=None, page=(210.0, 297.0)) -> bytes:
    if shapes is None:
        shapes = [_rect_shape(20.0, 30.0, 60.0, 40.0)]
    return studio3_document.write_document(shapes, page_mm=page)


def _section0(studio3_bytes: bytes) -> bytes:
    length = struct.unpack_from("<Q", studio3_bytes, 0x10)[0]
    return studio3_bytes[0x400:0x400 + length]


def _to_v2(studio3_bytes: bytes) -> bytes:
    sec0 = _section0(studio3_bytes)
    assert sec0.startswith(MAGIC)
    return MAGIC_V2 + sec0[len(MAGIC):]


class TestStudioV2Import(unittest.TestCase):
    def test_v2_imports_same_geometry_and_page_as_v3(self):
        v3_bytes = _build_studio3()
        v2_bytes = _to_v2(v3_bytes)

        with tempfile.TemporaryDirectory() as tmp:
            p3 = pathlib.Path(tmp) / "design.studio3"
            p2 = pathlib.Path(tmp) / "design.studio"
            p3.write_bytes(v3_bytes)
            p2.write_bytes(v2_bytes)

            imp3 = importer.load(p3)
            imp2 = importer.load(p2)

        self.assertEqual(imp2.page_size_mm, imp3.page_size_mm)
        self.assertEqual(len(imp2.paths), len(imp3.paths))
        self.assertEqual(imp2.paths[0].closed, imp3.paths[0].closed)
        self.assertEqual(imp2.paths[0].points, imp3.paths[0].points)
        self.assertEqual(imp2.paths[0].fill, imp3.paths[0].fill)
        self.assertEqual(imp2.paths[0].layer, imp3.paths[0].layer)

    def test_uppercase_studio_extension_dispatches(self):
        v2_bytes = _to_v2(_build_studio3())
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "DESIGN.STUDIO"
            path.write_bytes(v2_bytes)
            imp = importer.load(path)
        self.assertEqual(len(imp.paths), 1)
        self.assertEqual(imp.page_size_mm, (210.0, 297.0))

    def test_bare_silhouette05_body_without_section_table_loads(self):
        bare_v3 = _section0(_build_studio3())
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "bare.studio3"
            path.write_bytes(bare_v3)
            imp = importer.load(path)
        self.assertEqual(len(imp.paths), 1)
        self.assertEqual(imp.page_size_mm, (210.0, 297.0))

    def test_truncated_v2_header_refused_cleanly(self):
        with self.assertRaises(Studio3Error):
            studio3_paths.scan_shapes(MAGIC_V2 + b"\x01\x04\x00")

    def test_unrecognized_magic_refused_cleanly(self):
        with self.assertRaises(Studio3Error):
            studio3_paths.scan_shapes(b"silhouette99;\x01\x04\x00\x00\x00")

    def test_writer_magic_unchanged(self):
        self.assertEqual(studio3.MAGIC, b"silhouette05;")
        self.assertEqual(studio3.MAGIC_V2, b"silhouette04;")


if __name__ == "__main__":
    unittest.main()
