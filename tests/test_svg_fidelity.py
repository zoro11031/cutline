"""Imports must preserve what an SVG renderer draws, including its corners."""
import unittest
from tests.test_importer import load_text, svg


class SvgFidelity(unittest.TestCase):
    def test_default_viewbox_meets_and_centers_without_stretching(self):
        art = load_text(svg('<rect x="10" y="10" width="50" height="50"/>', w='200mm'))
        self.assertEqual(art.bounds, (60, 10, 110, 60))

    def test_explicit_none_can_stretch(self):
        art = load_text(svg('<rect x="10" y="10" width="50" height="50"/>', w='200mm', extra='preserveAspectRatio="none"'))
        self.assertEqual(art.bounds, (20, 10, 120, 60))

    def test_elliptical_card_corner_uses_both_radii(self):
        path = load_text(svg('<rect x="10" y="10" width="63" height="88" rx="3" ry="8"/>')).paths[0]
        self.assertTrue(any(abs(x-73)<0.001 and abs(y-18)<0.001 for x,y in path.points))
        corner = [(x,y) for x,y in path.points if x>70 and y<18]
        self.assertGreater(len(corner), 2)
        for x,y in corner:
            self.assertAlmostEqual(((x-70)/3)**2 + ((y-18)/8)**2, 1, places=5)

    def test_slice_and_nested_viewport_are_refused(self):
        from cutline.importer import ImportError_
        for body, extra in [('<rect width="50" height="50"/>', 'preserveAspectRatio="xMidYMid slice"'),
                            ('<svg x="30" viewBox="0 0 10 10"><rect width="5" height="5"/></svg>', '')]:
            with self.subTest(body=body), self.assertRaises(ImportError_):
                load_text(svg(body, w='200mm', extra=extra))

    def test_group_scale_preserves_curve_tolerance_in_millimeters(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        import math
        from cutline.template import CHORD_TOLERANCE_MM
        path = load_text(svg('<g transform="scale(20)"><circle cx="2" cy="2" r="1"/></g>')).paths[0]
        points = list(path.points) + [path.points[0]]
        sag = max(20 - math.hypot((a[0]+b[0])/2-40, (a[1]+b[1])/2-40)
                  for a,b in zip(points,points[1:]))
        self.assertLessEqual(sag, CHORD_TOLERANCE_MM + 1e-8)

    def test_viewport_alignments_and_origin(self):
        cases = [('100mm','200mm','', (10,60,60,110)),
                 ('200mm','100mm','preserveAspectRatio="xMaxYMin meet"', (110,10,160,60)),
                 ('100mm','200mm','preserveAspectRatio="xMinYMax meet"', (10,110,60,160))]
        for w,h,extra,want in cases:
            with self.subTest(w=w,h=h,extra=extra):
                art=load_text(svg('<rect x="10" y="10" width="50" height="50"/>',w=w,h=h,extra=extra))
                self.assertEqual(art.bounds,want)
        art=load_text(svg('<rect x="20" y="30" width="50" height="50"/>',w='200mm',viewbox='10 20 100 100'))
        self.assertEqual(art.bounds,(60,10,110,60))


class StickerAndTokenSvgWorkflow(unittest.TestCase):
    """End-to-end SVG workflows for custom stickers and D&D tokens."""

    STICKER_SHEET = """<svg xmlns="http://www.w3.org/2000/svg"
        xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
        width="210mm" height="297mm" viewBox="0 0 210 297">
      <defs>
        <style type="text/css"><![CDATA[
          .kiss { fill: none; stroke: #0000ff; stroke-width: 0.2; }
          .die  { fill: none; stroke: #ff0000; stroke-width: 0.2; }
          .guide { display: none; }
        ]]></style>
      </defs>
      <g inkscape:groupmode="layer" inkscape:label="Kiss Cut">
        <path class="kiss" d="M72.7,50a12.7,12.7 0 11-25.4,0 12.7,12.7 0 1125.4,0z"/>
        <circle class="kiss" cx="110" cy="50" r="12.7"/>
      </g>
      <g inkscape:groupmode="layer" inkscape:label="Die Cut">
        <rect class="die" x="38" y="32" width="90" height="36" rx="4"/>
      </g>
      <rect class="guide" x="0" y="0" width="210" height="297"/>
    </svg>"""

    def test_illustrator_css_sticker_sheet_cuts_kiss_and_die_by_line(self):
        from cutline import actions, job, verify

        drawing = load_text(self.STICKER_SHEET)
        self.assertEqual(drawing.warnings, [])
        self.assertEqual(len(drawing.paths), 3)
        self.assertEqual(drawing.colors(), {"#0000ff": 2, "#ff0000": 1})
        built = job.build(
            sheet="A4", portrait=True, imported=drawing, offset_mm=(0, 0),
            send_mode="line",
            assignments=(
                actions.Assignment("blue", "Plain paper test"),
                actions.Assignment("red", "330 gsm black-core"),
            ),
        )
        self.assertEqual(built.blocked, [])
        self.assertEqual(built.liveness_failures, [])
        self.assertEqual([g.key for g in built.action_groups], ["#0000ff", "#ff0000"])
        decoded = verify.decode(built.stream)
        # 2 kiss-cut paths (1 pass) + 1 die-cut path (4 passes in 330 gsm black-core)
        self.assertEqual(len(decoded.trimmed().closed_paths), 6)

    def test_design_import_preserves_svg_layers_save_and_grouped_send(self):
        import pathlib
        import tempfile
        from cutline import actions, editor_model, job

        with tempfile.TemporaryDirectory() as folder:
            source = pathlib.Path(folder, "tokens.svg")
            source.write_text(self.STICKER_SHEET)
            shapes, details = editor_model.import_shapes(source)
            self.assertEqual(len(shapes), 3)
            self.assertEqual([s.layer for s in shapes], ["Kiss Cut", "Kiss Cut", "Die Cut"])
            self.assertEqual([s.stroke for s in shapes], ["#0000ff", "#0000ff", "#ff0000"])
            self.assertIn("210x297 mm", details)

            project = editor_model.Project(210.0, 297.0, shapes)
            saved = pathlib.Path(folder, "tokens.scc-template")
            editor_model.save_project(saved, project)
            reopened = editor_model.load_project(saved)
            self.assertEqual([s.layer for s in reopened.shapes], ["Kiss Cut", "Kiss Cut", "Die Cut"])

            artwork = reopened.artwork("Cut")
            defaults = editor_model.holder_defaults(artwork)
            self.assertEqual(list(defaults), ["Kiss Cut", "Die Cut"])
            built = job.build(
                imported=artwork, use_document_page=True, registration=False, offset_mm=(0, 0),
                send_mode="layer",
                assignments=(
                    actions.Assignment("Kiss Cut", "Plain paper test"),
                    actions.Assignment("Die Cut", "330 gsm black-core"),
                ),
            )
            self.assertEqual(built.blocked, [])
            self.assertEqual(built.liveness_failures, [])

    def test_token_with_interior_cutout_cuts_inner_hole_before_outer_ring(self):
        """PASSES ON BASE: pins existing behavior. Inner contours already cut before the ring around them; this
        keeps that order for a token imported through the hardened SVG path."""
        from cutline import job, verify

        donut = svg(
            '<path d="M40,40 H100 V100 H40 Z M60,60 H80 V80 H60 Z" fill="none" stroke="red"/>',
            w="210mm", h="297mm", viewbox="0 0 210 297",
        )
        drawing = load_text(donut)
        self.assertEqual(len(drawing.paths), 2)
        built = job.build(
            sheet="A4", portrait=True, imported=drawing, offset_mm=(0, 0),
            preset_name="Plain paper test", blade_options={"interior_first": True},
        )
        self.assertEqual(built.blocked, [])
        self.assertEqual(built.liveness_failures, [])
        boxes = verify.decode(built.stream).path_bboxes()
        self.assertEqual(len(boxes), 2)
        self.assertLess(boxes[0].w, boxes[1].w)

    def test_filled_svg_tokens_export_to_verified_print_and_cut_bundle(self):
        import pathlib
        import tempfile
        from cutline import bundle, editor_model, job, sticker_print

        tokens = """<svg xmlns="http://www.w3.org/2000/svg"
            width="210mm" height="297mm" viewBox="0 0 210 297">
          <circle cx="65" cy="75" r="12.7" fill="crimson" stroke="#ff0000"/>
          <polygon points="110,60 124,68 124,84 110,92 96,84 96,68" fill="gold" stroke="#ff0000"/>
        </svg>"""
        with tempfile.TemporaryDirectory() as folder:
            source = pathlib.Path(folder, "dnd-tokens.svg")
            source.write_text(tokens)
            shapes, _ = editor_model.import_shapes(source)
            self.assertEqual([s.fill for s in shapes], ["#dc143c", "#ffd700"])
            project = editor_model.Project(210.0, 297.0, shapes)
            out = sticker_print.export(pathlib.Path(folder, "dnd-tokens.zip"), project, cutter="Silhouette Cameo 4")
            loaded = bundle.load(out)
            artwork = loaded.artwork(loaded.row())
            built = job.build(
                imported=artwork, use_document_page=True, registration=True, offset_mm=(0, 0),
                preset_name="Plain paper test",
            )
            self.assertEqual(built.blocked, [])
            self.assertEqual(built.liveness_failures, [])
            self.assertEqual(len(built.paths), 2)

    def test_cli_import_and_dry_run_cut_on_sticker_svg(self):
        import pathlib
        import tempfile
        from unittest import mock
        from cutline import cli

        with tempfile.TemporaryDirectory() as folder:
            source = pathlib.Path(folder, "stickers.svg")
            source.write_text(self.STICKER_SHEET)
            with mock.patch.object(cli, "say") as say:
                self.assertEqual(cli.main(["import", str(source), "--list-groups", "layer"]), 0)
                lines = [call.args[0] for call in say.call_args_list if call.args]
                self.assertTrue(any("Layer group Kiss Cut (2 paths)" in line for line in lines), lines)
                self.assertTrue(any("Layer group Die Cut (1 paths)" in line for line in lines), lines)
                self.assertEqual(cli.main([
                    "cut", "--from", str(source), "--sheet", "A4", "--portrait",
                    "--send-by", "line",
                    "--group", "blue=Plain paper test",
                    "--group", "red=330 gsm black-core",
                    "--dry-run",
                ]), 0)
