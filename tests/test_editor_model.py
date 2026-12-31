from dataclasses import replace
import json
import pathlib
import tempfile
import unittest

from cutline import actions, editor_model, job, path_edit, regmarks, sticker_assets
from tests.test_sticker_print import make_image


def _encoded_png():
    import base64
    with tempfile.TemporaryDirectory() as folder:
        target = pathlib.Path(folder) / 'art.png'
        make_image(target)
        return base64.b64encode(target.read_bytes()).decode('ascii')


_PNG = _encoded_png()


class TestScaleSelection(unittest.TestCase):
    def test_scales_selected_objects_about_the_anchor(self):
        rounded = editor_model.Shape("Rounded rectangle", 20, 30, 40, 30, radius=5, rotation=30, group=1)
        line = editor_model.Shape("Line", 80, 20, -10, 0, group=1)
        other = editor_model.Shape("Ellipse", 30, 70)
        shapes = (rounded, line, other)
        scaled = editor_model.scale_selection(shapes, (0, 1), (10, 20), 2)
        self.assertEqual(scaled, (replace(rounded, x=30, y=40, width=80, height=60, radius=10),
                                  replace(line, x=150, width=-20), other))
        self.assertIs(editor_model.scale_selection(shapes, (0, 1), (10, 20), 1), shapes)

    def test_rejects_nonpositive_and_nonfinite_factors(self):
        shapes = (editor_model.Shape("Rectangle", 10, 10, 20, 30),)
        for factor in (0, -1, float("inf"), float("nan")):
            with self.subTest(factor=factor):
                with self.assertRaisesRegex(ValueError, "Drag away from the opposite corner"):
                    editor_model.scale_selection(shapes, (0,), (0, 0), factor)

    def test_editable_coordinate_and_size_limits(self):
        limit = editor_model.SHAPE_LIMIT
        shape = editor_model.Shape("Rounded rectangle", limit / 2, 10, limit / 2, 30, radius=5)
        scaled, = editor_model.scale_selection((shape,), (0,), (0, 0), 2)
        self.assertEqual((scaled.x, scaled.width), (limit, limit))

        for field in ("x", "width"):
            with self.subTest(field=field):
                beyond = replace(shape, **{field: limit / 2 + 1})
                with self.assertRaisesRegex(ValueError, "outside the editable size or coordinate range"):
                    editor_model.scale_selection((beyond,), (0,), (0, 0), 2)

    def test_minimum_dimensions_for_closed_shapes_and_lines(self):
        rectangle = editor_model.Shape("Rectangle", 10, 10, 0.2, 20)
        line = editor_model.Shape("Line", 10, 10, -0.2, 0)
        for shape in (rectangle, line):
            with self.subTest(kind=shape.kind):
                scaled, = editor_model.scale_selection((shape,), (0,), (0, 0), 0.5)
                self.assertEqual(abs(scaled.width), 0.1)
                with self.assertRaisesRegex(ValueError, "too small to scale further"):
                    editor_model.scale_selection((shape,), (0,), (0, 0), 0.25)


