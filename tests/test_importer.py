"""Reading SVG and DXF into cut paths.

The risk with an importer is not that it fails — a failure is visible. It
is that it succeeds and produces the right shape at the wrong size, which
cuts a sheet of almost-cards. So most of these tests are about units and
placement rather than about parsing.

The strongest check in the file is `test_svg_and_dxf_agree_exactly`: the
same drawing written out in both formats, read back by two completely
independent parsers, must land on the same millimeters.
"""

import io
import math
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cutline import geometry, importer, job as job_mod, template
from cutline.importer import ImportError_


def svg(body, w="100mm", h="100mm", viewbox="0 0 100 100", extra=""):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" '
            f'height="{h}" viewBox="{viewbox}" {extra}>{body}</svg>')


def load_text(text, suffix=".svg"):
    with tempfile.NamedTemporaryFile("w", suffix=suffix,
                                     delete=False) as fh:
        fh.write(text)
        path = fh.name
    try:
        return importer.load(path)
    finally:
        pathlib.Path(path).unlink(missing_ok=True)


class TestLengths(unittest.TestCase):

    def test_known_units(self):
        self.assertAlmostEqual(importer.length_mm("10mm"), 10.0)
        self.assertAlmostEqual(importer.length_mm("1cm"), 10.0)
        self.assertAlmostEqual(importer.length_mm("1in"), 25.4)
        self.assertAlmostEqual(importer.length_mm("72pt"), 25.4)
        self.assertAlmostEqual(importer.length_mm("96px"), 25.4)

    def test_a_bare_number_is_a_css_pixel(self):
        self.assertAlmostEqual(importer.length_mm("96"), 25.4)

    def test_percentages_and_junk_fall_back(self):
        self.assertIsNone(importer.length_mm("50%"))
        self.assertIsNone(importer.length_mm("wide"))
        self.assertEqual(importer.length_mm(None, 7.0), 7.0)


class TestTransforms(unittest.TestCase):

    def test_translate(self):
        m = importer.parse_transform("translate(3,4)")
        self.assertEqual(importer.apply(m, 1, 1), (4.0, 5.0))

    def test_scale(self):
        m = importer.parse_transform("scale(2,3)")
        self.assertEqual(importer.apply(m, 1, 1), (2.0, 3.0))

    def test_rotate_about_a_point(self):
        m = importer.parse_transform("rotate(90,10,10)")
        x, y = importer.apply(m, 20, 10)
        self.assertAlmostEqual(x, 10.0, places=6)
        self.assertAlmostEqual(y, 20.0, places=6)

    def test_composition_is_outermost_first(self):
        m = importer.parse_transform("translate(10,0) scale(2)")
        self.assertEqual(importer.apply(m, 1, 0), (12.0, 0.0))

    def test_nothing_is_identity(self):
        self.assertEqual(importer.parse_transform(None), importer.IDENTITY)


class TestSvgUnits(unittest.TestCase):
    """The failure that cuts a sheet of almost-cards."""

    def test_no_viewbox_keeps_pixel_coordinates_with_physical_page_size(self):
        for size in ('100mm', '10cm', '4in', '400px'):
            with self.subTest(size=size):
                im = load_text(f'<svg width="{size}" height="{size}">'
                               '<path d="M 0 0 L 96 96"/></svg>')
                self.assertAlmostEqual(im.paths[0].points[-1][0], 25.4)
                self.assertAlmostEqual(im.paths[0].points[-1][1], 25.4)
                self.assertAlmostEqual(im.width_mm, importer.length_mm(size))
                self.assertIn('96 dpi', im.scale_note)

    def test_viewbox_maps_to_the_declared_size(self):
        im = load_text(svg('<rect x="0" y="0" width="50" height="50"/>',
                           w="200mm", h="200mm", viewbox="0 0 100 100"))
        x0, y0, x1, y1 = im.bounds
        self.assertAlmostEqual(x1 - x0, 100.0, places=3)   # 50 units x 2
        self.assertIn("2.0000 mm per unit", im.scale_note)

    def test_a_one_to_one_viewbox_is_millimeters(self):
        im = load_text(svg('<rect x="10" y="10" width="63" height="88"/>',
                           w="100mm", h="100mm", viewbox="0 0 100 100"))
        x0, y0, x1, y1 = im.bounds
        self.assertAlmostEqual(x1 - x0, 63.0, places=3)
        self.assertAlmostEqual(y1 - y0, 88.0, places=3)

    def test_a_viewbox_origin_is_subtracted(self):
        im = load_text(svg('<rect x="20" y="20" width="10" height="10"/>',
                           viewbox="10 10 100 100"))
        x0, y0, _x1, _y1 = im.bounds
        self.assertAlmostEqual(x0, 10.0, places=3)
        self.assertAlmostEqual(y0, 10.0, places=3)

    def test_no_units_anywhere_is_css_pixels_and_says_so(self):
        im = load_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">'
            '<rect x="0" y="0" width="96" height="96"/></svg>')
        x0, _y0, x1, _y1 = im.bounds
        self.assertAlmostEqual(x1 - x0, 25.4, places=3)
        self.assertIn("CSS px", im.scale_note)

    def test_the_scale_is_always_reported(self):
        im = load_text(svg('<rect x="0" y="0" width="10" height="10"/>'))
        self.assertTrue(im.scale_note)


