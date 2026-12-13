"""Tests for Milestone 3 design tools: named layers, cut-by-layer, guides, and slicing."""

from pathlib import Path
import tempfile
import unittest

from cutline import actions, design_tools, editor_model as model, job


# The Craft apps' tool keys: StencilCraft's reference (Freehand N, Knife K,
# Eraser E), else Illustrator's defaults (V Selection, A Direct Selection,
# P Pen, T Type, M Rectangle, L Ellipse, \ Line, R Rotate, S Scale,
# I Eyedropper, H Hand, Z Zoom). Tools with neither keep the key they had,
# unless it is now taken (Measure had M).
CRAFT_TOOL_KEYS = {
    "Select": "V", "Point Edit": "A", "Polygon": "P", "Type": "T", "Rectangle": "M", "Ellipse": "L",
    "Line": "\\", "Freehand": "N", "Eraser": "E", "Knife": "K", "Eyedropper": "I", "Hand": "H", "Zoom": "Z",
    "Rounded rectangle": "U", "Regular Polygon": "G", "Curve": "C", "Arc": "", "Smooth Freehand": "",
    "Measure": "",
}
GTK_ONLY_TOOL_KEYS = {"Transform": "", "Rotate": "R", "Scale": "S"}


class TestToolKeys(unittest.TestCase):
    def test_qt_tools_take_the_craft_keys(self):
        self.assertEqual({tool.name: tool.shortcut for tool in design_tools.WORKSPACE_TOOLS}, CRAFT_TOOL_KEYS)

    def test_gtk_tools_take_the_same_keys(self):
        self.assertEqual({tool.name: tool.shortcut for tool in design_tools.GTK_TOOLS},
                         {**CRAFT_TOOL_KEYS, **GTK_ONLY_TOOL_KEYS})

    def test_no_key_picks_two_tools_and_every_key_picks_its_tool(self):
        """PASSES ON BASE: the old keys met this too. It is the rule the new keys must keep,
        and fails when two tools share a key."""
        for tools, keys in ((design_tools.WORKSPACE_TOOLS, design_tools.WORKSPACE_KEYS),
                            (design_tools.GTK_TOOLS, design_tools.GTK_TOOL_KEYS)):
            named = [tool.shortcut for tool in tools if tool.shortcut]
            self.assertEqual(len(named), len(set(named)))
            self.assertEqual({chr(code): tools[index].name for code, index in keys.items()},
                             {tool.shortcut: tool.name for tool in tools if tool.shortcut})

    def test_the_transform_tool_says_where_its_handles_are_without_a_key(self):
        transform = next(tool for tool in design_tools.GTK_TOOLS if tool.name == "Transform")
        self.assertEqual(transform.tooltip.splitlines()[0], "Transform")
        self.assertIn("Select (V)", transform.hint)


