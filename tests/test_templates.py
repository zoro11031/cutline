"""The written files, and the refusal path.

Coordinate locking is the whole point of these tests: an SVG whose header
disagrees with its viewBox, or a DXF with no units, will import at some
fraction of the right size and cut a sheet of slightly wrong cards.
"""

import json
import re
import tempfile
import unittest
import pathlib
from unittest import mock

from cutline import (geometry, graphtec, importer, job as job_mod, regmarks,
                         template, verify)
from cutline.graphtec import CutSettings


class TestExportUsesCheckedGeometry(unittest.TestCase):
    def test_imported_triangle_is_not_exported_as_its_bounding_rectangle(self):
        original = template.CutPath(((50, 50), (80, 50), (50, 80)), True, 'triangle')
        art = importer.Imported((original,), 279.4, 215.9, 'synthetic', 'mm')
        checked = job_mod.build(imported=art, offset_mm=(0, 0))
        self.assertFalse(checked.blocked)
        with tempfile.TemporaryDirectory() as temp:
            files = job_mod.write_templates(checked, 'triangle', folder=temp)
            for kind in ('svg', 'dxf'):
                loaded = importer.load(files[kind])
                self.assertEqual(len(loaded.paths), 1)
                self.assertEqual(set(loaded.paths[0].points), set(original.points))

    def test_explicit_radius_is_preserved_in_exports(self):
        checked = job_mod.build(radius_mm=8, offset_mm=(0, 0))
        self.assertFalse(checked.blocked)
        with tempfile.TemporaryDirectory() as temp:
            files = job_mod.write_templates(checked, 'radius', folder=temp)
            svg = files['svg'].read_text()
            self.assertIn('A 8 8', svg)
            self.assertEqual(checked.grid.card.radius_mm, 8)


class TestSvg(unittest.TestCase):

    def setUp(self):
        self.grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        self.paths = template.cut_paths(self.grid)
        self.svg = template.write_svg(None, self.grid, self.paths)

    def test_width_and_height_are_in_millimeters(self):
        self.assertIn('width="279.4mm"', self.svg)
        self.assertIn('height="215.9mm"', self.svg)

    def test_the_viewbox_is_the_same_numbers_so_one_unit_is_one_mm(self):
        m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', self.svg)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(float(m.group(1)), 279.4)
        self.assertAlmostEqual(float(m.group(2)), 215.9)

    def test_one_path_per_card(self):
        self.assertEqual(self.svg.count("<path"), self.grid.count)

    def test_cut_paths_are_stroked_and_unfilled(self):
        # A filled shape is a print job to Studio, not a cut.
        self.assertIn('fill="none"', self.svg)

    def test_the_cut_file_carries_no_registration_marks(self):
        # Marks are printed by the sheet, never cut. A mark in the cut file is
        # a mark the blade goes through.
        mk = regmarks.for_grid(self.grid)
        plain = template.write_svg(None, self.grid, self.paths, mk=mk,
                                  proof=False)
        self.assertNotIn("registration-marks", plain)

    def test_a_proof_does_carry_them_and_says_not_to_cut_it(self):
        mk = regmarks.for_grid(self.grid)
        proof = template.write_svg(None, self.grid, self.paths, mk=mk,
                                   proof=True)
        self.assertIn("registration-marks-DO-NOT-CUT", proof)
        self.assertIn("<rect", proof)

    def test_card_rectangles_land_on_the_grid_coordinates(self):
        # The first card's path must start at its top-left corner plus the
        # corner radius.
        first = self.grid.cards[0]
        expected = f"M {first.x + 3.0:.4f}".rstrip("0").rstrip(".")
        self.assertIn(expected.split()[1][:6], self.svg)

    def test_skipped_cards_are_omitted_from_cut_paths(self):
        svg_skip = template.write_svg(None, self.grid, self.paths, skip=(0,))
        self.assertEqual(svg_skip.count("<path"), self.grid.count - 1)

    def test_it_writes_to_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "t.svg"
            template.write_svg(path, self.grid, self.paths)
            self.assertTrue(path.is_file())
            self.assertIn("<svg", path.read_text())


