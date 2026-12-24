"""Placed images read from .studio3 documents.

The studio5-images fixtures were saved by Silhouette Studio 5.0.556.1 (2026-12-10) on a Letter landscape page:
placed.png merged, moved to X 1 in, Y 2 in and resized to 3 in wide (Studio scales about the center, ending at
X -0.167 in, Y 1.417 in, 3 x 1.5 in); then a rectangle drawn beside it; then the image flipped horizontally.
"""

import dataclasses
import pathlib
import struct
import tempfile
import unittest

from cutline import editor_model as em, importer, job, studio3_document, studio3_paths
from cutline.studio3 import Studio3Error

SAVES = pathlib.Path(__file__).parent / "fixtures" / "studio3" / "studio5-images"
MOVED = SAVES / "image-resized-and-moved.studio3"


class TestReading(unittest.TestCase):
    def test_the_image_table_holds_the_original_file(self):
        image, = studio3_paths.load_images(MOVED.read_bytes())
        self.assertEqual(image.name, "pic.png")   # the name it was merged under
        self.assertEqual(image.data, (SAVES / "placed.png").read_bytes())

    def test_the_matrix_places_the_image_as_studio_showed_it(self):
        image, = studio3_paths.load_images(MOVED.read_bytes())
        a, b, tx, c, d, ty = image.matrix
        self.assertAlmostEqual(tx - a, -0.167 * 25.4, places=1)
        self.assertAlmostEqual(ty - d, 1.417 * 25.4, places=1)
        self.assertAlmostEqual(2 * a, 3 * 25.4, places=2)
        self.assertAlmostEqual(2 * d, 1.5 * 25.4, places=2)

    def test_an_image_frame_is_never_a_cut_line(self):
        art = importer.load(SAVES / "image-and-rectangle.studio3")
        self.assertEqual([path.label for path in art.paths], ["Rectangle|#ff0000"])
        self.assertEqual(len(art.images), 1)


class TestDesign(unittest.TestCase):
    def test_images_open_as_placed_images_behind_the_shapes(self):
        shapes, _notes = em.editable_import(importer.load(SAVES / "image-and-rectangle.studio3"))
        self.assertEqual([shape.kind for shape in shapes], ["Sticker", "Path"])
        image = shapes[0]
        self.assertEqual((round(image.x, 2), round(image.y, 2), round(image.width, 2), round(image.height, 2)),
                         (-4.23, 35.98, 76.2, 38.1))
        self.assertEqual((image.flip_x, image.flip_y), (False, False))
        self.assertEqual(image.sticker.image().size, (200, 100))

    def test_a_flipped_image_stays_flipped(self):
        shapes, _ = em.editable_import(importer.load(SAVES / "image-flipped-and-rectangle.studio3"))
        self.assertEqual((shapes[0].kind, shapes[0].flip_x, shapes[0].flip_y), ("Sticker", True, False))

    def test_a_turned_image_keeps_its_turn(self):
        # Rotated 45 degrees clockwise by Object > Rotate in Studio, then saved.
        shapes, _ = em.editable_import(importer.load(SAVES / "image-rotated-45.studio3"))
        image = shapes[0]
        self.assertEqual((image.kind, round(image.rotation, 3), image.flip_x), ("Sticker", 45.0, False))
        self.assertEqual((round(image.width, 2), round(image.height, 2)), (76.2, 38.1))
        a, b, tx, c, d, ty = importer.load(SAVES / "image-rotated-45.studio3").images[0].matrix
        orient = image.orienter()
        for u, v in ((1, 0), (0, 1), (-1, -1)):
            local = (image.x + image.width / 2 + u * image.width / 2, image.y + image.height / 2 + v * image.height / 2)
            want = (a * u + b * v + tx, c * u + d * v + ty)
            self.assertTrue(all(abs(p - q) < 1e-3 for p, q in zip(orient(*local), want)))

    def test_a_slanted_image_is_left_out_with_a_note(self):
        data = bytearray(MOVED.read_bytes())
        image, = studio3_paths.load_images(bytes(data))
        start = bytes(data).find(struct.pack("<9f", *image.matrix, 0.0, 0.0, 1.0))
        self.assertGreater(start, 0)
        a, _b, tx, _c, d, ty = image.matrix
        data[start:start + 36] = struct.pack("<9f", a, d * 0.5, tx, 0.0, d, ty, 0, 0, 1)
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "rotated.studio3")
            path.write_bytes(bytes(data))
            shapes, notes = em.editable_import(importer.load(path))
        self.assertEqual(shapes, ())
        self.assertIn("slanted image", notes)


def image_record(data):
    """The bytes of the record that places the image: the one whose properties name the image table's key."""
    at = data.index(b"rounded\x05")
    for start in range(at, 0, -1):
        if data[start:start + 1] == b"\x01" and data[start + 5:start + 7] == b"\x00\x01":
            end = start + 1 + struct.unpack_from("<I", data, start + 1)[0]
            if at < end < at + 2000 and b"Polygon" in data[start:end]:
                return data[start:end]
    raise AssertionError("no image record")