class TestSvgShapes(unittest.TestCase):

    def _one(self, body):
        im = load_text(svg(body))
        self.assertEqual(len(im.paths), 1)
        return im.paths[0]

    def test_rect(self):
        p = self._one('<rect x="10" y="20" width="30" height="40"/>')
        self.assertTrue(p.closed)
        xs = [x for x, _ in p.points]
        self.assertAlmostEqual(min(xs), 10.0)
        self.assertAlmostEqual(max(xs), 40.0)

    def test_rounded_rect_keeps_its_extent(self):
        p = self._one('<rect x="0" y="0" width="63" height="88" rx="3"/>')
        xs = [x for x, _ in p.points]
        ys = [y for _, y in p.points]
        self.assertAlmostEqual(max(xs) - min(xs), 63.0, delta=0.05)
        self.assertAlmostEqual(max(ys) - min(ys), 88.0, delta=0.05)

    def test_line_is_open(self):
        p = self._one('<line x1="0" y1="0" x2="10" y2="10"/>')
        self.assertFalse(p.closed)
        self.assertEqual(len(p.points), 2)

    def test_polygon_closes_and_polyline_does_not(self):
        poly = self._one('<polygon points="0,0 10,0 10,10"/>')
        line = self._one('<polyline points="0,0 10,0 10,10"/>')
        self.assertTrue(poly.closed)
        self.assertFalse(line.closed)

    def test_circle_is_round_to_tolerance(self):
        p = self._one('<circle cx="50" cy="50" r="20"/>')
        for x, y in p.points:
            self.assertAlmostEqual(math.hypot(x - 50, y - 50), 20.0,
                                   delta=0.05)

    def test_a_group_transform_reaches_its_children(self):
        im = load_text(svg('<g transform="translate(10,10)">'
                           '<rect x="0" y="0" width="5" height="5"/></g>'))
        x0, y0, _x1, _y1 = im.bounds
        self.assertAlmostEqual(x0, 10.0)
        self.assertAlmostEqual(y0, 10.0)

    def test_nested_transforms_compose(self):
        im = load_text(svg('<g transform="translate(10,0)">'
                           '<g transform="scale(2)">'
                           '<rect x="0" y="0" width="5" height="5"/>'
                           '</g></g>'))
        x0, _y0, x1, _y1 = im.bounds
        self.assertAlmostEqual(x0, 10.0)
        self.assertAlmostEqual(x1, 20.0)


class TestSvgPathData(unittest.TestCase):

    def _pts(self, d):
        im = load_text(svg(f'<path d="{d}"/>'))
        return im.paths[0].points

    def test_absolute_and_relative_lines_agree(self):
        a = self._pts("M10,10 L20,10 L20,20")
        b = self._pts("M10,10 l10,0 l0,10")
        self.assertEqual([tuple(round(v, 6) for v in p) for p in a],
                         [tuple(round(v, 6) for v in p) for p in b])

    def test_h_and_v(self):
        pts = self._pts("M0,0 H10 V10")
        self.assertEqual(pts[-1], (10.0, 10.0))

    def test_z_closes_the_subpath(self):
        im = load_text(svg('<path d="M0,0 H10 V10 Z"/>'))
        self.assertTrue(im.paths[0].closed)

    def test_two_subpaths_become_two_paths(self):
        im = load_text(svg('<path d="M0,0 H10 M20,20 H30"/>'))
        self.assertEqual(len(im.paths), 2)

    def test_implicit_lineto_after_moveto(self):
        pts = self._pts("M0,0 10,0 10,10")
        self.assertEqual(pts[-1], (10.0, 10.0))

    def test_a_cubic_ends_where_it_should(self):
        pts = self._pts("M0,0 C0,10 10,10 10,0")
        self.assertAlmostEqual(pts[-1][0], 10.0, places=6)
        self.assertAlmostEqual(pts[-1][1], 0.0, places=6)

    def test_a_quadratic_ends_where_it_should(self):
        pts = self._pts("M0,0 Q5,10 10,0")
        self.assertAlmostEqual(pts[-1][0], 10.0, places=6)

    def test_an_arc_ends_where_it_should(self):
        pts = self._pts("M0,0 A10,10 0 0 1 20,0")
        self.assertAlmostEqual(pts[-1][0], 20.0, places=4)
        self.assertAlmostEqual(pts[-1][1], 0.0, places=4)

    def test_an_arc_actually_bulges(self):
        pts = self._pts("M0,0 A10,10 0 0 1 20,0")
        self.assertGreater(max(abs(y) for _x, y in pts), 5.0)

    def test_malformed_data_is_refused_not_guessed(self):
        with self.assertRaises(ImportError_):
            load_text(svg('<path d="M0,0 L10"/>'))

    def test_data_without_a_command_is_refused(self):
        with self.assertRaises(ImportError_):
            load_text(svg('<path d="10,10 20,20"/>'))


class TestSvgRefusals(unittest.TestCase):

    def test_a_file_with_no_geometry_is_refused(self):
        with self.assertRaises(ImportError_):
            load_text(svg("<title>nothing here</title>"))

    def test_a_non_svg_root_is_refused(self):
        with self.assertRaises(ImportError_):
            load_text("<html><body/></html>")

    def test_broken_xml_is_refused(self):
        with self.assertRaises(ImportError_):
            load_text("<svg><rect")

    def test_text_is_reported_rather_than_silently_dropped(self):
        im = load_text(svg('<rect x="0" y="0" width="5" height="5"/>'
                           '<text x="1" y="1">hello</text>'))
        self.assertTrue(any("text" in w for w in im.warnings))

    def test_an_unknown_extension_is_refused(self):
        with self.assertRaises(ImportError_):
            importer.load("/tmp/nothing.eps")


