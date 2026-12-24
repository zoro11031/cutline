"""Tests for the offline design library."""

import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from cutline import editor_model as model, library, sticker_assets


class TestLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_save_and_list_entries(self):
        rect = model.Shape("Rectangle", 20, 20, 40, 30, stroke="#ff0000", layer="Crease")
        circle = model.Shape("Ellipse", 70, 20, 30, 30, action="Score")
        project = model.Project(279.4, 215.9, (rect, circle), guides=(("h", 50.0),))

        path = library.save_to_library("Card Box", project, category="Boxes", tags=["gift", "template"], directory=self.folder)
        self.assertTrue(path.is_file())

        entries = library.list_entries(self.folder)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.name, "Card Box")
        self.assertEqual(entry.category, "Boxes")
        self.assertIn("gift", entry.tags)
        self.assertEqual(entry.shapes_count, 2)
        self.assertEqual(entry.width, 279.4)
        self.assertEqual(entry.height, 215.9)

    def test_search_and_category_filter(self):
        s1 = model.Shape("Rectangle", 10, 10, 20, 20)
        library.save_to_library("Hexagon Sticker", (s1,), category="Stickers", tags=["star", "vinyl"], directory=self.folder)
        library.save_to_library("Greeting Card", (s1,), category="Cards", tags=["envelope", "holiday"], directory=self.folder)
        library.save_to_library("Gift Tag", (s1,), category="Tags", tags=["holiday", "ribbon"], directory=self.folder)

        all_entries = library.list_entries(self.folder)
        self.assertEqual(len(all_entries), 3)

        cards = library.list_entries(self.folder, category="Cards")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].name, "Greeting Card")

        holiday = library.list_entries(self.folder, query="holiday")
        self.assertEqual(len(holiday), 2)
        holiday_names = {e.name for e in holiday}
        self.assertEqual(holiday_names, {"Greeting Card", "Gift Tag"})

        vinyl = library.list_entries(self.folder, query="vinyl")
        self.assertEqual(len(vinyl), 1)
        self.assertEqual(vinyl[0].name, "Hexagon Sticker")

    def test_load_and_roundtrip(self):
        rect = model.Shape("Rectangle", 30, 30, 50, 40, layer="Outline")
        project = model.Project(210.0, 297.0, (rect,), guides=(("v", 105.0),))
        library.save_to_library("A4 Frame", project, directory=self.folder)

        loaded = library.load_entry("A4 Frame", self.folder)
        self.assertEqual(loaded.width, 210.0)
        self.assertEqual(loaded.height, 297.0)
        self.assertEqual(len(loaded.shapes), 1)
        self.assertEqual(loaded.shapes[0].layer, "Outline")
        self.assertEqual(loaded.guides, (("v", 105.0),))

    def test_a_saved_entry_matches_the_editor_serializer_exactly(self):
        import json

        rect = model.Shape("Rectangle", 30, 30, 50, 40, layer="Outline")
        project = model.Project(210.0, 297.0, (rect,), guides=(("v", 105.0),))
        path = library.save_to_library("A4 Frame", project, directory=self.folder)
        stored = json.loads(path.read_text(encoding="utf-8"))
        document = json.loads(json.dumps(model.project_document(project)))
        self.assertEqual({key: stored[key] for key in document}, document)
        self.assertEqual(stored["version"], 5)

        plain = model.Project(210.0, 297.0, (model.Shape("Rectangle", 10, 10, 20, 20),))
        plain_path = library.save_to_library("Plain", plain, directory=self.folder)
        self.assertEqual(json.loads(plain_path.read_text(encoding="utf-8"))["version"], 2)
        self.assertEqual(library.load_entry("Plain", self.folder), plain)

    def test_recycle_bin_keeps_deleted_designs_until_emptied(self):
        project = model.Project(100, 100, (model.Shape("Rectangle", 10, 10, 20, 20),))
        path = library.save_to_library("Tag", project, directory=self.folder)
        recycled = library.recycle_entry(path, self.folder)
        self.assertEqual(library.list_entries(self.folder), [])
        self.assertEqual([e.name for e in library.recycled_entries(self.folder)], ["Tag"])
        restored = library.restore_entry(recycled, self.folder)
        self.assertEqual([e.name for e in library.list_entries(self.folder)], ["Tag"])
        library.recycle_entry(restored, self.folder)
        self.assertEqual(library.empty_recycle_bin(self.folder), 1)
        self.assertEqual(library.recycled_entries(self.folder), [])
        with self.assertRaisesRegex(ValueError, "in the library"):
            library.recycle_entry(Path("/etc/passwd"), self.folder)

    def test_emptying_the_bin_deletes_what_it_can_and_names_the_rest(self):
        from unittest import mock
        for name in ("One", "Two"):
            path = library.save_to_library(name, (model.Shape("Rectangle"),), directory=self.folder)
            library.recycle_entry(path, self.folder)
        real_unlink = Path.unlink

        def unlink(path, *args, **kwargs):
            if "one" in path.name:
                raise PermissionError(13, "Permission denied")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", unlink), self.assertRaisesRegex(OSError, "Could not delete 1 design: one"):
            library.empty_recycle_bin(self.folder)
        left = list((self.folder / library.RECYCLE_BIN).glob("*.json"))
        self.assertEqual(len(left), 1)

    def test_delete_entry(self):
        s = model.Shape("Line", 10, 10, 50, 50)
        library.save_to_library("To Delete", (s,), directory=self.folder)
        self.assertEqual(len(library.list_entries(self.folder)), 1)

        success = library.delete_entry("To Delete", self.folder)
        self.assertTrue(success)
        self.assertEqual(len(library.list_entries(self.folder)), 0)

        # Deleting nonexistent returns False
        self.assertFalse(library.delete_entry("Nonexistent", self.folder))

    def test_export_and_import_archive(self):
        s1 = model.Shape("Rectangle", 10, 10, 30, 30)
        s2 = model.Shape("Ellipse", 50, 50, 20, 20)
        library.save_to_library("Design One", (s1,), directory=self.folder)
        library.save_to_library("Design Two", (s2,), directory=self.folder)

        zip_target = self.folder / "export.zip"
        library.export_library(zip_target, self.folder)
        self.assertTrue(zip_target.is_file())

        with tempfile.TemporaryDirectory() as dest_folder:
            dest = Path(dest_folder)
            count = library.import_library(zip_target, dest)
            self.assertEqual(count, 2)
            imported_entries = library.list_entries(dest)
            self.assertEqual(len(imported_entries), 2)
            imported_names = {e.name for e in imported_entries}
            self.assertEqual(imported_names, {"Design One", "Design Two"})

    def test_import_keeps_a_local_design_with_the_same_file_name(self):
        path = library.save_to_library("Design One", (model.Shape("Rectangle", 10, 10, 30, 30),),
                                       directory=self.folder)
        zip_target = self.folder / "export.zip"
        library.export_library(zip_target, self.folder)
        local = json.loads(path.read_text())
        local["name"] = "Edited Here"
        path.write_text(json.dumps(local))
        self.assertEqual(library.import_library(zip_target, self.folder), 1)
        self.assertEqual({e.name for e in library.list_entries(self.folder)}, {"Design One", "Edited Here"})
        self.assertEqual(library.import_library(zip_target, self.folder), 0, "an identical copy is not added twice")
        self.assertEqual(len(library.list_entries(self.folder)), 2)

    def test_a_malformed_entry_does_not_hide_the_others(self):
        library.save_to_library("Kept", (model.Shape("Rectangle"),), directory=self.folder)
        for page in ("[]", "{}", "[1]"):
            (self.folder / f"bad{len(page)}.json").write_text(f'{{"objects": [], "page_mm": {page}}}')
        self.assertEqual([e.name for e in library.list_entries(self.folder)], ["Kept"])

    def test_directory_traversal_guards(self):
        with self.assertRaises(ValueError):
            library.load_entry(Path("/etc/passwd"), self.folder)

        with self.assertRaises(ValueError):
            library.delete_entry(Path("/etc/passwd"), self.folder)

        with self.assertRaises(ValueError):
            library.save_to_library("../malicious", (model.Shape("Rectangle"),), directory=self.folder)

    def test_thumbnail_data_normalizes_vector_shapes_and_caches_by_mtime(self):
        library.clear_thumbnail_cache()
        rect = model.Shape("Rectangle", 10, 20, 40, 20, stroke="#cc0000", fill="#ffe0e0")
        path = library.save_to_library("Wide Rect", (rect,), directory=self.folder)
        entry = library.list_entries(self.folder)[0]

        first = library.thumbnail_data(entry)
        self.assertFalse(first.is_empty)
        self.assertEqual(len(first.paths), 1)
        self.assertEqual(first.bounds, (10.0, 20.0, 40.0, 20.0))
        self.assertEqual(first.paths[0].stroke, "#cc0000")
        self.assertEqual(first.paths[0].fill, "#ffe0e0")
        self.assertTrue(first.paths[0].closed)
        xs = [p[0] for p in first.paths[0].points]
        ys = [p[1] for p in first.paths[0].points]
        self.assertAlmostEqual(min(xs), 0.0, places=5)
        self.assertAlmostEqual(max(xs), 1.0, places=5)
        self.assertAlmostEqual(min(ys), 0.25, places=5)
        self.assertAlmostEqual(max(ys), 0.75, places=5)

        second = library.thumbnail_data(entry)
        self.assertIs(second, first)

        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["objects"][0]["height"] = 40.0
        path.write_text(json.dumps(doc), encoding="utf-8")
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

        updated = library.thumbnail_data(entry)
        self.assertIsNot(updated, first)
        self.assertEqual(updated.bounds, (10.0, 20.0, 40.0, 40.0))
        updated_ys = [p[1] for p in updated.paths[0].points]
        self.assertAlmostEqual(min(updated_ys), 0.0, places=5)
        self.assertAlmostEqual(max(updated_ys), 1.0, places=5)

    def test_thumbnail_data_handles_empty_missing_and_corrupt_files(self):
        library.clear_thumbnail_cache()
        empty_path = library.save_to_library("Blank", (), directory=self.folder)
        empty_thumb = library.thumbnail_data(empty_path)
        self.assertTrue(empty_thumb.is_empty)
        self.assertEqual(empty_thumb.paths, ())
        self.assertIsNone(empty_thumb.bounds)

        corrupt_path = self.folder / "corrupt.json"
        corrupt_path.write_text("{not valid json", encoding="utf-8")
        self.assertEqual(library.thumbnail_data(corrupt_path), library.EMPTY_THUMBNAIL)

        missing_path = self.folder / "does_not_exist.json"
        self.assertEqual(library.thumbnail_data(missing_path), library.EMPTY_THUMBNAIL)

    def test_thumbnail_data_extracts_sticker_preview(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Install Pillow to test sticker thumbnails")
        buf = io.BytesIO()
        Image.new("RGBA", (4, 4), (20, 120, 220, 255)).save(buf, format="PNG")
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        sticker = sticker_assets.Sticker(png=encoded, name="dot.png")
        shape = model.Shape(
            "Sticker", 15, 25, 30, 30,
            contours=(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),),
            sticker=sticker,
            stroke="#1e40af",
        )
        path = library.save_to_library("Blue Sticker", (shape,), directory=self.folder)
        thumb = library.thumbnail_data(path)
        self.assertFalse(thumb.is_empty)
        self.assertEqual(len(thumb.stickers), 1)
        self.assertEqual(len(thumb.paths), 1)
        self.assertTrue(thumb.stickers[0].png_bytes.startswith(b"\x89PNG"))
        self.assertAlmostEqual(thumb.stickers[0].x, 0.0, places=5)
        self.assertAlmostEqual(thumb.stickers[0].width, 1.0, places=5)

    def test_qt_library_dialog_renders_48x48_thumbnails(self):
        try:
            from PySide6.QtCore import QEvent, QSize
            from PySide6.QtWidgets import QApplication, QWidget
            from cutline import qt_library
        except ImportError:
            self.skipTest("Install PySide6 to test Qt library thumbnails")

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])

        class StubDesign(QWidget):
            def __init__(self):
                super().__init__()
                self.project = model.Project(279.4, 215.9, ())
                self.inserted = []

            def selection(self):
                return ()

            def message(self, _text, *, level="info"):
                pass

            def commit_shapes(self, shapes, selection):
                self.inserted.append((shapes, selection))

        rect = model.Shape("Rectangle", 10, 10, 40, 30, stroke="#dc2626", fill="#93c5fd")
        library.save_to_library("Colored Box", (rect,), directory=self.folder)
        library.save_to_library("Empty Design", (), directory=self.folder)

        design = StubDesign()
        dialog = qt_library.LibraryDialog(design, directory=self.folder)
        self.addCleanup(lambda: (dialog.close(), dialog.deleteLater(), design.deleteLater(),
                                 app.sendPostedEvents(None, QEvent.Type.DeferredDelete)))

        self.assertEqual(dialog.entries.iconSize(), QSize(48, 48))
        self.assertEqual(dialog.entries.count(), 2)

        by_name = {}
        for index in range(dialog.entries.count()):
            item = dialog.entries.item(index)
            entry = item.data(qt_library.Qt.ItemDataRole.UserRole)
            icon = item.icon()
            self.assertFalse(icon.isNull())
            pixmap = icon.pixmap(48, 48)
            self.assertEqual((pixmap.width(), pixmap.height()), (48, 48))
            image = pixmap.toImage()
            raw = bytes(image.constBits())
            self.assertTrue(any(raw))
            by_name[entry.name] = raw

        self.assertNotEqual(by_name["Colored Box"], by_name["Empty Design"])

        dialog.entries.setCurrentRow(0)
        dialog.recycled.setChecked(True)
        dialog.insert()
        self.assertEqual(design.inserted, [])

    def test_gtk_library_dialog_renders_48x48_cairo_thumbnails(self):
        try:
            import cairo
            import gi
            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
            from cutline import gtk_library
        except (ImportError, ValueError):
            self.skipTest("GTK4, libadwaita, and pycairo are required")

        Adw.init()

        class StubDesign:
            def __init__(self):
                self.project = model.Project(279.4, 215.9, ())
                self.inserted = []
                self.parent = None

            def selected_indices(self):
                return ()

            def show_message(self, _text, *, level="info"):
                pass

            def commit(self, shapes, selection):
                self.inserted.append((shapes, selection))

        rect = model.Shape("Rectangle", 10, 10, 40, 30, stroke="#dc2626", fill="#93c5fd")
        library.save_to_library("Colored Box", (rect,), directory=self.folder)
        library.save_to_library("Empty Design", (), directory=self.folder)

        design = StubDesign()
        dialog = gtk_library.LibraryDialog(design, directory=self.folder)

        self.assertFalse(dialog.entries.get_activate_on_single_click())
        self.assertEqual(len(dialog.shown), 2)

        for index, entry in enumerate(dialog.shown):
            row = dialog.entries.get_row_at_index(index)
            self.assertIsInstance(row, Gtk.ListBoxRow)
            box = row.get_child()
            self.assertIsInstance(box, Gtk.Box)
            preview = box.get_first_child()
            label = preview.get_next_sibling()
            self.assertIsInstance(preview, Gtk.DrawingArea)
            self.assertEqual((preview.get_content_width(), preview.get_content_height()), (48, 48))
            self.assertIsInstance(label, Gtk.Label)
            self.assertEqual(label.get_text(), library.describe(entry))

        dialog.entries.select_row(dialog.entries.get_row_at_index(0))
        self.assertEqual(dialog.selected(), dialog.shown[0])
        dialog.recycled.set_active(True)
        dialog.insert()
        self.assertEqual(design.inserted, [])

        rendered = {}
        for entry in library.list_entries(self.folder):
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 48, 48)
            cr = cairo.Context(surface)
            gtk_library.draw_thumbnail(cr, 48, 48, library.thumbnail_data(entry))
            surface.flush()
            raw = bytes(surface.get_data())
            self.assertTrue(any(raw))
            rendered[entry.name] = raw

        self.assertNotEqual(rendered["Colored Box"], rendered["Empty Design"])

    def test_one_damaged_design_does_not_stop_the_list(self):
        project = model.Project(200, 200, (model.Shape("Rectangle"),))
        library.save_to_library("Good", project, directory=self.folder)
        (self.folder / "deep.json").write_text("[" * 200_000)
        document = model.project_document(project)
        (self.folder / "huge.json").write_text(json.dumps(dict(document, page_mm=[10 ** 400, 200])))
        self.assertEqual([entry.name for entry in library.list_entries(self.folder)], ["Good"])
        self.assertTrue(library.thumbnail_data(self.folder / "deep.json").is_empty)

    def test_a_damaged_archive_is_refused(self):
        source, target = self.folder / "source", self.folder / "target"
        library.save_to_library("Good", model.Project(200, 200, (model.Shape("Rectangle"),)), directory=source)
        archive = library.export_library(self.folder / "library.zip", source)
        data = bytearray(archive.read_bytes())
        self.assertEqual(library.import_library(archive, target), 1)
        name = next(source.glob("*.json")).name.encode()
        data[data.index(name) - 30 + 6] |= 1      # both headers say the member is encrypted
        data[data.rindex(name) - 46 + 8] |= 1
        archive.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "Not a valid library zip archive"):
            library.import_library(archive, self.folder / "other")

    def test_an_id_never_matches_a_longer_one(self):
        project = model.Project(200, 200, (model.Shape("Rectangle"),))
        kept = library.save_to_library("card_box", project, directory=self.folder)
        for name in ("card", "*", "/no/such/design"):
            with self.subTest(name=name):
                self.assertFalse(library.delete_entry(name, self.folder))
        self.assertTrue(kept.is_file())
        self.assertTrue(library.delete_entry("card_box", self.folder))
        self.assertFalse(kept.exists())
