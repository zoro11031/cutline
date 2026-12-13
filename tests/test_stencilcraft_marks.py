"""StencilCraft's print-and-cut marks in Cutline, checked against StencilCraft's own output.

The fixtures in fixtures/stencilcraft/oracle/ were written by StencilCraft itself (see
its README.txt): the document, the sheet its print-cut command prints for it, and the
commands its cut --regmarks dry run would send. These are decoded-geometry checks.
Nothing here has been cut: as of 2026-12-10 these marks are never cut-tested.
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest import mock

from cutline import bundle, editor_model, geometry, graphtec, job, regmarks, sheet, sticker_print, stencilcraft
from tests.exact_cuts import without_software_overcut

ORACLE = Path(__file__).resolve().parent / "fixtures" / "stencilcraft" / "oracle"
DOC = ORACLE / "print-cut.stencilcraft"
SHEET = ORACLE / "print-cut-sheet.svg"
TRANSCRIPT = ORACLE / "print-cut-regmarks.txt"
STARTER = ORACLE.parent / "starter.stencilcraft"
SVG = "{http://www.w3.org/2000/svg}"
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
CAMEO_4 = "Silhouette Cameo 4"


def _mm(text):
    return float(text.removesuffix("mm"))


def printed_sheet():
    """What StencilCraft prints: the page, the square, each corner mark's box and line
    width, and where the board sits on the page."""
    root = ET.parse(SHEET).getroot()
    group = root.find(f"{SVG}g[@id='registration-marks']")
    rect = group.find(f"{SVG}rect")
    corners = []
    for path in group.findall(f"{SVG}path"):
        values = [float(v) for v in NUMBER.findall(path.get("d"))]
        xs, ys = sorted(set(values[0::2])), sorted(set(values[1::2]))
        box = geometry.Rect(xs[0], ys[0], xs[-1] - xs[0], ys[-1] - ys[0])
        # The arm's width is the step from the outer edge, which is on the page edge.
        line_x = xs[-1] - xs[-2] if xs[-1] == _mm(root.get("width")) else xs[1] - xs[0]
        line_y = ys[1] - ys[0] if ys[0] == 0 else ys[-1] - ys[-2]
        corners.append((box, line_x, line_y))
    board = root.find(f"{SVG}svg")
    return dict(page=(_mm(root.get("width")), _mm(root.get("height"))),
                square=geometry.Rect(*(float(rect.get(k)) for k in ("x", "y", "width", "height"))),
                corners=corners,
                board=(float(board.get("x")), float(board.get("y")), _mm(board.get("width")), _mm(board.get("height"))))


def oracle_program():
    lines = TRANSCRIPT.read_text().splitlines()
    return lines[lines.index("program:") + 1:]


def registration_commands(commands):
    """From the registration preamble's TB50,0 to the scan command, inclusive."""
    end = next(i for i, c in enumerate(commands) if c.startswith(("TB123,", "TB124,", "TB23,")))
    start = max(i for i, c in enumerate(commands[:end]) if c == "TB50,0")
    return commands[start:end + 1]


def cutline_commands(plan):
    return [part.decode("ascii") for part in plan.stream.split(graphtec.CMD_ETX) if part and part[:1] != b"\x1b"]