class TestSvgInputThatIsNotRead(unittest.TestCase):
    """Input the importer cannot follow is reported or refused, never dropped."""

    def test_a_transform_that_is_not_read_is_reported(self):
        for transform in ("matrix(2,0,0,2)", "scale(2", "scal(2)", "translate(10mm,0)"):
            with self.subTest(transform=transform):
                art = load_text(svg(f'<rect transform="{transform}" x="10" y="10" width="20" height="20"/>'))
                self.assertTrue(any("transform" in w and transform in w for w in art.warnings), art.warnings)

    def test_a_transform_that_is_read_is_not_reported(self):
        art = load_text(svg('<rect transform="translate(5, 5) scale(2) rotate(10 1 1)" '
                            'x="10" y="10" width="20" height="20"/>'))
        self.assertFalse(any("transform" in w for w in art.warnings), art.warnings)

    def test_a_clip_path_attribute_is_reported(self):
        art = load_text(svg('<clipPath id="c"><rect width="10" height="10"/></clipPath>'
                            '<rect clip-path="url(#c)" width="90" height="90"/>'))
        self.assertTrue(any("clip-path" in w for w in art.warnings), art.warnings)

    def test_deep_nesting_is_refused(self):
        depth = importer.MAX_SVG_DEPTH + 10
        body = "<g>" * depth + '<rect width="10" height="10"/>' + "</g>" * depth
        with self.assertRaisesRegex(ImportError_, "nested"):
            load_text(svg(body))

    def test_coordinates_that_are_not_finite_are_refused(self):
        for body in ('<rect transform="matrix(1e400 0 0 1 0 0)" width="10" height="10"/>',
                     '<rect x="1e999" width="10" height="10"/>'):
            with self.subTest(body=body), self.assertRaisesRegex(ImportError_, "finite"):
                load_text(svg(body))


class TestDxf(unittest.TestCase):

    def _dxf(self, entities, extra_header=""):
        return ("  0\nSECTION\n  2\nHEADER\n" + extra_header
                + "  0\nENDSEC\n  0\nSECTION\n  2\nENTITIES\n"
                + entities + "  0\nENDSEC\n  0\nEOF\n")

    def test_a_line(self):
        im = load_text(self._dxf(
            "  0\nLINE\n 10\n0.0\n 20\n0.0\n 11\n10.0\n 21\n0.0\n"),
            suffix=".dxf")
        self.assertEqual(len(im.paths), 1)
        self.assertEqual(len(im.paths[0].points), 2)

    def test_a_closed_polyline_with_bulges_round_trips_its_size(self):
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        dxf = template.write_dxf(None, grid)
        im = load_text(dxf, suffix=".dxf")
        self.assertEqual(len(im.paths), grid.count)
        for p in im.paths:
            xs = [x for x, _ in p.points]
            ys = [y for _, y in p.points]
            self.assertAlmostEqual(max(xs) - min(xs), 63.0, delta=0.06)
            self.assertAlmostEqual(max(ys) - min(ys), 88.0, delta=0.06)

    def test_insunits_inches_are_converted(self):
        im = load_text(self._dxf(
            "  0\nLINE\n 10\n0.0\n 20\n0.0\n 11\n1.0\n 21\n0.0\n",
            extra_header="  9\n$INSUNITS\n 70\n1\n"), suffix=".dxf")
        xs = [x for x, _ in im.paths[0].points]
        self.assertAlmostEqual(max(xs) - min(xs), 25.4, places=3)
        self.assertIn("inches", im.scale_note)

    def test_missing_insunits_is_assumed_mm_and_said_so(self):
        im = load_text(self._dxf(
            "  0\nLINE\n 10\n0.0\n 20\n0.0\n 11\n1.0\n 21\n0.0\n"),
            suffix=".dxf")
        self.assertIn("millimeters assumed", im.scale_note)

    def test_an_lwpolyline_bulge_curves_the_segment_after_its_vertex(self):
        # Group 42 is written only for a vertex that has a bulge, here the
        # second one, so only the segment from (10, 0) to (10, 10) curves.
        im = load_text(self._dxf(
            "  0\nLWPOLYLINE\n 90\n3\n 70\n0\n"
            " 10\n0.0\n 20\n0.0\n"
            " 10\n10.0\n 20\n0.0\n 42\n1.0\n"
            " 10\n10.0\n 20\n10.0\n"), suffix=".dxf")
        top = max(y for _, y in im.paths[0].points)
        points = [(x, top - y) for x, y in im.paths[0].points]
        self.assertEqual(points[:2], [(0.0, 0.0), (10.0, 0.0)])
        self.assertAlmostEqual(max(x for x, _ in points), 15.0, places=2)

    def test_a_bad_number_in_a_polyline_is_refused(self):
        for entities in (
                "  0\nLWPOLYLINE\n 70\n0\n 10\nabc\n 20\n0.0\n 10\n5.0\n 20\n0.0\n",
                "  0\nPOLYLINE\n 70\n0\n  0\nVERTEX\n 10\nabc\n 20\n0.0\n"
                "  0\nVERTEX\n 10\n5.0\n 20\n0.0\n  0\nSEQEND\n",
                "  0\nLINE\n 10\n0.0\n 20\nabc\n 11\n10.0\n 21\n0.0\n"):
            with self.subTest(entities=entities[:20]), self.assertRaisesRegex(ImportError_, "abc"):
                load_text(self._dxf(entities), suffix=".dxf")

    def test_insunits_meters_and_feet_are_converted(self):
        for code, mm in ((6, 1000.0), (2, 304.8)):
            with self.subTest(code=code):
                im = load_text(self._dxf(
                    "  0\nLINE\n 10\n0.0\n 20\n0.0\n 11\n0.1\n 21\n0.0\n",
                    extra_header=f"  9\n$INSUNITS\n 70\n{code}\n"), suffix=".dxf")
                xs = [x for x, _ in im.paths[0].points]
                self.assertAlmostEqual(max(xs) - min(xs), mm / 10, places=3)

    def test_an_unknown_insunits_code_is_named(self):
        im = load_text(self._dxf(
            "  0\nLINE\n 10\n0.0\n 20\n0.0\n 11\n1.0\n 21\n0.0\n",
            extra_header="  9\n$INSUNITS\n 70\n99\n"), suffix=".dxf")
        self.assertIn("unknown $INSUNITS 99", im.scale_note)

    def test_a_file_with_no_entities_section_is_refused(self):
        with self.assertRaises(ImportError_):
            load_text("  0\nSECTION\n  2\nHEADER\n  0\nENDSEC\n  0\nEOF\n",
                      suffix=".dxf")

    def test_an_empty_entities_section_is_refused(self):
        with self.assertRaises(ImportError_):
            load_text(self._dxf(""), suffix=".dxf")

    def test_a_circle_is_round(self):
        im = load_text(self._dxf(
            "  0\nCIRCLE\n 10\n50.0\n 20\n50.0\n 40\n20.0\n"), suffix=".dxf")
        pts = im.paths[0].points
        cx = sum(x for x, _ in pts) / len(pts)
        cy = sum(y for _, y in pts) / len(pts)
        for x, y in pts:
            self.assertAlmostEqual(math.hypot(x - cx, y - cy), 20.0,
                                   delta=0.06)