class TestDesignTools(unittest.TestCase):
    def test_named_layers_and_cut_by_layer_in_send(self):
        cut_box = model.Shape("Rectangle", 20, 20, 60, 40, layer="Outer Cut")
        crease_line = model.Shape("Line", 50, 20, 0, 40, layer="Score Line", action="Score")
        perforation = model.Shape("Line", 20, 40, 60, 0, layer="Perforation")
        project = model.Project(279.4, 215.9, (cut_box, crease_line, perforation))

        # Check artwork() assigns the layer to CutPaths
        art = project.artwork(action=model.ALL_ACTIONS)
        self.assertEqual(len(art.paths), 3)

        layer_groups = actions.group_paths(art.paths, "layer")
        self.assertIn("Outer Cut", layer_groups)
        self.assertIn("Score Line", layer_groups)
        self.assertIn("Perforation", layer_groups)

        # Build checked job by layer
        assignments = (
            actions.Assignment("Outer Cut", "Plain paper test"),
            actions.Assignment("Score Line", "Plain paper test"),
            actions.Assignment("Perforation", "Plain paper test"),
        )
        plan = job.build(imported=art, send_mode="layer", assignments=assignments, registration=False)
        self.assertFalse(plan.blocked)
        self.assertEqual(len(plan.action_groups), 3)

    def test_layer_persists_through_save_and_reopen(self):
        shape = model.Shape("Rounded rectangle", 30, 30, 40, 30, layer="Kiss Cut")
        project = model.Project(279.4, 215.9, (shape,))

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "layers.scc-template"
            model.save_project(target, project)
            reopened = model.load_project(target)

        self.assertEqual(len(reopened.shapes), 1)
        self.assertEqual(reopened.shapes[0].layer, "Kiss Cut")

    def test_guides_persist_and_snap_move_respects_them(self):
        shape = model.Shape("Rectangle", 20, 20, 40, 30)
        project = model.Project(279.4, 215.9, (shape,), guides=(("h", 60.0), ("v", 100.0)))

        # Move shape near the vertical guide at x=100
        # shape is currently at x=20, width=40 (right edge at 60).
        # Move right by 38 mm -> right edge would be at 98 mm.
        # Tolerance is 3 mm -> should snap right edge exactly to guide at 100 mm (dx = 40 mm).
        dx, dy = model.snap_move((shape,), (0,), 38, 0, project.width, project.height, tolerance=3, guides=project.guides)
        self.assertEqual(dx, 40.0)
        self.assertEqual(dy, 0)

        # Move shape near the horizontal guide at y=60
        # shape top is at y=20. Move down by 38 mm -> top would be at 58 mm.
        # Should snap top edge to 60 mm (dy = 40 mm).
        dx, dy = model.snap_move((shape,), (0,), 0, 38, project.width, project.height, tolerance=3, guides=project.guides)
        self.assertEqual(dx, 0)
        self.assertEqual(dy, 40.0)

        # Save and reopen guides
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "guides.scc-template"
            model.save_project(target, project)
            reopened = model.load_project(target)

        self.assertEqual(reopened.guides, (("h", 60.0), ("v", 100.0)))

    def test_knife_slices_shape_into_independent_pieces(self):
        rect = model.Shape("Rectangle", 20, 20, 60, 40, stroke="#0000ff", layer="Border")
        # Slice vertically at x=40
        pieces = model.slice_shape(rect, (40, 10), (40, 70))
        self.assertEqual(len(pieces), 2)

        # Both pieces retain original properties (stroke, layer, action)
        self.assertEqual(pieces[0].stroke, "#0000ff")
        self.assertEqual(pieces[0].layer, "Border")
        self.assertEqual(pieces[1].stroke, "#0000ff")
        self.assertEqual(pieces[1].layer, "Border")

        # Bounds of the two pieces
        b0 = model.bounds((pieces[0],))
        b1 = model.bounds((pieces[1],))
        self.assertAlmostEqual(b0.w, 20.0, places=3)
        self.assertAlmostEqual(b1.w, 40.0, places=3)
        self.assertAlmostEqual(b0.h, 40.0, places=3)
        self.assertAlmostEqual(b1.h, 40.0, places=3)

        # Cut line that misses does not slice
        miss = model.slice_shape(rect, (100, 10), (100, 70))
        self.assertEqual(len(miss), 1)
        self.assertEqual(miss[0], rect)

    def test_knife_slices_shape_with_hole(self):
        outside = model.Shape("Rectangle", 20, 20, 60, 60)
        inside = model.Shape("Rectangle", 35, 35, 30, 30)
        compound, _ = model.modify_selection((outside, inside), (0, 1), "Make Compound Path")
        ring = compound[0]

        # Slice through the center
        halves = model.slice_shape(ring, (50, 10), (50, 90))
        self.assertEqual(len(halves), 2)
        for half in halves:
            self.assertTrue(half.closed)
            # Center of each half is solid, but the previous hole region is open
            self.assertFalse(model.hit(half, (50, 50), 0))