class TestTheSheetStencilCraftPrints(unittest.TestCase):
    """Cutline's marks for a StencilCraft document are the marks StencilCraft prints."""

    def setUp(self):
        self.printed = printed_sheet()
        board = json.loads(DOC.read_text())["board"]
        self.marks = stencilcraft.print_cut_marks(board["width_mm"], board["height_mm"])

    def test_the_sheet_is_the_board_plus_the_margin(self):
        self.assertEqual((self.marks.sheet_w_mm, self.marks.sheet_h_mm), self.printed["page"])
        margin = stencilcraft.PRINT_CUT_MARGIN_MM
        self.assertEqual(self.printed["board"], (margin, margin, 100.0, 150.0))

    def test_the_square(self):
        self.assertEqual(self.marks.square, self.printed["square"])
        self.assertEqual(self.marks.square_mm, 6.0)

    def test_the_corner_marks_are_where_and_as_big_as_printed(self):
        boxes = sorted((e.bbox() for e in self.marks.ells), key=lambda r: (r.x, r.y))
        printed = sorted(self.printed["corners"], key=lambda c: (c[0].x, c[0].y))
        self.assertEqual(boxes, [box for box, _, _ in printed])
        for box, line_x, line_y in printed:
            self.assertEqual((box.w, box.h), (self.marks.length_mm,) * 2)
            self.assertEqual((line_x, line_y), (self.marks.thickness_mm,) * 2)

    def test_cutline_draws_whole_ls_inside_those_boxes(self):
        for ell in self.marks.ells:
            half = ell.thickness / 2
            ink = [geometry.Rect(min(x1, x2), y1 - half, abs(x2 - x1), 2 * half) if y1 == y2 else
                   geometry.Rect(x1 - half, min(y1, y2), 2 * half, abs(y2 - y1)) for x1, y1, x2, y2 in ell.arms()]
            box = ell.bbox()
            covered = lambda x, y: any(r.x <= x <= r.x2 and r.y <= y <= r.y2 for r in ink)
            ex, ey = ell.edge
            inward = (ex + ell.dx * 0.1, ey + ell.dy * 0.1)
            middle = (ex + ell.dx * 3, ey + ell.dy * 3)
            with self.subTest(corner=ell.edge):
                self.assertTrue(covered(*inward), "the outer corner is inked: a whole L, no notch")
                self.assertFalse(covered(*middle), "the inside of the L is paper")
                self.assertEqual((min(r.x for r in ink), min(r.y for r in ink), max(r.x2 for r in ink),
                                  max(r.y2 for r in ink)), (box.x, box.y, box.x2, box.y2))

    def test_nothing_is_off_the_sheet_and_the_zones_are_the_marks(self):
        grid = geometry.Grid("imported", "Document Size", True, *self.printed["page"],
                             geometry.card("standard"), 0, 0, (), 0.0, 0.0)
        self.assertEqual(regmarks.off_sheet(grid, self.marks), [])
        self.assertEqual(sorted(self.marks.corner_zones(), key=lambda r: (r.x, r.y)),
                         sorted([*self.marks.bboxes()], key=lambda r: (r.x, r.y)))

    @unittest.skipUnless(shutil.which("rsvg-convert") and shutil.which("pdftoppm"), "requires rsvg-convert and Poppler")
    def test_stencilcraft_fills_its_corner_marks_in(self):
        """StencilCraft's own sheet (nightly, 2026-12-10) prints blocks where its L's should be;
        Cutline's PDF check says so, and finds the square."""
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder, "sheet.pdf")
            subprocess.run(["rsvg-convert", "-f", "pdf", "-o", str(pdf), str(SHEET)], check=True)
            report = sheet.measure(pdf, self.marks, dpi=300)
        kinds = {mark.kind: mark for mark in report.marks}
        self.assertTrue(kinds["square"].is_credible)
        self.assertEqual([m.shape_matches for m in report.marks if m.kind == "ell"], [False, False])