class TestFlatteningIsFineEnough(unittest.TestCase):
    """Points on the curve is not the same as a smooth curve.

    Every curve test here originally checked that the sampled points lie
    on the true shape, which stays true no matter how few of them there
    are. A mutation that coarsened the flattening by 40000x passed the
    whole suite: the cards would have been visibly polygonal and nothing
    would have objected. What matters is the sag between consecutive
    points, which is the error the blade actually follows.
    """

    def _max_sag(self, points, center, radius):
        worst = 0.0
        pts = list(points) + [points[0]]
        for a, b in zip(pts, pts[1:]):
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            worst = max(worst, radius - math.dist(mid, center))
        return worst

    def test_an_svg_circle_is_flattened_below_the_tolerance(self):
        im = load_text(svg('<circle cx="50" cy="50" r="20"/>'))
        sag = self._max_sag(im.paths[0].points, (50.0, 50.0), 20.0)
        self.assertLessEqual(sag, template.CHORD_TOLERANCE_MM * 1.5,
                             f"chords sag {sag:.4f} mm")

    def test_an_svg_arc_is_flattened_below_the_tolerance(self):
        im = load_text(svg('<path d="M30,50 A20,20 0 0 1 70,50"/>'))
        pts = im.paths[0].points
        worst = 0.0
        for a, b in zip(pts, pts[1:]):
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            worst = max(worst, 20.0 - math.dist(mid, (50.0, 50.0)))
        self.assertLessEqual(worst, template.CHORD_TOLERANCE_MM * 1.5,
                             f"chords sag {worst:.4f} mm")

    def test_an_svg_cubic_is_not_one_straight_line(self):
        im = load_text(svg('<path d="M0,50 C0,0 100,0 100,50"/>'))
        self.assertGreater(len(im.paths[0].points), 12)

    def test_a_dxf_bulge_is_flattened_below_the_tolerance(self):
        # A rounded card corner: 3 mm radius, a quarter turn.
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        im = load_text(template.write_dxf(None, grid), suffix=".dxf")
        card = im.paths[0]
        xs = [x for x, _ in card.points]
        ys = [y for _, y in card.points]
        cx, cy = max(xs) - 3.0, min(ys) + 3.0        # a corner arc center
        on_arc = [p for p in card.points
                  if p[0] > cx - 1e-9 and p[1] < cy + 1e-9]
        self.assertGreater(len(on_arc), 3, "corner is barely flattened")
        worst = 0.0
        for a, b in zip(on_arc, on_arc[1:]):
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            worst = max(worst, 3.0 - math.dist(mid, (cx, cy)))
        self.assertLessEqual(worst, template.CHORD_TOLERANCE_MM * 1.5,
                             f"corner chords sag {worst:.4f} mm")

    def test_a_dxf_circle_is_flattened_below_the_tolerance(self):
        body = ("  0\nSECTION\n  2\nENTITIES\n"
                "  0\nCIRCLE\n 10\n50.0\n 20\n50.0\n 40\n20.0\n"
                "  0\nENDSEC\n  0\nEOF\n")
        im = load_text(body, suffix=".dxf")
        pts = im.paths[0].points
        cx = sum(x for x, _ in pts) / len(pts)
        cy = sum(y for _, y in pts) / len(pts)
        sag = self._max_sag(pts, (cx, cy), 20.0)
        self.assertLessEqual(sag, template.CHORD_TOLERANCE_MM * 1.5,
                             f"chords sag {sag:.4f} mm")