class TestDxf(unittest.TestCase):

    def setUp(self):
        self.grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        self.dxf = template.write_dxf(None, self.grid)

    def test_imported_paths_match_golden_output(self):
        fixture = pathlib.Path(__file__).parent / "fixtures" / "golden" / "dxf_write" / "paths.json"
        case = json.loads(fixture.read_text())
        paths = [template.CutPath(tuple(map(tuple, points)), closed)
                 for closed, points in case["paths"]]
        grid = job_mod.build().grid
        self.assertEqual([grid.sheet_w_mm, grid.sheet_h_mm], case["sheet"])
        self.assertEqual(template.write_dxf(None, grid, paths=paths), case["dxf"])

    def test_units_are_declared_as_millimeters(self):
        self.assertIn("$INSUNITS", self.dxf)
        self.assertIn("$MEASUREMENT", self.dxf)
        # 4 is millimeters in the DXF units enumeration.
        idx = self.dxf.index("$INSUNITS")
        self.assertIn("4", self.dxf[idx:idx + 40])

    def test_cards_are_closed_polylines(self):
        self.assertEqual(self.dxf.count("POLYLINE"), self.grid.count)
        self.assertEqual(self.dxf.count("SEQEND"), self.grid.count)
        # 70 = 1 marks the polyline closed, so the last edge is cut too.
        # Count in ENTITIES only: $MEASUREMENT in the header is also " 70\n1".
        entities = self.dxf.split("ENTITIES", 1)[1]
        self.assertEqual(entities.count(" 70\n1\n"), self.grid.count)

    def test_corners_carry_a_bulge_not_separate_arcs(self):
        # LINE + ARC renders a visible sharp corner in Silhouette Studio; the
        # bulge-encoded polyline is what fixed that upstream.
        self.assertNotIn("\n  0\nARC\n", self.dxf)
        self.assertIn(" 42\n", self.dxf)
        self.assertIn(f"{template.BULGE_90:.6f}", self.dxf)

    def test_four_bulges_per_rounded_card(self):
        self.assertEqual(self.dxf.count(f"{template.BULGE_90:.6f}"),
                         4 * self.grid.count)

    def test_y_is_flipped_into_dxf_space(self):
        # Our top-left-origin y becomes a bottom-left-origin y, so the
        # topmost card ends up with the largest DXF y.
        # Only the ENTITIES section: the header's $EXTMAX also uses code 20.
        entities = self.dxf.split("ENTITIES", 1)[1]
        ys = [float(v) for v in re.findall(r"\n 20\n([-\d.]+)\n", entities)]
        top_card = min(c.y for c in self.grid.cards)
        self.assertAlmostEqual(max(ys), self.grid.sheet_h_mm - top_card,
                               delta=0.1)

    def test_square_mode_has_no_bulges(self):
        square = template.write_dxf(None, self.grid, template.SQUARE)
        self.assertNotIn(" 42\n", square)

    def test_cross_mode_emits_lines(self):
        cross = template.write_dxf(None, self.grid, template.CROSS)
        self.assertIn("LINE", cross)
        self.assertNotIn("POLYLINE", cross)

    def test_skipped_cards_are_omitted_from_dxf(self):
        dxf_skip = template.write_dxf(None, self.grid, skip=(0,))
        self.assertEqual(dxf_skip.count("POLYLINE"), self.grid.count - 1)