class TestOpeningAndSending(unittest.TestCase):

    def setUp(self):
        super().setUp()
        without_software_overcut(self)
    def test_design_opens_on_the_printed_sheet(self):
        project, notes = stencilcraft.to_project(DOC)
        printed = printed_sheet()
        self.assertEqual((project.width, project.height), printed["page"])
        self.assertEqual(project.registration, stencilcraft.print_cut_registration())
        self.assertEqual(project.registration.on_page(project.width, project.height),
                         stencilcraft.print_cut_marks(100.0, 150.0))
        board_x, board_y = printed["board"][:2]
        self.assertEqual([(s.x - board_x, s.y - board_y) for s in project.shapes], [(10.0, 10.0), (70.0, 20.0)])
        self.assertIn("have not been tested on a cutter", notes)
        self.assertIn(stencilcraft.PRINT_CUT_MARK_FAULT, notes)

    def test_send_registers_against_stencilcraft_s_marks(self):
        drawing = stencilcraft.load(DOC)
        self.assertEqual(drawing.page_size_mm, printed_sheet()["page"])
        plan = job.build(imported=drawing, use_document_page=True, cutter=CAMEO_4)
        self.assertEqual(plan.blocked, [])
        self.assertEqual(plan.marks, stencilcraft.print_cut_marks(100.0, 150.0))
        commands = cutline_commands(plan)
        self.assertEqual(registration_commands(commands),
                         ["TB50,0", "TB99", "TB52,2", "TB51,120", "TB53,30", "TB55,1", "TB123,3465,2465,0,0"])
        # The first cut starts at the board's (10, 10), 12 mm into the sheet: (22, 22), sent (y, x).
        self.assertEqual(next(c for c in commands if c.startswith("M")), "M440,440")
        self.assertTrue(any("have not been tested on a cutter" in w for w in plan.warnings))

    def test_design_send_and_file_send_build_the_same_stream(self):
        project, _ = stencilcraft.to_project(DOC)
        from_design = job.build(imported=project.artwork(), use_document_page=True, cutter=CAMEO_4,
                                **project.registration.job_options())
        from_file = job.build(imported=stencilcraft.load(DOC), use_document_page=True, cutter=CAMEO_4)
        self.assertEqual(from_design.blocked, [])
        self.assertEqual(from_design.stream, from_file.stream)

    def test_the_corner_test_keeps_the_marks(self):
        from cutline import corner_test
        drawing = stencilcraft.load(DOC)
        plan = job.build(imported=drawing, use_document_page=True, cutter=CAMEO_4)
        sample = corner_test.build(plan, drawing)
        self.assertEqual(sample.job.marks, plan.marks)
        self.assertEqual(sample.job.blocked, [])

    def test_the_differences_from_stencilcraft_s_own_dry_run(self):
        """Command by command, against StencilCraft's cut --regmarks 124,174,0,0 dry run.
        docs/file-formats.md says why each of Cutline's is the one it sends."""
        theirs = oracle_program()
        ours = cutline_commands(job.build(imported=stencilcraft.load(DOC), use_document_page=True, cutter=CAMEO_4))
        self.assertEqual(registration_commands(theirs),
                         ["TB50,0", "TB99", "TB52,2", "TB51,400", "TB53,10", "TB54,0,0", "TB55,1",
                          "TB123,3480,2480,0,0"])
        differences = [(a, b) for a, b in zip(registration_commands(theirs),
                                              [*registration_commands(ours)[:5], "", *registration_commands(ours)[5:]])
                       if a != b]
        self.assertEqual(differences, [("TB51,400", "TB51,120"), ("TB53,10", "TB53,30"), ("TB54,0,0", ""),
                                       ("TB123,3480,2480,0,0", "TB123,3465,2465,0,0")])
        first = lambda commands: next(c for c in commands if c.startswith("M"))
        self.assertEqual((first(theirs), first(ours)), ("M200,200", "M440,440"))

    def test_a_document_without_marks_is_unchanged(self):
        project, notes = stencilcraft.to_project(STARTER)
        self.assertEqual((project.width, project.height, project.registration), (100.0, 150.0, None))
        self.assertNotIn("print-and-cut", notes)
        drawing = stencilcraft.load(STARTER)
        self.assertEqual((drawing.page_size_mm, drawing.sheet_marks), ((100.0, 150.0), None))
        self.assertEqual(drawing.paths[0].points[0], (10.0, 10.0))

    def test_import_keeps_the_open_design_s_page_and_marks(self):
        open_design = editor_model.Project(200, 200, (editor_model.Shape("Rectangle", 150, 150, 10, 10),))
        merged, added, notes = editor_model.import_design(open_design, DOC)
        self.assertEqual((merged.width, merged.height, merged.registration), (200, 200, None))
        self.assertEqual((merged.shapes[added[0]].x, merged.shapes[added[0]].y), (10.0, 10.0))
        self.assertIn("Import keeps this design's page", notes)

    def test_import_into_a_design_opened_on_the_printed_sheet_lands_on_its_board(self):
        # The open design is StencilCraft's printed sheet, its board 12 mm in from the page's
        # corner. The starter's objects keep their board positions on that board, are cut
        # there, and go back to them when the design is saved as StencilCraft.
        opened, _ = stencilcraft.to_project(DOC)
        merged, added, _notes = editor_model.import_design(opened, STARTER)
        source = json.loads(STARTER.read_text())
        starts = sorted((s["path"][0]["MoveTo"]["x"], s["path"][0]["MoveTo"]["y"]) for s in source["shapes"])
        margin = stencilcraft.PRINT_CUT_MARGIN_MM
        self.assertEqual(sorted(merged.shapes[i].paths()[0].points[0] for i in added),
                         [(x + margin, y + margin) for x, y in starts])
        written, _ = stencilcraft.document(merged)
        self.assertEqual(sorted((s["path"][0]["MoveTo"]["x"], s["path"][0]["MoveTo"]["y"])
                                for s in written["shapes"][-len(added):]), starts)

    def test_imported_guides_and_images_land_on_the_board_of_a_printed_sheet_too(self):
        # The features document's image at (55, 85), and two guides added at 33 and 44 mm.
        source = json.loads((ORACLE / "features.stencilcraft").read_text())
        source["guides"] = [{"axis": "horizontal", "position_mm": 33.0}, {"axis": "vertical", "position_mm": 44.0}]
        with tempfile.TemporaryDirectory() as folder:
            features = Path(folder, "features.stencilcraft")
            features.write_text(json.dumps(source))
            opened, _ = stencilcraft.to_project(DOC)
            merged, added, _notes = editor_model.import_design(opened, features)
        margin = stencilcraft.PRINT_CUT_MARGIN_MM
        (image,) = [merged.shapes[i] for i in added if merged.shapes[i].kind == "Sticker"]
        self.assertEqual((image.x, image.y), (55.0 + margin, 85.0 + margin))
        self.assertEqual(set(merged.guides) - set(opened.guides), {("h", 33.0 + margin), ("v", 44.0 + margin)})
        written, _ = stencilcraft.document(merged)
        self.assertIn((55.0, 85.0), [(i["x_mm"], i["y_mm"]) for i in written["images"]])
        self.assertTrue({("horizontal", 33.0), ("vertical", 44.0)} <= {(g["axis"], g["position_mm"])
                                                                         for g in written["guides"]})