class TestCutByColor(unittest.TestCase):
    """Studio's cut-by-line-color, which is how one file carries both
    cut lines and print-only guides."""

    SAMPLE = svg(
        '<g stroke="#ff0000">'
        '<rect x="10" y="10" width="20" height="20"/>'
        '<rect x="40" y="10" width="20" height="20"/></g>'
        '<rect x="10" y="40" width="20" height="20" stroke="black"/>'
        '<rect x="40" y="40" width="20" height="20" '
        'style="stroke:#F00;fill:none"/>')

    def setUp(self):
        self.im = load_text(self.SAMPLE)

    def test_colors_are_counted(self):
        self.assertEqual(self.im.colors(), {"#ff0000": 3, "#000000": 1})

    def test_a_group_stroke_is_inherited(self):
        self.assertEqual(self.im.colors()["#ff0000"], 3)

    def test_spellings_of_one_color_compare_equal(self):
        for spelling in ("red", "#f00", "#FF0000", "rgb(255,0,0)"):
            with self.subTest(spelling=spelling):
                self.assertEqual(len(self.im.only(spelling).paths), 3)

    def test_a_style_attribute_stroke_is_read(self):
        # The fourth rect declares its stroke in `style`, not `stroke`.
        self.assertEqual(len(self.im.only("#ff0000").paths), 3)

    def test_selecting_keeps_only_that_color(self):
        self.assertEqual(len(self.im.only("black").paths), 1)

    def test_an_absent_color_is_refused_and_lists_what_is_there(self):
        with self.assertRaises(ImportError_) as ctx:
            self.im.only("blue")
        self.assertIn("#ff0000", str(ctx.exception))

    def test_selection_does_not_disturb_the_geometry(self):
        red = self.im.only("red")
        for p in red.paths:
            xs = [x for x, _ in p.points]
            self.assertAlmostEqual(max(xs) - min(xs), 20.0, places=3)

    def test_normalization(self):
        self.assertEqual(importer.normalize_color("#F00"), "#ff0000")
        self.assertEqual(importer.normalize_color("RED"), "#ff0000")
        self.assertEqual(importer.normalize_color("rgb(0, 128, 0)"),
                         "#008000")
        self.assertEqual(importer.normalize_color(None), "")


class TestFormatsAgree(unittest.TestCase):
    """What the SVG/DXF comparison does and does not establish.

    It is tempting to call this "two independent parsers agreeing", and
    that overstates it. A second path only buys something it if does not
    share an assumption with the first, and these share two:

    * both files are written by `template.py` from the same rectangles, so
      the literal corner coordinates are the same numbers twice. Their
      agreement shows the writers and readers round-trip, not that the
      numbers are right.
    * both arc flatteners pick their segment count with the same formula,
      `ceil(sweep / 2*acos(1 - tol/r))`, so they sample identical angles.

    That second one is why the agreement is *exactly* zero rather than
    nearly zero, and exact agreement between supposedly separate
    computations is the tell that they are not separate.

    What it does establish is narrower and still worth having: the SVG
    endpoint-to-center arc conversion and the DXF bulge-to-center
    conversion are genuinely different derivations, and they put the arc
    in the same place. Absolute scale is confirmed elsewhere, by a third
    party - `test_sheet.TestEndToEnd` renders a PDF with `rsvg-convert`
    and measures it, which is the only check here that does not go through
    this project's own arithmetic.
    """

    def test_svg_and_dxf_round_trip_to_the_same_geometry(self):
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        paths = template.cut_paths(grid)
        a = load_text(template.write_svg(None, grid, paths), suffix=".svg")
        b = load_text(template.write_dxf(None, grid), suffix=".dxf")
        self.assertEqual(len(a.paths), len(b.paths))
        for va, vb in zip(a.bounds, b.bounds):
            self.assertAlmostEqual(va, vb, places=2)

    def test_the_two_arc_derivations_put_the_corner_in_the_same_place(self):
        """The part of the comparison that is a real cross-check.

        SVG arcs arrive endpoint-parameterized and are converted to a
        center by the spec's implementation notes; DXF arcs arrive as a
        bulge and are converted by a chord-perpendicular offset. Different
        derivations, and they have to agree.
        """
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        paths = template.cut_paths(grid)
        a = load_text(template.write_svg(None, grid, paths), suffix=".svg")
        b = load_text(template.write_dxf(None, grid), suffix=".dxf")
        for pa, pb in list(zip(a.paths, b.paths))[:2]:
            for pt in pa.points:
                nearest = min(math.dist(pt, q) for q in pb.points)
                self.assertLess(nearest, 0.01)

    def test_the_absolute_scale_rests_on_an_outside_measurement(self):
        """A guard on the claim, not on the code.

        If the end-to-end render test ever disappears, this project has no
        confirmation of absolute size that does not come from its own
        arithmetic, and the SVG/DXF agreement would be the only thing left
        looking like one.
        """
        import tests.test_sheet as ts
        self.assertTrue(
            hasattr(ts.TestEndToEnd,
                    "test_a_correct_sheet_is_accepted_to_sub_pixel_accuracy"),
            "the only outside measurement of absolute scale has gone")


class TestImportedJobsAreVerified(unittest.TestCase):
    """An imported file gets the same checks as a generated layout."""

    def _import(self):
        grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        return load_text(template.write_dxf(None, grid), suffix=".dxf")

    def test_an_imported_job_builds_and_passes(self):
        j = job_mod.build(sheet="Letter", portrait=False,
                          preset_name="Plain paper test",
                          imported=self._import())
        self.assertEqual(j.blocked, [])
        self.assertEqual(j.grid.engine, "imported")

    def test_the_liveness_probes_still_run_on_an_import(self):
        j = job_mod.build(sheet="Letter", portrait=False,
                          preset_name="Plain paper test",
                          imported=self._import())
        self.assertEqual(j.liveness_failures, [])

    def test_the_summary_says_it_was_imported(self):
        j = job_mod.build(sheet="Letter", portrait=False,
                          preset_name="Plain paper test",
                          imported=self._import())
        self.assertEqual(dict(j.summary())["Source"], "imported file")

    def test_geometry_outside_the_marks_is_still_refused(self):
        # An import is the case where the geometry is least trusted, so the
        # in-bounds check has to apply to it.
        im = load_text(svg('<rect x="2" y="2" width="20" height="20"/>',
                           w="279.4mm", h="215.9mm",
                           viewbox="0 0 279.4 215.9"), suffix=".svg")
        j = job_mod.build(sheet="Letter", portrait=False,
                          preset_name="Plain paper test", imported=im)
        self.assertTrue(j.blocked)