class TestJobBuilding(unittest.TestCase):

    def test_a_good_job_is_not_blocked(self):
        j = job_mod.build(preset_name="Plain paper test")
        self.assertEqual(j.blocked, [])
        self.assertTrue(j.ok)

    def test_an_over_long_mark_arm_blocks_the_job(self):
        j = job_mod.build(preset_name="Plain paper test",
                          mark_length_mm=regmarks.MAX_LENGTH_MM)
        self.assertTrue(j.blocked)

    def test_a_sheet_wider_than_the_cutter_is_caught(self):
        j = job_mod.build(sheet="Letter", portrait=False,
                          cutter="Silhouette Portrait 2",
                          preset_name="Plain paper test")
        self.assertTrue(any("cutter" in b.lower() for b in j.blocked))

    def test_the_centered_engine_is_the_eight_up_sheet(self):
        """What this workflow actually prints.

        A 16 mm margin would keep the grid clear of the marks by brute
        force and cost half the sheet. `cutline print-settings` gives the
        settings for eight on the same paper, and this engine assumes them.
        """
        j = job_mod.build(engine="centered", preset_name="Plain paper test")
        self.assertEqual((j.grid.cols, j.grid.rows), (4, 2))
        self.assertEqual(j.grid.count, 8)
        self.assertFalse(j.grid.portrait)

    def test_the_centered_engine_uses_card_maker_mark_geometry(self):
        """Three standard marks at 1.0 mm, not a fourth mark on a 0.5 mm
        line - the machine's thin limit, read off dark stock."""
        j = job_mod.build(engine="centered", preset_name="Plain paper test")
        self.assertEqual(j.marks.pattern, regmarks.THREE)
        self.assertAlmostEqual(j.marks.thickness_mm, 1.0)
        self.assertAlmostEqual(j.marks.inset_mm, 10.0)

    def test_centered_has_no_separate_legacy_pattern(self):
        with self.assertRaisesRegex(ValueError, 'unknown pattern'):
            job_mod.build(engine="centered", pattern='centered')

    def test_both_engines_put_the_cards_in_the_same_place(self):
        """The seamless bit: a centered card sheet and a template from
        the Card Maker layout have to be the same sheet."""
        a = job_mod.build(engine="scm", preset_name="Plain paper test")
        b = job_mod.build(engine="centered", preset_name="Plain paper test")
        self.assertEqual(len(a.grid.cards), len(b.grid.cards))
        worst = max(max(abs(p.x - q.x), abs(p.y - q.y))
                    for p, q in zip(a.grid.cards, b.grid.cards))
        self.assertLess(worst, 0.1, f"grids differ by {worst:.3f} mm")

    def test_summary_mentions_the_origin_shift(self):
        j = job_mod.build(preset_name="Plain paper test")
        labels = dict(j.summary())
        self.assertIn("Origin shift", labels)

    def test_passes_multiply_the_stream(self):
        one = job_mod.build(preset_name="Plain paper test", passes=1)
        three = job_mod.build(preset_name="Plain paper test", passes=3)
        self.assertGreater(len(three.stream), 2 * len(one.stream))
        self.assertAlmostEqual(three.cut_length_mm, one.cut_length_mm * 3,
                               places=3)

    def test_writes_all_three_files(self):
        j = job_mod.build(preset_name="Plain paper test")
        with tempfile.TemporaryDirectory() as tmp:
            written = job_mod.write_templates(j, "test", tmp)
            self.assertEqual(set(written), {"svg", "dxf", "proof"})
            for path in written.values():
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 0)