class TestWriting(unittest.TestCase):
    def test_the_record_matches_studios_own(self):
        template = studio3_document._Template()
        for name in ("image-resized-and-moved", "image-and-rectangle", "image-flipped-and-rectangle",
                     "image-rotated-45"):
            with self.subTest(name=name):
                data = (SAVES / f"{name}.studio3").read_bytes()
                want = bytearray(image_record(data))
                image, = studio3_paths.load_images(data)
                got = bytearray(template.image_record(image, (200, 100), b"pic.png_3879737812", 1))
                self.assertEqual(len(got), len(want))
                path = want.index(b"\x01\x39\x00\x00\x00\x00\x00\x00\x00\x31")   # the frame on the page
                floats = path + 18
                for k in range(8):   # Studio's own sums differ in the last bit
                    at = floats + 10 * (k // 2) + 4 * (k % 2)
                    self.assertAlmostEqual(*(struct.unpack_from("<f", r, at)[0] for r in (got, want)), delta=1e-4)
                    got[at:at + 4] = want[at:at + 4]
                got[path - 5] = want[path - 5]                     # 01 or 02, by the page last used
                serial, ident = path + 58, want.index(b"Polygon") + 15
                got[serial:serial + 9] = want[serial:serial + 9]
                got[ident:ident + 32] = want[ident:ident + 32]
                self.assertEqual(got, want)

    def test_the_table_entry_matches_studios_own_but_for_its_names(self):
        data = MOVED.read_bytes()
        png = (SAVES / "placed.png").read_bytes()
        studio = studio3_document._sections(bytearray(data))[1]
        ours = studio3_document._image_table([(b"pic.png_3879737812", (200, 100), png)])
        want = studio.replace(struct.pack("<Q", 7) + b"pic.png" + struct.pack("<Q", 200),
                              struct.pack("<Q", 7) + b"unknown" + struct.pack("<Q", 200))
        self.assertEqual(ours, want)

    def test_an_image_changes_nothing_studio_derives_for_cutting(self):
        square = studio3_paths.Outline("Rectangle", True, tuple(
            studio3_paths.Vertex(p, None, None) for p in ((20, 20), (50, 20), (50, 50), (20, 50))))
        image = studio3_paths.PlacedImage("a", (SAVES / "placed.png").read_bytes(), (30, 0, 100, 0, 15, 100))
        both, alone = (studio3_document._sections(bytearray(studio3_document.write_document(shapes)))
                       for shapes in ([(square,), image], [(square,)]))
        self.assertEqual(both[4:7], alone[4:7])

    def test_a_bad_image_is_refused(self):
        png = (SAVES / "placed.png").read_bytes()
        for data, matrix in ((b"\xff\xd8\xff\xe0" + bytes(60), (1, 0, 0, 0, 1, 0)), (png, (1, 0, 0, 0, 0, 0)),
                             (png, (float("nan"), 0, 0, 0, 1, 0)), (png, (1, 0, 0))):
            with self.subTest(matrix=matrix), self.assertRaises(Studio3Error):
                studio3_document.write_document([studio3_paths.PlacedImage("a", data, matrix)])


class TestSend(unittest.TestCase):
    def test_a_document_of_images_alone_has_nothing_to_cut(self):
        blocked = job.build(imported=importer.load(MOVED), sheet="letter", portrait=False,
                            use_document_page=True, registration=False).blocked
        self.assertIn("This file has no cut lines. Its images print but are not cut.", blocked)


class TestDamagedDocuments(unittest.TestCase):
    def test_a_short_document_without_a_section_table_is_refused(self):
        def block(content):
            return b"\x01" + struct.pack("<I", len(content) + 4) + content

        page = bytes(0x29) + struct.pack("<ff", 200, 200)
        for magic in (b"silhouette04;", b"silhouette05;"):
            data = magic + block(block(b"") + block(page))
            with self.subTest(magic=magic):
                self.assertEqual(studio3_paths.load_images(data), ())
                with self.assertRaisesRegex(importer.ImportError_, "No supported vector outlines"):
                    importer.load_studio3("short.studio", data=data)

    def test_an_image_outside_the_editable_range_is_refused(self):
        image, = studio3_paths.load_images(MOVED.read_bytes())
        a, b, tx, c, d, ty = image.matrix
        (shape,), skipped = em.image_shapes((image,))
        self.assertEqual((shape.kind, skipped), ("Sticker", 0))
        for matrix in ((a, b, 5000, c, d, ty), (a / 1000, b, tx, c, d / 1000, ty)):
            with self.subTest(matrix=matrix), self.assertRaisesRegex(ValueError, "outside the design workspace"):
                em.image_shapes((dataclasses.replace(image, matrix=matrix),))

    def test_a_long_image_name_still_opens_after_saving(self):
        image, = studio3_paths.load_images(MOVED.read_bytes())
        shapes, _ = em.image_shapes((dataclasses.replace(image, name="n" * 300),))
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "design.json"
            em.save_project(path, em.Project(200, 200, shapes))
            self.assertEqual(em.load_project(path).shapes, shapes)


if __name__ == "__main__":
    unittest.main()