if __name__ == "__main__":
    unittest.main()


class TestPdfImport(unittest.TestCase):
    """Studio's PDF import: a page's vectors, text as outlines, at true size."""

    @staticmethod
    def box(path):
        xs, ys = zip(*path.points)
        return min(xs), min(ys), max(xs) - min(xs)

    def require_poppler(self):
        try:
            import gi
            gi.require_version("Poppler", "0.18")
        except (ImportError, ValueError):
            self.skipTest("Poppler's GLib bindings are needed to read a PDF")

    def make_pdf(self, folder, pages=1):
        # Drawn with Cairo at exact millimeters: rsvg-convert's PDFs carry a
        # 0.998 scale in the page itself, which would hide an importer error.
        try:
            import cairo
        except ImportError:
            self.skipTest("pycairo is needed to make a test PDF")
        self.require_poppler()
        pdf = pathlib.Path(folder, "art.pdf")
        mm = 72 / 25.4
        surface = cairo.PDFSurface(str(pdf), 100 * mm, 80 * mm)
        context = cairo.Context(surface)
        context.scale(mm, mm)
        for page in range(pages):
            context.rectangle(10 + page * 20, 10, 30, 20)
            context.set_line_width(0.3)
            context.stroke()
            context.show_page()
        surface.finish()
        return pdf

    def test_one_page_imports_at_true_size(self):
        with tempfile.TemporaryDirectory() as folder:
            drawing = importer.load(self.make_pdf(folder))
        self.assertEqual(len(drawing.paths), 1)
        x, _, width = self.box(drawing.paths[0])
        self.assertAlmostEqual(x, 10, delta=0.002)
        self.assertAlmostEqual(width, 30, delta=0.002)
        self.assertAlmostEqual(drawing.page_size_mm[0], 100, delta=0.01)
        self.assertTrue(drawing.scale_note.startswith("PDF page"))

    def test_a_multi_page_pdf_asks_which_page(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf = self.make_pdf(folder, pages=2)
            with self.assertRaises(importer.InkscapePageRequired) as asked:
                importer.load(pdf)
            self.assertEqual((asked.exception.count, asked.exception.kind), (2, "PDF"))
            second = importer.load(pdf, page=2)
        self.assertAlmostEqual(self.box(second.paths[0])[0], 30, delta=0.002)
        self.assertIn("PDF page 2 of 2", second.scale_note)

    def test_illustrator_files_with_pdf_compatibility_import(self):
        import shutil
        with tempfile.TemporaryDirectory() as folder:
            ai = pathlib.Path(folder, "art.ai")
            shutil.copy(self.make_pdf(folder), ai)
            drawing = importer.load(ai)
            self.assertAlmostEqual(self.box(drawing.paths[0])[0], 10, delta=0.002)
            self.assertTrue(drawing.scale_note.startswith("Illustrator page"))
            legacy = pathlib.Path(folder, "old.ai")
            legacy.write_bytes(b"%!PS-Adobe-3.0\n")
            with self.assertRaisesRegex(ValueError, "PDF Compatible"):
                importer.load(legacy)

    def test_eps_imports_through_ghostscript(self):
        import shutil
        if not shutil.which("gs"):
            self.skipTest("Ghostscript is needed to read EPS")
        self.require_poppler()
        mm = 72 / 25.4
        with tempfile.TemporaryDirectory() as folder:
            eps = pathlib.Path(folder, "art.eps")
            eps.write_text(f"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 283 227\n"
                           f"%%HiResBoundingBox: 0 0 {100 * mm:.4f} {80 * mm:.4f}\n"
                           f"newpath {10 * mm} {50 * mm} moveto {30 * mm} 0 rlineto 0 {20 * mm} rlineto "
                           f"{-30 * mm} 0 rlineto closepath 0.3 setlinewidth stroke showpage\n")
            drawing = importer.load(eps)
        x, _, width = self.box(drawing.paths[0])
        self.assertAlmostEqual(x, 10, delta=0.01)
        self.assertAlmostEqual(width, 30, delta=0.01)
        self.assertTrue(drawing.scale_note.startswith("EPS"))

    def test_missing_poppler_says_what_to_install(self):
        with mock.patch.dict("sys.modules", {"gi": None}):
            with self.assertRaisesRegex(ValueError, "Install Poppler"):
                importer.load(pathlib.Path("art.pdf"))


class TestRealWorldSvgSyntax(unittest.TestCase):
    """Real-world SVG exports from Inkscape, Illustrator, Figma, Affinity, and SVGO."""

    def test_compact_arc_flags_and_implicit_repeated_arcs(self):
        # 1-inch (25.4 mm) circular token as exported by SVGO/Figma/Illustrator.
        explicit = load_text(svg(
            '<path d="M50,37.3a12.7,12.7 0 11-25.4,0a12.7,12.7 0 1125.4,0z"/>'))
        repeated = load_text(svg(
            '<path d="M50,37.3a12.7,12.7 0 11-25.4,0 12.7,12.7 0 1125.4,0z"/>'))
        for drawing in (explicit, repeated):
            self.assertEqual(len(drawing.paths), 1)
            path = drawing.paths[0]
            self.assertTrue(path.closed)
            x0, y0, x1, y1 = drawing.bounds
            self.assertAlmostEqual(x1 - x0, 25.4, delta=0.05)
            self.assertAlmostEqual(y1 - y0, 25.4, delta=0.05)
            self.assertGreater(math.dist(path.points[0], path.points[-1]), 1e-6)

    def test_compact_arc_flags_immediately_before_decimal_or_sign(self):
        drawing = load_text(svg('<path d="M10,10 A10,10 0 01.5,20"/>'))
        pts = drawing.paths[0].points
        self.assertAlmostEqual(pts[0][0], 10.0, places=4)
        self.assertAlmostEqual(pts[-1][0], 0.5, places=4)
        self.assertAlmostEqual(pts[-1][1], 20.0, places=4)

    def test_invalid_arc_flag_and_junk_token_are_refused(self):
        for bad in ('M0,0 A10,10 0 2 1 20,0', 'M0,0 @ 10,10', 'M0,0 L10,0 Z 20,20'):
            with self.subTest(d=bad), self.assertRaises(ImportError_):
                load_text(svg(f'<path d="{bad}"/>'))

    def test_command_after_closepath_starts_from_subpath_origin(self):
        drawing = load_text(svg('<path d="M10,10 L20,10 L20,20 Z L30,30"/>'))
        self.assertEqual(len(drawing.paths), 2)
        self.assertTrue(drawing.paths[0].closed)
        self.assertFalse(drawing.paths[1].closed)
        self.assertEqual(drawing.paths[1].points, ((10.0, 10.0), (30.0, 30.0)))

    def test_duplicate_closing_vertex_and_zero_length_shapes_are_cleaned(self):
        drawing = load_text(svg(
            '<path d="M10,10 L20,10 L20,20 L10,10 Z"/>'
            '<polygon points="30,10 40,10 40,20 30,10"/>'
            '<rect x="0" y="0" width="0" height="20"/>'
            '<rect x="0" y="0" width="-5" height="20"/>'
            '<line x1="5" y1="5" x2="5" y2="5"/>'
            '<path d="M5,5 L5,5 Z"/>'))
        self.assertEqual(len(drawing.paths), 2)
        self.assertEqual(len(drawing.paths[0].points), 3)
        self.assertEqual(len(drawing.paths[1].points), 3)

    def test_shape_attribute_units_and_percentages(self):
        drawing = load_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100MM" height="50MM" viewBox="0 0 100 50">'
            '<rect x="10px" y="10px" width="50%" height="50%" rx=""/>'
            '<circle cx="50%" cy="50%" r="10px"/>'
            '</svg>')
        self.assertEqual(len(drawing.paths), 2)
        rx0, ry0, rx1, ry1 = (
            min(x for x, _ in drawing.paths[0].points),
            min(y for _, y in drawing.paths[0].points),
            max(x for x, _ in drawing.paths[0].points),
            max(y for _, y in drawing.paths[0].points),
        )
        self.assertAlmostEqual((rx0, ry0, rx1, ry1)[0], 10.0, places=3)
        self.assertAlmostEqual(rx1 - rx0, 50.0, places=3)
        self.assertAlmostEqual(ry1 - ry0, 25.0, places=3)
        with self.assertRaises(ImportError_):
            load_text(svg('<rect x="10em" y="0" width="10" height="10"/>'))

    def test_single_declared_dimension_with_viewbox_scales_proportionally(self):
        drawing = load_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="210mm" viewBox="0 0 210 297">'
            '<rect x="20" y="30" width="50" height="40"/></svg>')
        self.assertEqual(drawing.page_size_mm, (210.0, 297.0))
        self.assertEqual(drawing.bounds, (20.0, 30.0, 70.0, 70.0))

    def test_extended_colors_and_stroke_none_normalization(self):
        self.assertEqual(importer.normalize_color("orange"), "#ffa500")
        self.assertEqual(importer.normalize_color("rebeccapurple"), "#663399")
        self.assertEqual(importer.normalize_color("rgb(100%, 0%, 0%)"), "#ff0000")
        self.assertEqual(importer.normalize_color("rgba(0, 128, 255, 0.5)"), "#0080ff")
        self.assertEqual(importer.normalize_color("rgba(255, 0, 0, 0)"), "transparent")
        self.assertEqual(importer.normalize_color("#ff0000ff"), "#ff0000")
        self.assertEqual(importer.normalize_color("#ff000000"), "transparent")
        drawing = load_text(svg(
            '<rect x="10" y="10" width="10" height="10" fill="orange"/>'
            '<rect x="30" y="10" width="10" height="10" fill="purple" stroke="none"/>'
            '<rect x="50" y="10" width="10" height="10" stroke="rgb(100%, 0%, 0%)" fill="none"/>'))
        self.assertEqual(drawing.colors(), {"(none)": 2, "#ff0000": 1})
        self.assertEqual(len(drawing.only("none").paths), 2)
        self.assertEqual(len(drawing.only("(none)").paths), 2)
        self.assertEqual(len(drawing.only("red").paths), 1)

    def test_internal_css_style_rules_cascade_and_hide_elements(self):
        art = load_text(svg(
            '<defs><style type="text/css"><![CDATA['
            '.cls-1 { fill: none; stroke: #ed1c24; stroke-miterlimit: 10; }'
            '.cls-2 { fill: #00aeef; stroke: blue; }'
            '.hidden { display: none; }'
            '#special { stroke: #00ff00 !important; }'
            ']]></style></defs>'
            '<circle class="cls-1" cx="30" cy="30" r="10"/>'
            '<rect class="cls-2" x="50" y="20" width="20" height="20" stroke="black"/>'
            '<rect id="special" class="cls-1" x="20" y="60" width="15" height="15" style="stroke: #000000"/>'
            '<rect class="hidden" x="70" y="70" width="10" height="10"/>'))
        self.assertEqual(art.warnings, [])
        self.assertEqual(len(art.paths), 3)
        self.assertEqual(art.paths[0].stroke, "#ed1c24")
        self.assertEqual(art.paths[0].fill, "none")
        self.assertEqual(art.paths[1].stroke, "#0000ff")
        self.assertEqual(art.paths[1].fill, "#00aeef")
        self.assertEqual(art.paths[2].stroke, "#00ff00")

    def test_unsupported_css_still_warns(self):
        """PASSES ON BASE: pins existing behavior. Before this merge every <style> rule warned; now that simple
        rules are applied, this keeps the rules the importer still cannot interpret warning as before."""
        for css in (
                '@media print { .a { display: none; } }',
                '.parent .child { stroke: red; }',
                '.moved { transform: translate(10px, 0); }'):
            with self.subTest(css=css):
                art = load_text(svg(
                    f'<style>{css}</style><rect class="a moved" x="10" y="10" width="20" height="20"/>'))
                self.assertTrue(any("uses CSS" in w for w in art.warnings), art.warnings)