class TestDroppedFiles(unittest.TestCase):
    """Files dropped on the canvas go to the command that already handles them."""

    def test_each_kind_goes_to_its_command(self):
        from cutline import design_tools
        drop = design_tools.sort_drop([Path("a.SVG"), Path("b.dxf"), Path("c.studio3"),
                                       Path("d.png"), Path("e.JPEG"), Path("f.webp")])
        self.assertEqual(drop.refusal, "")
        self.assertIsNone(drop.project)
        self.assertEqual([p.name for p in drop.artwork], ["a.SVG", "b.dxf", "c.studio3"])
        self.assertEqual([p.name for p in drop.images], ["d.png", "e.JPEG", "f.webp"])
        self.assertEqual(drop.notice, "")

    def test_a_project_dropped_alone_opens(self):
        from cutline import design_tools
        drop = design_tools.sort_drop([Path("deck.scc-template")])
        self.assertEqual(drop.project, Path("deck.scc-template"))
        self.assertEqual((drop.artwork, drop.images, drop.refusal), ((), (), ""))

    def test_unsupported_files_are_skipped_and_named(self):
        from cutline import design_tools
        drop = design_tools.sort_drop([Path("notes.txt"), Path("a.svg"), Path("scan.cdr")])
        self.assertEqual([p.name for p in drop.artwork], ["a.svg"])
        self.assertEqual([p.name for p in drop.skipped], ["notes.txt", "scan.cdr"])
        self.assertIn("notes.txt", drop.notice)
        self.assertIn("scan.cdr", drop.notice)
        self.assertEqual(drop.refusal, "")


class TestZoomPercent(unittest.TestCase):
    def test_one_hundred_percent_is_actual_size(self):
        from cutline.design_tools import zoom_percent
        self.assertEqual(zoom_percent(96 / 25.4), 100)
        self.assertEqual(zoom_percent(2 * 96 / 25.4), 200)
        self.assertEqual(zoom_percent(144 / 25.4, dpi=144), 100)
        self.assertEqual(zoom_percent(0.0001), 1)


class TestGridLines(unittest.TestCase):
    def test_square_grid_has_majors_every_spacing_and_minors_between(self):
        from cutline.design_tools import grid_lines
        lines = grid_lines(20, 10, 5, divisions=5)
        verticals = [line for line in lines if line[0][0] == line[1][0]]
        self.assertEqual(len(verticals), 19)
        self.assertEqual([line[0][0] for line in verticals if line[2]], [5, 10, 15])

    def test_isometric_lines_stay_on_the_page_at_sixty_degrees(self):
        import math
        from cutline.design_tools import grid_lines
        lines = grid_lines(50, 40, 10, style="isometric")
        self.assertTrue(lines)
        for (x1, y1), (x2, y2), _ in lines:
            for x, y in ((x1, y1), (x2, y2)):
                self.assertTrue(-1e-9 <= x <= 50 + 1e-9 and -1e-9 <= y <= 40 + 1e-9)
            if y1 != y2:
                self.assertAlmostEqual(abs(math.degrees(math.atan2(y2 - y1, x2 - x1))) % 180 in (60.0, 120.0) or
                                       round(abs(math.degrees(math.atan2(y2 - y1, x2 - x1))), 6) in (60.0, 120.0), True)

    def test_degenerate_grids_draw_nothing(self):
        from cutline.design_tools import grid_lines
        self.assertEqual(grid_lines(0, 10, 5), [])
        self.assertEqual(grid_lines(10, 10, 0), [])


class TestRulerGuides(unittest.TestCase):
    def test_guides_are_added_moved_and_removed_by_dropping_them_off_the_page(self):
        from cutline.design_tools import guide_at, place_guide
        guides = place_guide((), None, "h", 50, 200, 100)
        self.assertEqual(guides, (("h", 50),))
        guides = place_guide(guides, None, "v", 120.123456, 200, 100)
        self.assertEqual(guides[1], ("v", 120.1235))
        self.assertEqual(guide_at(guides, (5, 51), 2), 0)
        self.assertEqual(guide_at(guides, (121, 5), 2), 1)
        self.assertIsNone(guide_at(guides, (60, 60), 2))
        guides = place_guide(guides, 0, "h", 70, 200, 100)
        self.assertEqual(guides[0], ("h", 70))
        self.assertEqual(place_guide(guides, 0, "h", -3, 200, 100), (("v", 120.1235),))
        self.assertEqual(place_guide(guides, None, "v", 250, 200, 100), guides, "a new guide dropped off the page is not added")