class TestVerificationRefuses(unittest.TestCase):
    """verify.py has to fail loudly on a stream that does not match."""

    def setUp(self):
        self.grid = geometry.scm_layout("Letter", "standard", False, 10.0)
        self.mk = regmarks.for_grid(self.grid)
        self.dev = graphtec.device_by_name("Silhouette Cameo 4")
        self.settings = CutSettings(force=20, speed=5, passes=1)
        self.paths = template.cut_paths(self.grid)
        self.job = graphtec.CutJob(
            self.dev, self.settings, origin_mm=self.mk.origin_mm,
            reg_width_mm=self.mk.reg_width_mm,
            reg_length_mm=self.mk.reg_length_mm,
            mark_shape_mm=(self.mk.length_mm, self.mk.thickness_mm))
        self.stream = self.job.stream(self.paths)

    def _check(self, stream, settings=None):
        return verify.expectations_met(stream, self.grid, self.mk,
                                       settings or self.settings, self.dev)

    def test_a_matching_stream_passes(self):
        ok, rows = self._check(self.stream)
        failed = [r.label for r in rows if not r.ok]
        self.assertTrue(ok, f"failed: {failed}")

    def test_captured_letter_scan_and_explicit_search_override(self):
        args = dict(origin_mm=(10, 10), reg_width_mm=259.4,
                    reg_length_mm=195.9, mark_shape_mm=(8.0264, 1))
        default = graphtec.CutJob(self.dev, self.settings, **args)
        self.assertIn(graphtec.frame(["TB123,3918,5188,118,118", "TB99"]),
                      default.stream(self.paths))
        override = graphtec.CutJob(self.dev, self.settings, search_mm=10, **args)
        self.assertIn(graphtec.frame("TB123,3918,5188,0,0"), override.stream(self.paths))

    def test_cameo_4_sets_the_standard_mat_before_searching_for_marks(self):
        commands = verify.decode(self.stream).commands
        self.assertEqual(commands[:5], ["TG1", "FN0", "TB50,0", "TB99", "TB52,2"])
        self.assertIn("TB123,3918,5188,118,118", commands)
        search = next(i for i, cmd in enumerate(commands) if cmd.startswith("TB123,"))
        self.assertEqual(commands[search-3:search],
                         [f"TB51,{graphtec.su(self.mk.length_mm)}", "TB53,20", "TB55,1"])
        for source, replaced, label in ((b"TG1", b"TG0", "registration mat setup"),
                                       (b"TB53,20", b"TB53,10", "registration mark dimensions")):
            with self.subTest(label=label):
                clean_ok, _ = self._check(self.stream)
                bad_ok, rows = self._check(self.stream.replace(source, replaced))
                self.assertTrue(clean_ok)
                self.assertFalse(bad_ok)
                self.assertTrue(any(r.label == label and not r.ok for r in rows))

    def test_a_different_force_is_caught(self):
        ok, rows = self._check(self.stream,
                               CutSettings(force=30, speed=5, passes=1))
        self.assertFalse(ok)
        self.assertTrue(any(r.label == "blade force" and not r.ok
                            for r in rows))

    def test_a_stream_without_the_preamble_is_caught(self):
        ok, rows = self._check(self.stream.replace(b"TB99\x03", b""))
        self.assertFalse(ok)
        self.assertTrue(any("preamble" in r.label and not r.ok for r in rows))

    def test_a_stream_built_on_the_wrong_origin_is_caught(self):
        # The failure mode this check exists for: the marks are found, the cut
        # runs, and every card is off by a constant 1 mm because the stream
        # was built against a different mark origin.
        wrong = graphtec.CutJob(
            self.dev, self.settings, origin_mm=(11.0, 10.0),
            reg_width_mm=self.mk.reg_width_mm,
            reg_length_mm=self.mk.reg_length_mm,
            mark_shape_mm=(self.mk.length_mm, self.mk.thickness_mm)).stream(self.paths)
        ok, rows = self._check(wrong)
        self.assertFalse(ok)
        self.assertTrue(any(r.label == "card position error" and not r.ok
                            for r in rows))

    def test_the_wrong_scan_window_is_caught(self):
        wrong = regmarks.marks(self.grid.sheet_w_mm, self.grid.sheet_h_mm,
                               inset_mm=25.0, length_mm=5.0)
        ok, rows = verify.expectations_met(self.stream, self.grid, wrong,
                                           self.settings, self.dev)
        self.assertFalse(ok)
        self.assertTrue(any("scan window" in r.label and not r.ok
                            for r in rows))

    def test_decode_recovers_the_settings(self):
        d = verify.decode(self.stream)
        self.assertEqual(d.force, 20)
        self.assertEqual(d.speed, 5)
        self.assertEqual(d.holder, 1)
        self.assertTrue(d.preamble_present)
        self.assertEqual(d.mark_type, "Cameo/Portrait")
        self.assertEqual(d.scan_command, "TB123")