class TestEditorModel(unittest.TestCase):
    def test_page_orientation_turns_objects_from_the_orientation_page_setup_opened_with_in_either_order(self):
        portrait = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 10, 20, 30, 40),))
        landscape, turned = replace(portrait, width=279.4, height=215.9), editor_model.rotate_page(portrait, True)
        orient = editor_model.page_orientation
        # Change first, then tick: the tick turns them; unticking turns them back and keeps the page.
        project, flag = orient(portrait, False, False, True, False)
        self.assertEqual((project, flag), (landscape, False))
        project, flag = orient(project, False, True, True, flag)
        self.assertEqual((project, flag), (turned, True))
        self.assertEqual(orient(project, False, False, True, flag), (landscape, False))
        # Tick first, then change: turned into landscape, back again into portrait.
        self.assertEqual(orient(portrait, True, True, True, False), (portrait, False))
        project, flag = orient(portrait, False, True, True, False)
        self.assertEqual((project, flag), (turned, True))
        self.assertEqual(orient(project, True, True, True, flag), (portrait, False))
        # Opened in landscape: portrait is the turn, counter-clockwise.
        self.assertEqual(orient(landscape, True, True, False, False), (editor_model.rotate_page(landscape, False), True))
        square = replace(portrait, width=200, height=200)
        self.assertEqual(orient(square, False, True, True, False), (square, False))
        far = replace(portrait, shapes=(editor_model.Shape("Rectangle", 900, -990, 30, 40),))
        with self.assertRaises(ValueError):
            orient(replace(far, width=279.4, height=215.9), False, True, True, False)

    def test_page_turn_remembers_the_opening_orientation_through_edits_undo_and_redo(self):
        portrait = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 10, 20, 30, 40),))
        history = editor_model.History(portrait)
        turn = editor_model.PageTurn(history.current, history)

        def choose(as_portrait, ticked):
            history.commit(turn.apply(history.current, as_portrait, ticked))
            turn.record(history.current)

        choose(False, False)
        landscape = history.current
        choose(False, True)
        turned = history.current
        self.assertEqual(turned, editor_model.rotate_page(portrait, True))
        # Undo the tick, the box still ticked, then Portrait: the objects are as they were, not turned back past it.
        history.undo()
        self.assertIs(history.current, landscape)
        choose(True, True)
        self.assertEqual(history.current, portrait)
        # Turned again, then an edit: unticking still turns them back.
        choose(False, True)
        turned_again = history.current
        moved = turned_again.shapes[0]
        history.commit(replace(history.current, shapes=(replace(moved, x=moved.x + 1),)))
        choose(False, False)
        self.assertEqual((history.current.width, history.current.shapes[0].rotation), (279.4, 0))
        # Undo the untick and the edit: the turned project brings its turn back, so Portrait turns back.
        history.undo()
        history.undo()
        self.assertIs(history.current, turned_again)
        choose(True, True)
        self.assertEqual(history.current, portrait)

    def test_page_turn_after_undo_takes_the_turn_of_the_project_it_was_edited_from(self):
        portrait = editor_model.Project(215.9, 279.4, (editor_model.Shape("Rectangle", 10, 20, 30, 40),))

        def session(before_open=None):
            history = editor_model.History(portrait)
            if before_open:
                before_open(history)
            turn = editor_model.PageTurn(history.current, history)

            def choose(as_portrait, ticked):
                history.commit(turn.apply(history.current, as_portrait, ticked))
                turn.record(history.current)
            return history, choose

        def nudge(history):
            moved = history.current.shapes[0]
            history.commit(replace(history.current, shapes=(replace(moved, x=moved.x + 1),)))

        def state(history):
            return history.current.width > history.current.height, history.current.shapes[0].rotation

        # A: turned, undone back to the opening page, an edit, then Landscape with the box still ticked: turned.
        history, choose = session()
        choose(False, False)
        choose(False, True)
        history.undo()
        history.undo()
        nudge(history)
        choose(False, True)
        self.assertEqual(state(history), (True, 90))
        # B: an edit made before the turn, then the turn undone and done again: turned once.
        history, choose = session()
        nudge(history)
        choose(False, True)
        history.undo()
        choose(False, True)
        self.assertEqual(state(history), (True, 90))
        # C: an edit from before Page Setup opened, then the turn undone past nothing it knows: turned once.
        history, choose = session(before_open=nudge)
        choose(False, True)
        history.undo()
        history.undo()
        choose(False, True)
        self.assertEqual(state(history), (True, 90))
        # E: untick undone (turned again), an edit, then Portrait unticked turns back; Landscape ticked turns once.
        history, choose = session()
        choose(False, True)
        choose(False, False)
        history.undo()
        nudge(history)
        choose(True, False)
        self.assertEqual(state(history), (False, 0))
        choose(False, True)
        self.assertEqual(state(history), (True, 90))

    def test_page_rotation_repositions_geometry_and_swaps_dimensions(self):
        shape = editor_model.Shape("Rectangle", 30, 40, 20, 10, holder=2, line_style="dashed")
        project = editor_model.Project(200, 100, (shape,))
        turned = editor_model.rotate_page(project, True)
        self.assertEqual((turned.width, turned.height), (100, 200))
        self.assertEqual(editor_model.bounds(turned.shapes), editor_model.geometry.Rect(50, 30, 10, 20))
        self.assertEqual(editor_model.rotate_page(turned, False), project)
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "holder.scc-template"
            editor_model.save_project(target, turned)
            self.assertEqual(editor_model.load_project(target), turned)

    def test_smart_snap_uses_nearby_edges_and_leaves_distant_moves_alone(self):
        shapes = (editor_model.Shape("Rectangle", 10, 10, 10, 10),
                  editor_model.Shape("Rectangle", 40, 40, 10, 10))
        self.assertEqual(editor_model.snap_move(shapes, (0,), 19.5, 19, 200, 100, 2), (20, 20))
        self.assertEqual(editor_model.snap_move(shapes, (0,), 17, 17, 200, 100, 2), (17, 17))

    def test_offset_keeps_the_source_and_refuses_shapes_that_cannot_be_offset(self):
        shape = editor_model.Shape("Rectangle", 30, 40, 20, 10, holder=2)
        expanded = editor_model.offset_shape(shape, 2.0)
        inset = editor_model.offset_shape(shape, -2.0)
        self.assertEqual(editor_model.bounds((expanded,)), editor_model.geometry.Rect(28, 38, 24, 14))
        self.assertEqual(editor_model.bounds((inset,)), editor_model.geometry.Rect(32, 42, 16, 6))
        self.assertEqual(expanded.holder, 2)
        with self.assertRaisesRegex(ValueError, "too large"):
            editor_model.offset_shape(shape, -6.0)
        with self.assertRaisesRegex(ValueError, "closed shape"):
            editor_model.offset_shape(editor_model.Shape("Line"), 2.0)

    def test_offset_copies_adds_one_copy_per_closed_shape_and_selects_them(self):
        shapes = (editor_model.Shape("Rectangle", 30, 40, 20, 10),
                  editor_model.Shape("Line", 0, 0, 10, 0),
                  editor_model.Shape("Ellipse", 80, 40, 20, 20))
        result, selected = editor_model.offset_copies(shapes, (0, 1, 2), 2.0)
        self.assertEqual(result[:3], shapes)
        self.assertEqual(len(result), 5)
        self.assertEqual(tuple(selected), (3, 4))
        self.assertEqual(editor_model.bounds((result[3],)), editor_model.geometry.Rect(28, 38, 24, 14))

    def test_internal_offset_always_insets_whatever_the_sign(self):
        shape = editor_model.Shape("Rectangle", 30, 40, 20, 10)
        for distance in (2.0, -2.0):
            with self.subTest(distance=distance):
                result, _ = editor_model.offset_copies((shape,), (0,), distance, internal=True)
                self.assertEqual(editor_model.bounds((result[1],)), editor_model.geometry.Rect(32, 42, 16, 6))

    def test_preview_shapes_are_what_an_operation_adds_or_moves(self):
        from cutline import transforms
        shapes = (editor_model.Shape("Rectangle", 30, 40, 20, 10), editor_model.Shape("Ellipse", 80, 40, 20, 20))
        cases = {
            "offset adds": (editor_model.offset_copies(shapes, (0,), 2.0), 1),
            "grid adds": (editor_model.replicate(shapes, (0,), 2, 2, 1, 1), 3),
            "nest moves": (transforms.nest_selection(shapes, (0, 1), "cut", (0, 0, 200, 200)), None),
        }
        for name, (result, count) in cases.items():
            with self.subTest(name):
                after = editor_model.operation_shapes(result)
                made = editor_model.preview_shapes(shapes, after)
                self.assertTrue(made)
                self.assertTrue(all(shape in after for shape in made))
                if count is not None:
                    self.assertEqual(made, after[len(shapes):])
                    self.assertEqual(len(made), count)
        self.assertEqual(editor_model.preview_shapes(shapes, shapes), (), "nothing changed, nothing to preview")
        self.assertEqual(editor_model.preview_shapes(shapes, tuple(replace(s) for s in shapes)), (),
                         "an equal copy is not a change")

    def test_operation_shapes_reads_every_result_form(self):
        shapes = (editor_model.Shape("Rectangle"),)
        self.assertEqual(editor_model.operation_shapes(shapes), shapes)
        self.assertEqual(editor_model.operation_shapes((shapes, (0,))), shapes)
        self.assertEqual(editor_model.operation_shapes((shapes, (0,), ())), shapes)
        self.assertEqual(editor_model.operation_shapes(()), ())

    def test_offset_copies_needs_a_closed_shape(self):
        with self.assertRaisesRegex(ValueError, "Select a closed shape"):
            editor_model.offset_copies((editor_model.Shape("Line"),), (0,), 2.0)
        with self.assertRaisesRegex(ValueError, "Select a closed shape"):
            editor_model.offset_copies((editor_model.Shape("Rectangle"),), (), 2.0)

    def test_shapes_go_through_the_checked_job_pipeline(self):
        shapes = tuple(editor_model.Shape(kind, x=40 + i * 47)
                       for i, kind in enumerate(editor_model.KINDS))
        design = editor_model.artwork(shapes, 279.4, 215.9)
        self.assertEqual([p.closed for p in design.paths], [True, True, True, False])
        self.assertEqual(design.bounds, (40, 45, 221, 75))
        checked = job.build(imported=design, preset_name="Plain paper test")
        self.assertEqual(checked.blocked, [])

    def test_project_round_trip_preserves_signed_line_dimensions(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "design.scc-template"
            shape = editor_model.Shape("Line", x=60, y=40, width=-10, height=0)
            editor_model.write_project(target, [shape], 279.4, 215.9)
            self.assertEqual(editor_model.read_project(target, 279.4, 215.9), (shape,))
            with self.assertRaisesRegex(ValueError, "size and orientation"):
                editor_model.read_project(target, 215.9, 279.4)

    def test_incomplete_project_shape_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "design.scc-template"
            target.write_text('{"version":1,"page_mm":[279.4,215.9],"shapes":[{"kind":"Line"}]}')
            with self.assertRaisesRegex(ValueError, "Invalid template shape"):
                editor_model.read_project(target, 279.4, 215.9)

    def test_v1_opens_on_the_saved_page_with_editable_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'old.scc-template'
            target.write_text(json.dumps(dict(version=1, page_mm=[210,297], shapes=[
                dict(kind='Rectangle', x=30, y=35, width=20, height=15, radius=3)])))
            setup = editor_model.Registration.from_marks(regmarks.marks(210,297))
            project = editor_model.load_project(target, legacy_registration=setup)
            self.assertEqual(project, editor_model.Project(210,297,(
                editor_model.Shape('Rectangle', x=30, y=35, width=20, height=15),), setup))

    def test_v2_preserves_page_marks_and_transformed_paths(self):
        setup = editor_model.Registration(10,8.0264,1,'three')
        shape = editor_model.Shape('Path', x=40, y=45, width=20, height=10,
                                   points=((0,0),(1,1)), closed=False,
                                   rotation=90, flip_x=True, action='Score')
        project = editor_model.Project(279.4,215.9,(shape,),setup)
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'design.scc-template'
            editor_model.save_project(target,project)
            saved = json.loads(target.read_text())
            self.assertEqual(saved['version'], 2)
            self.assertTrue({'holder', 'line_style', 'line_width_mm'}.isdisjoint(saved['objects'][0]))
            reopened = editor_model.load_project(target)
        self.assertEqual(reopened, project)
        path, = reopened.artwork('Score').paths
        self.assertEqual(path.points, ((55,60),(45,40)))
        self.assertFalse(path.closed)
        self.assertEqual(reopened.artwork().paths, ())

    def test_history_coalesces_a_drag_snapshot_and_clears_redo_after_an_edit(self):
        def project(x):
            return editor_model.Project(279.4,215.9,(editor_model.Shape('Rectangle',x=x),))

        history = editor_model.History(project(20))
        history.commit(project(35))
        history.commit(project(35))
        history.undo()
        self.assertEqual(history.current,project(20))
        history.redo()
        self.assertEqual(history.current,project(35))
        history.undo()
        history.commit(project(60))
        history.redo()
        self.assertEqual(history.current,project(60))

    def test_import_preserves_millimeters_and_stops_on_partial_svg(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'drawing.svg'

            def write(extra):
                target.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" '
                                  'height="50mm" viewBox="0 0 200 100">'
                                  '<line x1="20" y1="50" x2="100" y2="50"/>' + extra + '</svg>')

            write('')
            shapes, scale = editor_model.import_shapes(target)
            self.assertEqual(shapes[0].path().points, ((10,25),(50,25)))
            self.assertIn('0.5',scale)
            write('<text x="30" y="40">missing contour</text>')
            with self.assertRaisesRegex(ValueError,'unsupported element'):
                editor_model.import_shapes(target)

    def test_each_review_contains_one_visible_action(self):
        objects = tuple(editor_model.Shape('Rectangle',x=x, y=45, action=action, visible=visible)
                        for x, action, visible in ((40,'Cut',True),(95,'Score',True),
                                                   (150,'Cut',False),(200,'None',True)))
        project = editor_model.Project(279.4,215.9,objects)
        for action, x in (('Cut',40),('Score',95)):
            with self.subTest(action=action):
                design = project.artwork(action)
                self.assertEqual(design.bounds,(x,45,x+40,75))
                result = job.build(imported=design, preset_name='Plain paper test', offset_mm=(0,0))
                self.assertFalse(result.blocked)
                self.assertEqual(len(result.paths),1)


    def test_opening_old_v2_shape_supplies_optional_color_and_mat_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / 'old.scc-template'
            base = editor_model.Shape('Rectangle', x=25)
            editor_model.save_project(path, editor_model.Project(279.4, 215.9, (base,)))
            doc = json.loads(path.read_text())
            del doc['objects'][0]['fill'], doc['objects'][0]['stroke'], doc['objects'][0]['group'], doc['mat']
            path.write_text(json.dumps(doc))
            self.assertEqual(editor_model.load_project(path).shapes, (base,))
            self.assertEqual(editor_model.load_project(path).mat, 'auto')

    def test_spacing_and_align_use_transformed_edges(self):
        shapes = (editor_model.Shape('Rectangle', x=20, y=60, width=15, height=10, rotation=90),
                  editor_model.Shape('Rectangle', x=60, y=50, width=20, height=20),
                  editor_model.Shape('Rectangle', x=105, y=40, width=25, height=30))
        moved = editor_model.align(shapes, (0, 1, 2), 'Align Top')
        self.assertEqual([editor_model.bounds((s,)).y for s in moved], [40, 40, 40])
        moved = editor_model.align(shapes, (0, 1, 2), 'Space Horizontally')
        a, b, c = [editor_model.bounds((s,)) for s in moved]
        self.assertAlmostEqual(b.x - a.x2, c.x - b.x2)
        self.assertEqual((moved[0], moved[2]), (shapes[0], shapes[2]))

    def test_replicate_moves_selection_as_a_unit_with_physical_spacing(self):
        shapes = (editor_model.Shape('Rectangle', x=20, y=30, width=40, height=30),
                  editor_model.Shape('Ellipse', x=80, y=35, width=10, height=10))
        result = editor_model.replicate(shapes, (0, 1), 2, 2, 5, 7)
        self.assertEqual(len(result), 8)
        self.assertEqual([(s.x, s.y) for s in result[2:]], [(95, 30), (155, 35),
                         (20, 67), (80, 72), (95, 67), (155, 72)])
        self.assertEqual([s.kind for s in result[2:]], ['Rectangle', 'Ellipse'] * 3)

    def test_a_selection_box_touches_an_outline_it_holds_or_crosses(self):
        touched = editor_model.touched
        rect, line = editor_model.Shape("Rectangle", 20, 20, 30, 30), editor_model.Shape("Line", 70, 35, 30, 0)
        self.assertTrue(touched(rect, 10, 10, 60, 60), "held whole")
        self.assertTrue(touched(rect, 10, 10, 25, 25), "one corner inside the box")
        self.assertTrue(touched(rect, 30, 10, 40, 25), "an edge crosses the box, no corner in it")
        self.assertTrue(touched(rect, 30, 10, 40, 60), "the box runs right through it")
        self.assertFalse(touched(rect, 25, 25, 45, 45), "drawn inside it, reaching none of its outline")
        self.assertFalse(touched(rect, 55, 10, 65, 60), "beside it")
        self.assertTrue(touched(line, 80, 30, 85, 40), "a straight line crossed")
        self.assertTrue(touched(line, 60, 35, 110, 35), "a box of no height along it")
        self.assertFalse(touched(line, 80, 36, 85, 40), "just under the line")
        self.assertTrue(touched(line, 80, 35, 85, 40), "the box's own edge lies on the line: its edges are part of it")
        slant = editor_model.Shape("Line", 0, 10, 10, -10)
        self.assertTrue(touched(slant, 5, 5, 8, 8), "the line meets the box at one point, its corner")
        self.assertFalse(touched(slant, 5.5, 5.5, 8, 8), "and misses it a little further off")
        ellipse = editor_model.Shape("Ellipse", 100, 100, 40, 40)
        self.assertFalse(touched(ellipse, 100, 100, 104, 104), "the empty corner of its bounds is not its outline")
        self.assertTrue(touched(ellipse, 100, 100, 108, 108))

    def test_open_line_hit_uses_segments_and_vertex_edit_keeps_style_and_action(self):
        line = editor_model.Shape('Line', x=20, y=20, width=30, height=30,
                                  action='Score', stroke='#ff0000')
        self.assertFalse(editor_model.hit(line, (20, 44), 1))
        self.assertTrue(editor_model.hit(line, (40, 40), 1))
        edited = path_edit.to_shape(path_edit.move_point(path_edit.nodes(line), 1, (60, 54)), line)
        self.assertEqual(edited.path().points, ((20, 20), (60, 54)))
        self.assertFalse(edited.closed)
        self.assertEqual((edited.action, edited.stroke), ('Score', '#ff0000'))

    def test_line_and_fill_survive_project_save_import_and_send_groups(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'art.svg'
            target.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="210mm" height="297mm" '
                              'viewBox="0 0 210 297"><rect x="45" y="45" width="30" height="30" '
                              'stroke="#f00" fill="#00ff00"/></svg>')
            shapes, _ = editor_model.import_shapes(target)
            target = target.with_suffix('.scc-template')
            project = editor_model.Project(210, 297, shapes, mat='cameo-12x12')
            editor_model.save_project(target, project)
            reopened = editor_model.load_project(target)
        self.assertEqual(reopened.mat, 'cameo-12x12')
        self.assertEqual(reopened.artwork().paths[0].stroke, '#ff0000')
        self.assertEqual(reopened.artwork().paths[0].fill, '#00ff00')
        built = job.build(imported=reopened.artwork(), use_document_page=True, registration=False,
                          send_mode='fill', assignments=(actions.parse_assignment('#00ff00=Plain paper test'),))
        self.assertEqual(len(built.paths), 1)
        self.assertEqual(built.blocked, [])

    def test_center_on_page_moves_the_selection_as_one_block(self):
        shapes = (editor_model.Shape('Rectangle', 10, 10, 20, 10), editor_model.Shape('Rectangle', 50, 30, 10, 10),
                  editor_model.Shape('Ellipse', 150, 150, 10, 10))
        centered = editor_model.center_on_page(shapes, (0, 1), 200, 100)
        box = editor_model.bounds(centered[:2])
        self.assertAlmostEqual(box.x + box.w / 2, 100)
        self.assertAlmostEqual(box.y + box.h / 2, 50)
        self.assertEqual((centered[1].x - centered[0].x, centered[1].y - centered[0].y), (40, 20),
                         'the selection keeps its own arrangement')
        self.assertEqual(centered[2], shapes[2], 'what is not selected stays')
        turned = (replace(shapes[0], rotation=30),)
        box = editor_model.bounds(editor_model.center_on_page(turned, (0,), 200, 100))
        self.assertAlmostEqual(box.x + box.w / 2, 100, msg='the middle is that of the turned outline')
        self.assertAlmostEqual(box.y + box.h / 2, 50)
        self.assertEqual(editor_model.center_on_page(shapes, (), 200, 100), shapes)

    def test_align_to_the_page_moves_one_object_or_each_of_several(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline fc10a0a; the fork already behaved this way."""
        shapes = (editor_model.Shape('Rectangle', 20, 30, 10, 15), editor_model.Shape('Rectangle', 80, 70, 20, 10))
        page = (200, 100)
        self.assertEqual([(s.x, s.y) for s in editor_model.align(shapes, (0,), 'Align Left', page)],
                         [(0, 30), (80, 70)])
        self.assertEqual([(s.x, s.y) for s in editor_model.align(shapes, (0,), 'Center Horizontally', page)],
                         [(95, 30), (80, 70)])
        self.assertEqual([(s.x, s.y) for s in editor_model.align(shapes, (0,), 'Align Bottom', page)],
                         [(20, 85), (80, 70)])
        self.assertEqual([(s.x, s.y) for s in editor_model.align(shapes, (0, 1), 'Align Right', page)],
                         [(190, 30), (180, 70)], 'each object meets the page edge, not the selection edge')
        self.assertEqual([(s.x, s.y) for s in editor_model.align(shapes, (0, 1), 'Center Vertically', page)],
                         [(20, 42.5), (80, 45)])
        self.assertEqual(editor_model.align_target(shapes, (0,), 'Selection'), 'Page')
        self.assertEqual(editor_model.align_target(shapes, (0, 1), 'Selection'), 'Selection')
        self.assertEqual(editor_model.align_target(shapes, (0, 1), 'Page'), 'Page')
        grouped = editor_model.group_selection(shapes, (0, 1))
        self.assertEqual(editor_model.align_target(grouped, (0, 1), 'Selection'), 'Page', 'a group is one object')
        moved = editor_model.align(grouped, (0, 1), 'Align Left', page)
        self.assertEqual([s.x for s in moved], [0, 60], 'and moves to the page as one')

    def test_spacing_to_the_page_runs_from_edge_to_edge(self):
        shapes = tuple(editor_model.Shape('Rectangle', x, 10, 20, 10) for x in (30, 60, 150))
        spaced = editor_model.align(shapes, (0, 1, 2), 'Space Horizontally', (200, 100))
        self.assertEqual([s.x for s in spaced], [0, 90, 180], 'the outer two meet the page, the gaps are equal')
        two = editor_model.align(shapes, (0, 2), 'Space Horizontally', (200, 100))
        self.assertEqual([s.x for s in two], [0, 60, 180], 'two are enough against the page')
        self.assertEqual(editor_model.align(shapes, (0, 2), 'Space Horizontally'), shapes, 'three against each other')
        self.assertEqual(editor_model.align(shapes, (0,), 'Space Horizontally', (200, 100)), shapes)
        self.assertEqual([editor_model.alignment_needs(operation, target)
                          for target in editor_model.ALIGN_TO for operation in ('Align Left', 'Space Vertically')],
                         [2, 3, 1, 2])

    def test_x_and_y_are_the_reference_point_and_a_size_keeps_it_in_place(self):
        names = editor_model.REFERENCE_POINTS
        center, top_left, bottom_right = names.index('Center'), names.index('Top left'), names.index('Bottom right')
        self.assertEqual((len(names), editor_model.CENTER_REFERENCE), (9, 4))
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10), editor_model.Shape('Rectangle', 90, 70, 10, 30))
        self.assertEqual(editor_model.reference_point(shapes, (0,), center), (40, 45))
        self.assertEqual(editor_model.reference_point(shapes, (0,), top_left), (30, 40))
        self.assertEqual(editor_model.reference_point(shapes, (0,), names.index('Right')), (50, 45))
        self.assertEqual(editor_model.reference_point(shapes, (0, 1), bottom_right), (100, 100))
        placed = editor_model.place_reference(shapes, (0,), center, x=0, y=0)
        self.assertEqual((placed[0].x, placed[0].y), (-10, -5), 'X 0, Y 0 puts the middle at the page corner')
        self.assertEqual(placed[1], shapes[1])
        self.assertEqual(editor_model.place_reference(shapes, (0,), top_left, x=0)[0].x, 0)
        self.assertEqual(editor_model.place_reference(shapes, (0,), top_left, x=0)[0].y, 40, 'only X was given')
        # One object's box turns with it: the point stays on the object.
        turned = (replace(shapes[0], rotation=90),)
        corner = editor_model.reference_point(turned, (0,), top_left)
        expected = turned[0].orienter()(30, 40)
        self.assertAlmostEqual(corner[0], expected[0])
        self.assertAlmostEqual(corner[1], expected[1])
        self.assertEqual(editor_model.reference_point(turned, (0,), center), (40, 45), 'the middle does not turn')
        # A size typed for one object grows it away from the chosen point.
        wider = (replace(shapes[0], width=40), shapes[1])
        kept = editor_model.keep_reference(shapes, wider, (0,), center)
        self.assertEqual((kept[0].x, kept[0].width), (20, 40), 'from the middle it grows both ways')
        kept = editor_model.keep_reference(shapes, wider, (0,), names.index('Right'))
        self.assertEqual(kept[0].x, 10, 'from the right edge it grows to the left')
        self.assertEqual(editor_model.keep_reference(shapes, wider, (0,), top_left), wider)
        # Several objects are one upright box.
        both = editor_model.edit_selection_bounds(shapes, (0, 1), 'x', 100, center)
        self.assertEqual([s.x for s in both], [65, 125], 'the middle of the box round both goes to X 100')
        scaled = editor_model.edit_selection_bounds(shapes, (0, 1), 'width', 140, bottom_right)
        box = editor_model.bounds(scaled)
        self.assertAlmostEqual(box.w, 140)
        self.assertAlmostEqual(box.x + box.w, 100, msg='the bottom right corner stays')
        self.assertAlmostEqual(box.y + box.h, 100)
        self.assertEqual(editor_model.edit_selection_bounds(shapes, (0, 1), 'x', 10),
                         editor_model.move(shapes, (0, 1), -20, 0), 'with no point named it is the top left')

    def test_an_import_of_several_objects_is_one_new_group(self):
        design = editor_model.group_selection((editor_model.Shape('Rectangle', 10, 10, 20, 10),
                                               editor_model.Shape('Rectangle', 50, 30, 10, 10)), (0, 1))
        drawing = (editor_model.Shape('Line', 10, 40, 30, 0), editor_model.Shape('Line', 10, 0, 0, 30))
        grouped = editor_model.import_as_group(design, drawing)
        self.assertEqual([shape.group for shape in grouped], [2, 2], "one group, and not the design's own")
        self.assertEqual([replace(shape, group=None) for shape in grouped], list(drawing), 'nothing else changes')
        self.assertEqual(editor_model.import_as_group(design, drawing[:1]), drawing[:1], 'one object needs no group')

    def test_align_to_page_meets_the_page_and_one_object_alone_always_does(self):
        shapes = (editor_model.Shape('Rectangle', 30, 40, 20, 10), editor_model.Shape('Rectangle', 90, 70, 10, 30))
        page = (200, 100)
        left = editor_model.align(shapes, (0, 1), 'Align Left', page)
        self.assertEqual([s.x for s in left], [0, 0], "each object meets the page's edge, not the other's")
        self.assertEqual([s.y for s in left], [40, 70])
        self.assertEqual([s.x for s in editor_model.align(shapes, (0, 1), 'Align Right', page)], [180, 190])
        self.assertEqual([s.y for s in editor_model.align(shapes, (0, 1), 'Center Vertically', page)], [45, 35])
        self.assertEqual([s.y for s in editor_model.align(shapes, (0, 1), 'Align Bottom', page)], [90, 70])
        self.assertEqual(editor_model.align(shapes, (0,), 'Center Horizontally', page)[0].x, 90,
                         'one object is enough against the page')
        self.assertEqual(editor_model.align(shapes, (0,), 'Center Horizontally'), shapes,
                         'and moves nowhere against itself')
        self.assertEqual(editor_model.align_target(shapes, (0,), 'Selection'), 'Page')
        self.assertEqual(editor_model.align_target(shapes, (0, 1), 'Selection'), 'Selection')
        self.assertEqual(editor_model.align_target(shapes, (0, 1), 'Page'), 'Page')
        grouped = editor_model.group_selection(shapes, (0, 1))
        self.assertEqual(editor_model.align_target(grouped, (0, 1), 'Selection'), 'Page', 'a group is one object')
        moved = editor_model.align(grouped, (0, 1), 'Align Left', page)
        self.assertEqual([s.x for s in moved], [0, 60], 'and moves to the page as one')

    def test_grouped_objects_align_together_and_copies_remain_separate_groups(self):
        objects = tuple(editor_model.Shape('Rectangle', x=x, y=y, width=10, height=15)
                        for x, y in ((20, 35), (40, 60), (70, 30)))
        grouped = editor_model.group_selection(objects, (0, 1))
        self.assertEqual(editor_model.group_members(grouped, 1), (0, 1))
        aligned = editor_model.align(grouped, (0, 1, 2), 'Align Top')
        self.assertEqual([s.y for s in aligned], [30, 55, 30])
        copied = editor_model.replicate(aligned, (0, 1), 3, 1, 2, 2)
        self.assertEqual(editor_model.group_members(copied, 3), (3, 4))
        self.assertEqual(editor_model.group_members(copied, 5), (5, 6))
        released = editor_model.group_selection(copied, (3,), release=True)
        self.assertIsNone(released[4].group)
        self.assertEqual(editor_model.group_members(released, 0), (0, 1))

    def test_simplify_reduces_open_and_closed_paths_and_keeps_the_shape(self):
        curve = tuple((index / 20, (index / 20) ** 2) for index in range(21))
        opened = editor_model.Shape('Path', 10, 10, 60, 60, points=curve, closed=False)
        reduced = editor_model.convert_path(opened, simplify=True)
        self.assertLess(len(reduced.points), len(curve))
        self.assertGreaterEqual(len(reduced.points), 2)
        self.assertEqual(len(editor_model.convert_path(opened).points), len(curve))

        edge = tuple(index / 10 for index in range(10))
        ring = (*((step, 0) for step in edge), *((1, step) for step in edge),
                *((1 - step, 1) for step in edge), *((0, 1 - step) for step in edge))
        closed = editor_model.Shape('Path', 10, 10, 60, 60, points=ring, closed=True)
        corners = editor_model.convert_path(closed, simplify=True)
        self.assertEqual(len(corners.points), 4)
        self.assertTrue(corners.closed)
        self.assertEqual((corners.x, corners.y, corners.width, corners.height), (10, 10, 60, 60))

    def test_a_project_is_saved_at_the_highest_version_its_features_need(self):
        plain = editor_model.Shape('Rectangle', 10, 10, 20, 20)
        text = editor_model.Shape('Text', 10, 10, 20, 20, contours=(((0, 0), (1, 0), (1, 1)),),
                                  closed=True, text=editor_model.TextSpec('Hi', 'Sans', 10))
        layered = replace(plain, layer='Crease')
        sticker = editor_model.Shape('Sticker', 10, 10, 20, 20, closed=True,
                                     contours=(((0, 0), (1, 0), (1, 1)),),
                                     sticker=sticker_assets.Sticker(_PNG, 'art.png'))
        for shapes, guides, expected in (((plain,), (), 2), ((text,), (), 3), ((plain,), (('h', 20.0),), 5),
                                         ((layered,), (), 5), ((text, layered), (), 5),
                                         ((sticker,), (), 4),
                                         ((replace(sticker, layer='Print'),), (), 5),
                                         ((sticker, layered), (), 5),
                                         ((sticker,), (('v', 30.0),), 5)):
            project = editor_model.Project(279.4, 215.9, shapes, guides=guides)
            self.assertEqual(editor_model.project_version(project), expected)
            with tempfile.TemporaryDirectory() as folder:
                target = pathlib.Path(folder) / 'design.scc-template'
                editor_model.save_project(target, project)
                self.assertEqual(json.loads(target.read_text())['version'], expected)
                self.assertEqual(editor_model.load_project(target), project)

    def test_separate_insets_round_trip_and_older_files_still_open(self):
        setup = editor_model.Registration(10, 20, 1, regmarks.THREE, (6, 8, 12, 14))
        project = editor_model.Project(215.9, 279.4, (), setup)
        document = editor_model.project_document(project)
        self.assertEqual((document['version'], document['registration']['insets_mm']), (11, [6, 8, 12, 14]))
        self.assertNotIn('insets_mm', editor_model.project_document(replace(project, registration=replace(
            setup, insets_mm=None)))['registration'], "a file without separate insets stays readable by older releases")
        self.assertEqual(setup.on_page(215.9, 279.4).origin_mm, (6, 8))
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'insets.scc-template'
            target.write_text(json.dumps(document))
            self.assertEqual(editor_model.load_project(target), project)
            for version, insets in ((10, [6, 8, 12, 14]), (11, [6, 8, 12]), (11, [6, 8, 12, 99])):
                with self.subTest(version=version, insets=insets):
                    target.write_text(json.dumps(dict(document, version=version, registration=dict(
                        document['registration'], insets_mm=insets))))
                    with self.assertRaisesRegex(ValueError, 'registration'):
                        editor_model.load_project(target)

    def test_layers_and_guides_are_refused_by_versions_that_never_carried_them(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'old.scc-template'
            shape = dict(kind='Rectangle', x=10, y=10, width=20, height=20, radius=0, rotation=0,
                         flip_x=False, flip_y=False, visible=True, action='Cut', points=[],
                         closed=True)
            target.write_text(json.dumps(dict(version=3, page_mm=[279.4, 215.9], registration=None,
                                              mat='auto', objects=[dict(shape, layer='Crease')])))
            with self.assertRaisesRegex(ValueError, 'Invalid template shape'):
                editor_model.load_project(target)
            target.write_text(json.dumps(dict(version=3, page_mm=[279.4, 215.9], registration=None,
                                              mat='auto', objects=[shape], guides=[['h', 20.0]])))
            with self.assertRaisesRegex(ValueError, 'does not support guides'):
                editor_model.load_project(target)
            target.write_text(json.dumps(dict(version=5, page_mm=[279.4, 215.9], registration=None,
                                              mat='auto', objects=[dict(shape, layer='Crease')],
                                              guides=[['h', 20.0]])))
            reopened = editor_model.load_project(target)
            self.assertEqual(reopened.shapes[0].layer, 'Crease')
            self.assertEqual(reopened.guides, (('h', 20.0),))

    def test_legacy_stickers_with_layers_and_guides_reopen_and_save_at_version_five(self):
        sticker = editor_model.Shape('Sticker', 10, 10, 20, 20, closed=True, layer='Print',
                                     contours=(((0, 0), (1, 0), (1, 1)),),
                                     sticker=sticker_assets.Sticker(_PNG, 'art.png'))
        project = editor_model.Project(279.4, 215.9, (sticker,), guides=(('h', 20.0),))
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'old.scc-template'
            legacy = dict(editor_model.project_document(project), version=4)
            target.write_text(json.dumps(legacy))
            reopened = editor_model.load_project(target)
            self.assertEqual(reopened, project)
            editor_model.save_project(target, reopened)
            self.assertEqual(json.loads(target.read_text())['version'], 5)
            for guides in (None, False, {"h": 20}, [["q", 20]], [["h"]]):
                with self.subTest(guides=guides):
                    target.write_text(json.dumps(dict(legacy, guides=guides)))
                    with self.assertRaisesRegex(ValueError, 'Invalid template guides'):
                        editor_model.load_project(target)


class TestSendHandoff(unittest.TestCase):
    """Switching to Send uses the design, as Silhouette Studio's SEND tab does."""

    def project(self, *shapes):
        return editor_model.Project(279.4, 215.9, shapes)

    def test_an_edited_design_is_sent_with_the_actions_it_holds(self):
        origin = self.project(editor_model.Shape("Rectangle", 10, 10))
        cut = self.project(editor_model.Shape("Rectangle", 10, 10), editor_model.Shape("Ellipse", 80, 10))
        self.assertEqual(editor_model.send_handoff(cut, origin, None), ("apply", "Cut"))
        score = self.project(editor_model.Shape("Line", 10, 10, action="Score"))
        self.assertEqual(editor_model.send_handoff(score, origin, None), ("apply", "Score"))
        both = self.project(editor_model.Shape("Rectangle", 10, 10),
                            editor_model.Shape("Line", 80, 10, action="Score"))
        self.assertEqual(editor_model.send_handoff(both, origin, None), ("apply", editor_model.ALL_ACTIONS))

    def test_an_untouched_or_already_sent_design_leaves_send_alone(self):
        origin = self.project(editor_model.Shape("Rectangle", 10, 10))
        self.assertEqual(editor_model.send_handoff(origin, origin, None), ("keep", None))
        edited = self.project(editor_model.Shape("Ellipse", 10, 10))
        self.assertEqual(editor_model.send_handoff(edited, origin, edited), ("keep", None))
        # Undoing back to the opened design after sending an edit is itself an edit.
        self.assertEqual(editor_model.send_handoff(origin, origin, edited), ("apply", "Cut"))

    def test_a_design_with_nothing_to_cut_keeps_send_s_artwork(self):
        origin = self.project(editor_model.Shape("Rectangle", 10, 10))
        hidden = self.project(editor_model.Shape("Rectangle", 10, 10, visible=False),
                              editor_model.Shape("Ellipse", 50, 10, action="None"))
        self.assertEqual(editor_model.send_handoff(self.project(), origin, None), ("empty", None))
        self.assertEqual(editor_model.send_handoff(hidden, origin, None), ("empty", None))

    def test_unusable_paths_are_refused_and_stickers_go_through_print_and_cut(self):
        origin = self.project(editor_model.Shape("Rectangle", 10, 10))
        flat = self.project(editor_model.Shape("Rectangle", 10, 10, 0, 0))
        self.assertEqual(editor_model.send_handoff(flat, origin, None)[0], "invalid")
        sticker = replace(editor_model.Shape("Rectangle", 10, 10), sticker=object())
        self.assertEqual(editor_model.send_handoff(self.project(sticker), origin, None), ("stickers", None))


class TestTemplateTracing(unittest.TestCase):
    """The pieces of tracing a template around a real blank."""

    square = editor_model.shape_from_path(
        editor_model.template.CutPath(((0, 0), (10, 0), (10, 10), (0, 10)), closed=True))

    def test_a_curve_passes_through_every_point_and_bends_between_them(self):
        points = ((0, 0), (10, 0), (10, 10), (0, 10))
        curve = editor_model.smooth_points(points)
        for point in points:
            self.assertIn(point, [tuple(round(v, 9) for v in p) for p in curve])
        self.assertTrue(any(p[1] < 0 for p in curve), "a closed curve bulges past the polygon's edge")
        self.assertEqual(editor_model.smooth_points(points[:2]), points[:2], "two points stay a line")
        opened = editor_model.smooth_points(points, closed=False)
        self.assertEqual((opened[0], opened[-1]), (points[0], points[-1]))

    def test_paste_keeps_place_and_renumbers_groups(self):
        existing = (editor_model.Shape("Rectangle", group=1),)
        copied = (editor_model.Shape("Ellipse", 7, 8, group=1), editor_model.Shape("Line", 9, 9, group=1),
                  editor_model.Shape("Rectangle", 3, 3))
        result = editor_model.paste(existing, copied)
        self.assertEqual(result[0], existing[0])
        self.assertEqual([(s.x, s.y) for s in result[1:]], [(7, 8), (9, 9), (3, 3)])
        self.assertEqual([s.group for s in result[1:]], [2, 2, None])


class TestObjectNamesLocksAndGroups(unittest.TestCase):
    def test_custom_names_and_locks_round_trip_as_version_7(self):
        plain = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 10, 10, 40, 30),))
        self.assertEqual(editor_model.project_version(plain), 2)

        named = editor_model.Shape("Rectangle", 10, 10, 40, 30, name="Card Frame", locked=True, group=1)
        member = editor_model.Shape("Ellipse", 60, 10, 20, 20, group=1)
        solo = editor_model.Shape("Line", 10, 60, 40, 0)
        project = editor_model.Project(279.4, 215.9, (named, member, solo))
        self.assertEqual(editor_model.project_version(project), 7)
        self.assertEqual(editor_model.object_name(named), "Card Frame")
        self.assertEqual(editor_model.object_name(member), "Ellipse 20×20")

        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "objects-v7.scc-template"
            editor_model.save_project(target, project)
            reopened = editor_model.load_project(target)
        self.assertEqual(reopened, project)

        self.assertEqual(editor_model.object_rows(project.shapes),
                         (("group", 1, (0, 1)), ("shape", 0, 1), ("shape", 1, 1), ("shape", 2, 0)))
        self.assertEqual(editor_model.object_rows(project.shapes, collapsed_groups={1}),
                         (("group", 1, (0, 1)), ("shape", 2, 0)))

    def test_invalid_name_or_older_version_lock_is_refused(self):
        with self.assertRaises(ValueError):
            editor_model.clean_object_name("a" * 101)
        with self.assertRaises(ValueError):
            editor_model.clean_object_name("bad\0name")
        project = editor_model.Project(279.4, 215.9, (editor_model.Shape("Rectangle", 10, 10, 40, 30, locked=True),))
        doc = editor_model.project_document(project)
        doc["version"] = 6
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "bad-v6.scc-template"
            target.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(ValueError):
                editor_model.load_project(target)

    def test_distinguishable_display_names_number_identical_objects(self):
        cards = tuple(editor_model.Shape("Path", 10, 20, 63, 88,
                                         points=((0, 0), (1, 0), (1, 1), (0, 1))) for _ in range(8))
        labels = [editor_model.object_display_name(cards, i) for i in range(8)]
        self.assertEqual(len(set(labels)), 8)
        self.assertEqual(labels[0], "Path 1 · 63 × 88")
        self.assertEqual(labels[7], "Path 8 · 63 × 88")
        self.assertEqual(editor_model.object_display_name(cards, 0, unit="in"), "Path 1 · 2.48 × 3.46 in")
        single = (editor_model.Shape("Rectangle", 0, 0, 40, 30),)
        self.assertEqual(editor_model.object_display_name(single, 0), "Rectangle · 40 × 30")