class TestSavingBack(unittest.TestCase):
    def setUp(self):
        self.original = json.loads(DOC.read_text())
        self.project, _ = stencilcraft.to_project(DOC)

    def test_the_board_and_its_print_and_cut_setting_go_back(self):
        written, notes = stencilcraft.document(self.project)
        self.assertEqual(written["board"], self.original["board"])
        self.assertEqual(written["board-setup"], {"registration_marks": True})
        self.assertEqual([s["path"] for s in written["shapes"]], [s["path"] for s in self.original["shapes"]])
        self.assertEqual(notes, [])

    def test_a_moved_object_goes_back_on_the_board(self):
        moved = replace(self.project.shapes[0], x=self.project.shapes[0].x + 1)
        written, _ = stencilcraft.document(replace(self.project, shapes=(moved, *self.project.shapes[1:])))
        start = written["shapes"][0]["path"][0]["MoveTo"]
        self.assertAlmostEqual(start["x"], 11.0)
        self.assertAlmostEqual(start["y"], 10.0)

    def test_marks_switched_off_in_design_are_not_written(self):
        written, notes = stencilcraft.document(replace(self.project, registration=None))
        self.assertNotIn("registration_marks", written.get("board-setup", {}))
        self.assertEqual(written["board"], self.original["board"])
        self.assertTrue(any("saved without print and cut" in n for n in notes))

    def test_save_as_opens_again_the_same(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "again.stencilcraft")
            stencilcraft.save(target, self.project)
            again, _ = stencilcraft.to_project(target)
        self.assertEqual((again.width, again.height, again.registration),
                         (self.project.width, self.project.height, self.project.registration))
        self.assertEqual([(s.x, s.y) for s in again.shapes], [(s.x, s.y) for s in self.project.shapes])