class TestPresets(unittest.TestCase):

    def test_every_preset_declares_where_its_numbers_came_from(self):
        from cutline import presets
        for name, p in presets.all_presets().items():
            with self.subTest(preset=name):
                self.assertIn(p.origin, ("silhouette", "guide", "recovered",
                                         "derived", "measured"))

    def test_default_presets_are_the_starting_point_and_factory_materials(self):
        from cutline import presets
        bundled = dict(presets.BUILTIN_BY_NAME)
        bundled.update((preset.name, preset) for _, preset in presets._read_presets(presets.bundled_dir()))
        self.assertEqual({name for name, preset in bundled.items() if preset.origin != "silhouette"},
                         {presets.STARTING_NAME})
        self.assertEqual(bundled[presets.STARTING_NAME].origin, "guide")
        self.assertEqual(set(bundled), {presets.STARTING_NAME})

    def test_presets_build_valid_cut_settings(self):
        from cutline import presets
        dev = graphtec.device_by_name("Silhouette Cameo 4")
        for name, p in presets.all_presets().items():
            with self.subTest(preset=name):
                s = p.cut_settings().clamped(dev)
                self.assertGreaterEqual(s.force, 1)
                self.assertGreaterEqual(s.passes, 1)

    def test_the_card_presets_use_more_passes_than_the_paper_one(self):
        from cutline import presets
        card = presets.get("330 gsm black-core").cut_settings()
        paper = presets.get("Plain paper test").cut_settings()
        self.assertGreater(card.passes, paper.passes)
        self.assertGreater(card.force, paper.force)

    def test_speeds_are_inside_the_machine_range(self):
        # Silhouette's own database never exceeds 10; the community guide
        # uses 25 on a Cameo 5. Both are allowed to exist here - what is not
        # allowed is a speed the machine cannot take at all.
        from cutline import presets
        for name, p in presets.all_presets().items():
            with self.subTest(preset=name):
                self.assertGreaterEqual(p.settings.get("speed", 1), 1)
                self.assertLessEqual(p.settings.get("speed", 1), 30)

    def test_the_vendor_presets_match_the_vendor_file(self):
        # condition.csv is Silhouette's and is not vendored, so this only
        # runs where a Studio installation has been read. When it does run it
        # is the strongest check in the file: an `origin: silhouette` preset
        # must be what the vendor actually ships, not a remembered number.
        from cutline import materials, presets
        try:
            table = materials.by_name()
        except (FileNotFoundError, ValueError) as exc:
            self.skipTest(f"no Silhouette condition.csv available: {exc}")
        expected = {
            "Coverstock (Silhouette)": "Coverstock",
            "Cardstock (Silhouette)": "Cardstock",
            "Plain paper test": "Print Paper",
            "Pen, no blade": "Silhouette Sketch Pen",
        }
        for preset_name, material_name in expected.items():
            with self.subTest(preset=preset_name):
                m = table[material_name]
                s = presets.get(preset_name).settings
                self.assertEqual(s["force"], m.force)
                self.assertEqual(s["speed"], m.speed)
                self.assertEqual(s["passes"], m.passes)
                self.assertAlmostEqual(s["blade_diameter_mm"],
                                       m.blade_diameter_mm, places=3)
                if "depth" in s:
                    self.assertEqual(s["depth"], m.autoblade_depth)

    def test_the_pen_has_no_blade_offset_in_the_vendor_file(self):
        # The one place the vendor's data confirms a recovered protocol
        # value: FC is 0 for the pen and 18 for every blade.
        from cutline import materials
        try:
            table = materials.by_name()
        except (FileNotFoundError, ValueError) as exc:
            self.skipTest(str(exc))
        self.assertEqual(table["Silhouette Sketch Pen"].offset_su, 0)
        for name in ("Coverstock", "Cardstock", "Chipboard"):
            self.assertEqual(table[name].offset_su, 18)
            self.assertAlmostEqual(table[name].blade_diameter_mm, 0.9,
                                   places=3)

    def test_a_guide_preset_matches_the_published_starting_point(self):
        from cutline import presets
        s = presets.get("Cameo 4 starting point").settings
        self.assertEqual((s["force"], s["speed"], s["depth"], s["passes"]),
                         (25, 25, 7, 1))
        start = presets.get("Card Maker starting point").settings
        self.assertEqual((start["force"], start["speed"], start["depth"], start["passes"]),
                         (25, 25, 7, 1))

    def test_card_maker_reference_preset_matches_guide(self):
        from cutline import presets
        ref = presets.get("Card Maker reference (cardstock + laminate)")
        self.assertEqual((ref.settings["force"], ref.settings["speed"],
                          ref.settings["depth"], ref.settings["passes"]),
                         (33, 25, 7, 4))
        self.assertEqual(ref.origin, "guide")
        self.assertEqual(presets.get("cardstock + laminate"), ref)


class TestFailedExport(unittest.TestCase):
    def test_a_failed_export_keeps_the_old_file(self):
        j = job_mod.build(card="standard", sheet="letter")
        with tempfile.TemporaryDirectory() as folder:
            for write, name in ((template.write_svg, "old.svg"), (template.write_dxf, "old.dxf")):
                target = pathlib.Path(folder) / name
                target.write_text("old")
                extra = (j.paths,) if write is template.write_svg else ()
                with self.subTest(name=name):
                    # The disk fills up as the new file is moved into place.
                    with mock.patch("cutline.files.os.replace", side_effect=OSError(28, "No space left on device")), \
                            self.assertRaises(OSError):
                        write(target, j.grid, *extra)
                    self.assertEqual(target.read_text(), "old")
                    write(target, j.grid, *extra)
                    self.assertGreater(len(importer.load(target).paths), 0)


if __name__ == "__main__":
    unittest.main()