class TestCardShapes(unittest.TestCase):
    def test_generated_cards_are_named_in_slot_order(self):
        from cutline import template
        paths = (template.CutPath(((0, 0), (10, 0), (10, 10), (0, 10)), True),
                 template.CutPath(((20, 0), (30, 0), (30, 10), (20, 10)), True))
        self.assertEqual([s.name for s in editor_model.card_shapes(paths, 2)], ["Card 1", "Card 2"])
        self.assertEqual([s.name for s in editor_model.card_shapes(paths, 3)], ["", ""])


class TestSaveSelection(unittest.TestCase):
    def test_selection_keeps_the_page_and_whole_groups(self):
        shapes = (editor_model.Shape("Rectangle", 0, 0, 10, 10),
                  editor_model.Shape("Ellipse", 20, 0, 10, 10, group=1),
                  editor_model.Shape("Line", 40, 0, 10, 0, group=1),
                  editor_model.Shape("Rectangle", 60, 0, 10, 10))
        project = editor_model.Project(200, 100, shapes, guides=(("h", 5),))
        saved = editor_model.selection_project(project, (1,))
        self.assertEqual(saved.shapes, shapes[1:3])
        self.assertEqual((saved.width, saved.height, saved.guides), (200, 100, (("h", 5),)))
        with self.assertRaisesRegex(ValueError, "Select the objects"):
            editor_model.selection_project(project, ())