class TestHandles(unittest.TestCase):
    def test_radius_handle_sits_on_the_top_edge_and_drags_to_a_radius(self):
        from cutline.design_tools import radius_at, radius_handle
        card = model.Shape("Rounded rectangle", 10, 20, 60, 80, radius=3)
        self.assertEqual(radius_handle((card,), (0,)), (13, 20))
        self.assertIsNone(radius_handle((model.Shape("Rectangle"),), (0,)))
        self.assertIsNone(radius_handle((card, card), (0, 1)))
        self.assertEqual(radius_at(card, (18, 25)), 8)
        self.assertEqual(radius_at(card, (500, 25)), 30, "no more than half the short side")
        self.assertEqual(radius_at(card, (0, 25)), 0)

    def test_stretch_factor_follows_one_axis(self):
        from cutline.design_tools import stretch_factor
        self.assertEqual(stretch_factor((50, 10), (75, 99), (0, 10), 0), 1.5)
        self.assertEqual(stretch_factor((5, 10), (5, 30), (5, 10), 1), 1)


class TestBasicShapes(unittest.TestCase):
    def test_every_basic_shape_is_a_closed_path_filling_its_box(self):
        from cutline.design_tools import BASIC_SHAPES, basic_shape
        for name in BASIC_SHAPES:
            with self.subTest(name=name):
                shape = basic_shape(name, 200, 100)
                self.assertEqual((shape.kind, shape.closed, shape.name), ("Path", True, name))
                xs, ys = zip(*shape.points)
                self.assertEqual((min(xs), max(xs), min(ys), max(ys)), (0, 1, 0, 1))
                self.assertAlmostEqual(shape.x + shape.width / 2, 100)
                self.assertAlmostEqual(shape.y + shape.height / 2, 50)
                self.assertGreater(model.bounds((shape,)).w, 0)
                self.assertTrue(shape.paths()[0].closed)

    def test_star_has_ten_points_and_heart_is_smooth(self):
        from cutline.design_tools import basic_shape
        self.assertEqual(len(basic_shape("Star", 200, 100).points), 10)
        self.assertGreater(len(basic_shape("Heart", 200, 100).points), 60)


class RulerScaleTests(unittest.TestCase):
    def test_ticks_and_labels_widen_as_the_view_zooms_out(self):
        self.assertEqual(design_tools.ruler_scale("mm", 10), (1.0, 1, 5))
        self.assertEqual(design_tools.ruler_scale("mm", 1), (1.0, 10, 50))
        unit_mm, step, label = design_tools.ruler_scale("in", 4)
        self.assertEqual((unit_mm, step, label), (25.4, 0.125, 0.5))
        self.assertEqual(design_tools.ruler_scale("mm", 0.001)[1:], (200, 500), "the widest steps cap the search")


class TestStatusLine(unittest.TestCase):
    """Design's one-line status bar while the notice over the canvas shows a message."""

    def test_one_line_shows_as_itself_and_several_as_a_count(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        self.assertEqual(design_tools.status_line("Saved."), "Saved.")
        self.assertEqual(design_tools.status_line("First.\n\nSecond.\nThird."), "3 notes")
        self.assertEqual(design_tools.status_line(""), "")

    def test_notes_are_counted_and_a_one_line_message_is_itself(self):
        notes = "First note.\n\nSecond note.\nThird note.\nFourth note."
        self.assertEqual(design_tools.status_line(notes, kind="import"), "4 import notes")
        self.assertEqual(design_tools.status_line("Only note.", kind="import"), "1 import note")
        self.assertEqual(design_tools.status_line("One.\nTwo."), "2 notes")
        self.assertEqual(design_tools.status_line("  Saved design.svg.  "), "Saved design.svg.")
        self.assertEqual(design_tools.status_line(""), "")
        self.assertEqual(design_tools.status_line("\n \n", kind="import"), "")
        for text in (notes, "One.\nTwo.", "Saved."):
            self.assertNotIn("\n", design_tools.status_line(text))