class TestTheDesignFileKeepsTheMarks(unittest.TestCase):
    def test_square_and_placement_are_saved_and_read(self):
        project, _ = stencilcraft.to_project(DOC)
        document = editor_model.project_document(project)
        self.assertEqual(document["version"], 14)
        self.assertEqual((document["registration"]["square_mm"], document["registration"]["anchor"]),
                         (6.0, regmarks.OUTER))
        self.assertEqual(editor_model.project_from_document(json.loads(json.dumps(document))).registration,
                         project.registration)

    def test_card_maker_marks_write_what_they_always_did(self):
        plain = editor_model.Project(215.9, 279.4, (), editor_model.Registration(10, 8, 1, regmarks.THREE))
        document = editor_model.project_document(plain)
        self.assertEqual(sorted(document["registration"]), ["inset_mm", "length_mm", "pattern", "thickness_mm"])
        self.assertEqual(document["version"], 2)

    def test_out_of_range_or_mislabeled_marks_are_refused(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        project, _ = stencilcraft.to_project(DOC)
        good = editor_model.project_document(project)
        for change in ({"square_mm": 6.5}, {"anchor": "middle"}, {"thickness_mm": 1.6}, {"inset_mm": -1}):
            bad = json.loads(json.dumps(good))
            bad["registration"].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "registration"):
                editor_model.project_from_document(bad)
        older = json.loads(json.dumps(good))
        older["version"] = 13
        with self.assertRaisesRegex(ValueError, "registration"):
            editor_model.project_from_document(older)


class TestPrintExport(unittest.TestCase):
    """Cutline's Export Print & Cut of the sheet: the marks the bundle carries are the design's."""

    def design(self):
        project, _ = stencilcraft.to_project(DOC)
        shapes = tuple(replace(shape, fill="#22aa66") for shape in project.shapes)
        return replace(project, shapes=shapes)

    def test_the_manifest_carries_the_square_and_placement(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(sticker_print.sticker_pdf, "write",
                                  side_effect=lambda path, *a: Path(path).write_bytes(b"%PDF-1.4 stub")), \
                mock.patch.object(sticker_print.bundle, "load"):
            archive = sticker_print.export(Path(folder, "sheet.zip"), self.design(), cutter=CAMEO_4)
            with zipfile.ZipFile(archive) as zipped:
                manifest = json.loads(zipped.read("registration.json"))
        self.assertEqual(manifest["version"], 3)
        self.assertEqual({k: manifest["registration"][k] for k in ("inset", "armLength", "thickness", "square", "anchor")},
                         dict(inset=0.0, armLength=6.0, thickness=1.5, square=6.0, anchor=regmarks.OUTER))

    @unittest.skipUnless(shutil.which("pdftoppm"), "requires Poppler")
    def test_a_real_export_reads_back_and_prints_whole_ls(self):
        design = self.design()
        with tempfile.TemporaryDirectory() as folder:
            archive = sticker_print.export(Path(folder, "sheet.zip"), design, cutter=CAMEO_4)
            matched = bundle.load(archive)
            self.assertEqual(matched.marks(), design.registration.on_page(design.width, design.height))
            with zipfile.ZipFile(archive) as zipped:
                Path(folder, "print.pdf").write_bytes(zipped.read("print.pdf"))
            report = sheet.measure(Path(folder, "print.pdf"), matched.marks(), dpi=300)
        self.assertEqual([m.name for m in report.marks if not m.is_credible], [])
        self.assertLessEqual(max(abs(m.measured[0] - m.expected[0]) + abs(m.measured[1] - m.expected[1])
                                 for m in report.marks), 0.2)


if __name__ == "__main__":
    unittest.main()