class TestDamagedNumbers(unittest.TestCase):
    """Values that overflow are refused as import errors, which both windows show."""

    def test_svg_values_too_large_to_compute_are_refused(self):
        rect = '<rect x="10" y="10" width="20" height="20"/>'
        self.assertEqual(len(load_text(svg(f'<g transform="scale(1e3)">{rect}</g>')).paths), 1)
        with self.assertRaisesRegex(ImportError_, "scale that is too large"):
            load_text(svg(f'<g transform="scale(1e200)">{rect}</g>'))
        for w in ("-100mm", "1e999mm"):
            with self.subTest(width=w), self.assertRaisesRegex(ImportError_, "page size"):
                load_text(svg(rect, w=w))

    def test_an_overlong_color_channel_is_clamped(self):
        self.assertEqual(importer.normalize_color("rgb(300, 20,30)"), "#ff141e")
        self.assertEqual(importer.normalize_color(f"rgb({'9' * 400} 20 30)"), "#ff141e")

    def test_an_infinite_dxf_polyline_flag_leaves_the_line_open(self):
        def load(flag):
            points = "".join(f"0\nVERTEX\n10\n{x}\n20\n{y}\n" for x, y in ((0, 0), (9, 0), (9, 9)))
            return load_text(f"0\nSECTION\n2\nENTITIES\n0\nPOLYLINE\n70\n{flag}\n{points}0\nSEQEND\n0\nENDSEC\n0\nEOF\n",
                             ".dxf").paths[0].closed
        self.assertTrue(load("1"))
        self.assertFalse(load("1e999"))

    def test_long_damaged_attributes_are_read_in_linear_time(self):
        # Each of these took minutes or more: the patterns that read them rescanned the text from every character.
        # A child process, so a regression fails here instead of hanging the run.
        code = """if True:
            import io
            from cutline import importer
            n = 200_000
            read = 0
            for attribute in (f'transform="{"a" * n}"', f'transform="{"a(" * n}"', f'style="fill:x{" " * n}y"',
                              f'stroke="rgb(1{" " * n}1{" " * n}x"'):
                read += len(importer.load_svg(io.BytesIO(
                    f'<svg xmlns="http://www.w3.org/2000/svg"><path {attribute} d="M0 0L9 9"/></svg>'.encode())).paths)
            read += len(importer.load_svg(io.BytesIO(('<svg xmlns="http://www.w3.org/2000/svg"><style>' + "/* " * n
                                          + '</style><path d="M0 0L9 9"/></svg>').encode())).paths)
            print(read)
            """
        done = subprocess.run([sys.executable, "-c", code], check=True, timeout=30, capture_output=True, text=True,
                              cwd=pathlib.Path(__file__).resolve().parent.parent)
        self.assertEqual(done.stdout.strip(), "5", "the path is read from every file")

    def test_entities_are_refused_in_utf16_without_a_byte_order_mark(self):
        plain = '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L9 9"/></svg>'
        entity = plain.replace("<svg", '<!DOCTYPE svg [<!ENTITY a "M0 0L9 9">]><svg').replace('d="M0 0L9 9"', 'd="&a;"')
        for encoding in ("utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                self.assertEqual(len(importer.load_svg(io.BytesIO(plain.encode(encoding))).paths), 1)
                with self.assertRaisesRegex(ImportError_, "entity"):
                    importer.load_svg(io.BytesIO(entity.encode(encoding)))

    def test_a_pdf_page_that_cannot_be_read_is_refused(self):
        try:
            import cairo  # noqa: F401
        except ImportError:
            self.skipTest("needs pycairo")
        document = mock.Mock()
        document.get_n_pages.return_value = 1
        document.get_page.return_value = None
        with mock.patch.object(importer, "_poppler_document", return_value=document), \
                self.assertRaisesRegex(ImportError_, "Could not read page 1 of damaged.pdf"):
            importer.load_pdf("damaged.pdf")