class TestArrange(unittest.TestCase):
    def test_front_and_back_keep_the_selection_order(self):
        a, b, c, d = (editor_model.Shape("Rectangle", x=i) for i in range(4))
        shapes, made = editor_model.arrange((a, b, c, d), (0, 2), "front")
        self.assertEqual(shapes, (b, d, a, c))
        self.assertEqual(tuple(made), (2, 3))
        shapes, made = editor_model.arrange((a, b, c, d), (1, 3), "back")
        self.assertEqual(shapes, (b, d, a, c))
        self.assertEqual(tuple(made), (0, 1))


class TestSavedDesignsReopen(unittest.TestCase):
    def test_a_move_to_the_limit_stays_inside_it(self):
        # -29.803947705066435 + (1000 - -29.803947705066435) rounds to 1000.0000000000001.
        shapes = (editor_model.Shape("Rectangle", -29.803947705066435, 5),)
        moved = editor_model.move(shapes, (0,), 5000, 0)
        self.assertEqual(moved[0].x, editor_model.SHAPE_LIMIT)
        document = editor_model.project_document(editor_model.Project(200, 200, moved))
        self.assertEqual(editor_model.project_from_document(json.loads(json.dumps(document))).shapes, moved)

    def test_a_page_no_project_can_hold_is_refused_before_the_old_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "design.json"
            editor_model.save_project(path, editor_model.Project(1000, 200))
            old = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "page must be from 1 to 1,000 mm"):
                editor_model.save_project(path, editor_model.Project(1200, 200))
            self.assertEqual(path.read_bytes(), old)
            self.assertEqual(editor_model.load_project(path).width, 1000)

    def test_a_mark_setting_too_large_for_a_float_is_refused(self):
        registration = editor_model.Registration(10, 20, 0.5, regmarks.THREE)
        document = editor_model.project_document(editor_model.Project(200, 200, registration=registration))
        self.assertEqual(editor_model.project_from_document(document).registration, registration)
        document["registration"]["inset_mm"] = 10 ** 400
        with self.assertRaisesRegex(ValueError, "Invalid project registration"):
            editor_model.project_from_document(document)

    def test_a_deeply_nested_project_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "design.json"
            path.write_text("[" * 200_000)
            with self.assertRaisesRegex(ValueError, "nested too deeply"):
                editor_model.load_project(path)
