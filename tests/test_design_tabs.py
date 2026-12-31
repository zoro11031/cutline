"""Several designs open in Design's tabs: each keeps its own history and file, nothing unsaved is
closed without asking, and Send only ever cuts the design in the open tab.

The same checks run on both frontends. No cutter is reached: the link is a stand-in."""

import contextlib
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from cutline import design_tiles, editor_model, matrix_copy, nest_job, open_designs, presets, regmarks, send_sections, twomf
from cutline.editor_model import Layer, Project, Shape
from cutline.importer import InkscapeMarks

try:
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    from cutline import qt_design, qt_gui
    import tests.test_qt_frontend as qt_base
except ImportError:
    qt_gui = None

try:
    from cutline import gui
    import tests.test_gui as gtk_base
except (ImportError, ValueError):
    gui = None


def page(*shapes, **values):
    return Project(215.9, 279.4, tuple(shapes), **values)


SQUARE = page(Shape("Rectangle", 20, 20, 30, 30))
CIRCLE = page(Shape("Ellipse", 90, 40, 50, 50))
ADDED = Shape("Rectangle", 120, 150, 25, 25)


class DocumentTests(unittest.TestCase):
    """The parts both frontends share."""

    def open(self, *projects):
        designs = open_designs.OpenDesigns(open_designs.Document(projects[0], source="a"))
        for project in projects[1:]:
            designs.add(open_designs.Document(project, source="a"))
        return designs

    def test_unsaved_designs_of_one_name_are_numbered_and_files_show_their_folder(self):
        designs = self.open(SQUARE, SQUARE, SQUARE)
        self.assertEqual(designs.labels(), ["a", "a 2", "a 3"])
        designs.remove(designs.documents[1])
        designs.add(open_designs.Document(CIRCLE, source="a"))
        self.assertEqual(sorted(designs.labels()), ["a", "a 2", "a 3"])
        designs.documents[0].path, designs.documents[1].path = Path("/x/tag.scc-template"), Path("/y/tag.scc-template")
        self.assertEqual(designs.labels()[:2], ["tag.scc-template (x)", "tag.scc-template (y)"])

    def test_only_an_untouched_tab_is_taken_over(self):
        blank = open_designs.Document(page())
        self.assertTrue(blank.untouched)
        for changed in (open_designs.Document(page(), source="Banner"), open_designs.Document(page(), Path("a")),
                        open_designs.Document(SQUARE)):
            self.assertFalse(changed.untouched)
        blank.history.commit(SQUARE)
        self.assertFalse(blank.untouched)
        blank.history.undo()
        self.assertFalse(blank.untouched, "Redo would still bring the work back")
        self.assertTrue(open_designs.Document(SQUARE, placeholder=True).untouched)

    def test_layer_settings_go_along_to_another_design(self):
        vinyl = Layer("Vinyl", material="Glossy vinyl", overrides=(("force", 12),))
        off = Layer("Notes", cut=False)
        source = page(Shape("Rectangle", 10, 10, layer="Vinyl"), Shape("Ellipse", 50, 50, layer="Notes"),
                      layers=(vinyl, off))
        first, second = open_designs.Document(source), open_designs.Document(CIRCLE)
        copied = open_designs.copy(first, source, (0, 1))
        pasted, _named = open_designs.paste(second, CIRCLE, copied)
        self.assertEqual(pasted.layers[1:], (vinyl, off))
        self.assertEqual([shape.layer for shape in pasted.shapes], ["Layer 1", "Vinyl", "Notes"])
        self.assertEqual(len(pasted.artwork("Cut").paths), 2, "the layer that is not cut stays that way")
        empty, _named = open_designs.paste(second, page(), copied)
        self.assertEqual(empty.layers, (vinyl, off))
        # A layer of the same name keeps its own settings, and a locked one refuses the paste.
        own = page(Shape("Ellipse", 90, 40, layer="Vinyl"), layers=(Layer("Vinyl", material="Matte"),))
        self.assertEqual(open_designs.paste(second, own, copied)[0].layers, (Layer("Vinyl", material="Matte"), off))
        locked = page(Shape("Ellipse", 90, 40, layer="Vinyl"), layers=(Layer("Vinyl", locked=True),))
        with self.assertRaises(ValueError):
            open_designs.paste(second, locked, copied)
        same, named = open_designs.paste(first, source, copied)
        self.assertEqual((same.layers, named), (source.layers, False))


class TabChecks:
    """What each frontend must do. The subclasses say how to press its buttons."""

    def names(self):
        return [document.name for document in self.design.designs]

    def edit(self, shape=ADDED):
        self.commit((*self.design.project.shapes, shape), (len(self.design.project.shapes),))

    def two(self):
        """The square in the first tab, the circle in the second, which is open."""
        self.design.open_document(SQUARE, None, "square.svg")
        self.square = self.design.document
        self.design.open_document(CIRCLE, None, "circle.svg")
        self.circle = self.design.document
        self.assertEqual(len(self.design.designs), 2, "the blank design was taken over")

    def outline(self, project):
        return [path.points for path in project.artwork("Cut").paths]

    def sending(self):
        return [path.points for path in self.artwork().paths]

    def test_each_tab_keeps_its_own_undo_selection_and_unsaved_state(self):
        self.two()
        self.edit()
        self.select((0,))
        self.zoom_in()
        zoom = self.zoom()
        self.assertTrue(self.circle.dirty)
        self.design.show_design(self.square)
        self.assertEqual((self.design.project, self.square.dirty), (SQUARE, False))
        self.assertNotAlmostEqual(self.zoom(), zoom)
        self.undo()
        self.assertEqual(self.design.project, SQUARE, "the other tab's edit is not undone here")
        self.edit(Shape("Ellipse", 5, 5))
        self.design.step_tab(1)
        self.assertIs(self.design.document, self.circle)
        self.assertEqual(self.selection(), (0,))
        self.assertAlmostEqual(self.zoom(), zoom)
        self.undo()
        self.assertEqual(self.design.project, CIRCLE)
        self.assertEqual(len(self.square.history.current.shapes), 2)
        self.assertEqual(self.tab_labels(), ["• square.svg", "circle.svg"])

    def test_copy_in_one_tab_pastes_in_another(self):
        self.two()
        self.select((0,))
        self.copy()
        self.design.show_design(self.square)
        self.paste()
        self.assertEqual([shape.kind for shape in self.design.project.shapes], ["Rectangle", "Ellipse"])
        self.assertEqual(self.selection(), (1,))
        self.undo()
        self.assertEqual(self.design.project, SQUARE)
        self.assertEqual(self.circle.history.current, CIRCLE)

    def test_an_open_file_is_not_opened_or_overwritten_twice(self):
        path, other = self.folder / "square.scc-template", self.folder / "circle.scc-template"
        editor_model.save_project(path, SQUARE)
        editor_model.save_project(other, CIRCLE)
        self.design.open_path(path)
        first = self.design.document
        self.edit()
        self.design.open_path(other)
        self.assertEqual(self.names(), [path.name, other.name])
        self.design.open_path(path)
        self.assertIs(self.design.document, first)
        self.assertEqual(len(self.design.project.shapes), 2, "its unsaved changes are still there")
        self.design.step_tab(1)
        self.save_as(path)
        self.assertEqual(editor_model.load_project(path), SQUARE)
        self.assertEqual(self.design.document.path, other)

    def test_closing_a_changed_tab_asks_first(self):
        self.two()
        self.edit()
        changed = self.design.project
        self.design.show_design(self.square)
        self.answer("cancel")
        self.design.close_design(self.circle)
        self.assertIs(self.design.document, self.circle, "the design the question is about is on screen")
        self.assertEqual((len(self.design.designs), self.design.project), (2, changed))
        target = self.folder / "kept.scc-template"
        self.answer("save", target)
        self.design.close_design(self.circle)
        self.assertEqual(editor_model.load_project(target), changed)
        self.assertEqual(self.names(), ["square.svg"])
        self.answer(None)
        self.design.close_design()
        self.assertEqual((self.names(), self.design.project.shapes), (["Untitled"], ()))

    def test_closing_the_window_asks_about_every_changed_design(self):
        self.two()
        self.edit()
        self.design.show_design(self.square)
        self.edit()
        self.answer("discard", then="cancel")
        self.assertFalse(self.close_window())
        self.assertEqual(self.asked, 2)
        self.assertEqual([document.dirty for document in self.design.designs], [True, True])
        self.answer("discard", then="discard")
        self.assertTrue(self.close_window())

    def test_a_line_still_being_drawn_counts_as_unsaved(self):
        self.two()
        self.draw_points([(10, 10), (60, 10), (60, 50)])
        self.answer("cancel")
        self.assertFalse(self.close_window())
        self.assertEqual((self.asked, len(self.design.project.shapes)), (1, 2))

    def test_send_cuts_the_design_in_the_open_tab(self):
        self.two()
        self.send()
        self.assertEqual(self.sending(), self.outline(CIRCLE))
        self.assertEqual(self.window.source_name, "circle.svg")
        self.back_to_design()
        self.design.show_design(self.square)
        self.assertEqual(self.refusal(), send_sections.OTHER_DESIGN)
        self.send()
        self.assertEqual((self.sending(), self.window.source_name), (self.outline(SQUARE), "square.svg"))
        self.assertNotEqual(self.refusal(), send_sections.OTHER_DESIGN)

    def test_equal_designs_are_still_told_apart(self):
        self.two()
        self.design.open_document(CIRCLE, None, "copy.svg")
        self.send()
        self.back_to_design()
        self.design.show_design(self.circle)
        self.send()
        self.assertEqual(self.window.source_name, "circle.svg")

    def test_a_tab_with_nothing_to_cut_does_not_send_another_tabs_design(self):
        self.two()
        self.send()
        self.back_to_design()
        self.design.open_document(page(), None, "blank")
        self.send()
        self.assertTrue(self.design_shown(), "Design says why and stays open")
        self.assertEqual(self.refusal(), send_sections.OTHER_DESIGN)

    def open_layered(self, registration=None, send=None):
        """A .2mf in Send, whose two layers cut at forces of their own. `send`: its saved Send groups."""
        package = self.folder / "layers.2mf"
        layered = page(Shape("Rectangle", 20, 20, 30, 30, layer="Kiss"), Shape("Ellipse", 80, 20, 30, 30, layer="Die"),
                       layers=(Layer("Die", overrides=(("force", 30),)), Layer("Kiss", overrides=(("force", 12),))),
                       registration=registration)
        vinyl = presets.Preset("Tab test vinyl", "Settings you saved.", "derived",
                               dict(force=11, speed=4, passes=1, depth=2, blade_diameter_mm=0.9))
        saved = mock.patch.object(presets, "user_dir", return_value=self.folder / "presets")
        saved.start()
        self.addCleanup(saved.stop)
        twomf.write(package, None, [vinyl], vinyl.name, layered, send=send)
        self.open_cut_file(package)
        if send is None:
            self.assertEqual(self.forces(), [30, 12])

    def forces(self):
        return [group.settings.force for group in self.window.job.action_groups]

    def test_a_layered_cut_file_sent_from_another_tab_keeps_its_layers(self):
        self.open_layered()
        self.window.edit_in_design()
        document, layers = self.design.document, self.design.project.layers
        self.assertEqual([layer.name for layer in layers], ["Die", "Kiss"])
        self.design.open_document(CIRCLE, None, "circle.svg")
        self.design.show_design(document)
        for _time in range(2):
            self.send()
            self.assertIs(self.design.document, document)
            self.assertEqual(self.design.project.layers, layers)
            self.assertNotIn(self.refusal(), (send_sections.DESIGN_PENDING, send_sections.OTHER_DESIGN))
            self.assertEqual(self.forces(), [30, 12])
            self.back_to_design()

    def test_marks_sheet_and_mat_chosen_in_send_stay_with_a_layered_cut_file(self):
        for before in (True, False):    # the page is chosen before Edit in Design, or after it
            self.open_layered()
            if before:
                self.choose_page()
            self.window.edit_in_design()
            if not before:
                self.choose_page()
            self.show_design_view()
            self.edit(Shape("Rectangle", 120, 150, 25, 25, layer="Die"))
            self.send()
            job = self.window.job
            self.assertEqual((round(job.grid.sheet_w_mm), round(job.grid.sheet_h_mm)), (297, 210))
            self.assertTrue(job.registration, "the mark scan was switched on in Send")
            self.assertEqual(job.mat, "none")
            self.assertEqual(self.forces(), [30, 12])

    def test_a_layered_cut_file_keeps_its_layers_when_design_is_reached_by_its_tab(self):
        self.fresh_window()
        self.open_layered()
        self.window.choose_workspace(False)
        self.design = self.window.design
        self.assertEqual([layer.name for layer in self.design.project.layers], ["Die", "Kiss"])
        self.edit(Shape("Rectangle", 120, 150, 25, 25, layer="Die"))
        self.send()
        self.assertEqual(self.forces(), [30, 12])

    def test_a_layered_cut_file_opened_twice_cuts_with_its_layers_settings(self):
        self.open_layered()
        self.open_layered()     # Send's mode is Layer already

    def test_a_group_switched_off_in_a_cut_file_stays_off_when_it_is_opened_twice(self):
        groups = ("layer", (("Die", "Tab test vinyl", None, False, 1), ("Kiss", "Tab test vinyl", None, True, 2)))
        for _time in range(2):
            self.open_layered(send=groups)
            self.assertEqual(self.forces(), [12])

    def test_matrix_copy_does_not_take_the_marks_off_a_cut_files_design(self):
        self.use_cut_file(page(Shape("Rectangle", 40, 40, 10, 10)))
        self.choose_page()
        self.copies(matrix_copy.Options(2, 1))
        self.window.edit_in_design()
        self.assertIsNotNone(self.design.project.registration, "a file with no design of its own")
        self.copies(None)
        for own in (dict(inkscape_marks=InkscapeMarks(15, "three", 18, 0.5, insets_mm=(15, 15, 15, 15))),
                    dict(sheet_marks=editor_model.Registration(
                        15, 18, 0.5, "three", square_mm=6, anchor=regmarks.OUTER).on_page(215.9, 279.4))):
            self.use_cut_file(page(Shape("Rectangle", 40, 40, 10, 10)), **own)
            self.choose_marks()
            printed = editor_model.Registration.from_marks(self.window.job.marks)
            self.assertEqual(printed.inset_mm, 15, "the job uses the marks the file has itself")
            self.copies(matrix_copy.Options(2, 1))
            self.window.edit_in_design()
            self.assertEqual(self.design.project.registration, printed)
            self.copies(None)
        marks = editor_model.Registration(12, 15, 0.6, "three")
        self.open_layered(registration=marks)
        self.copies(matrix_copy.Options(2, 1))
        self.assertFalse(self.window.job.registration, "copies are cut without the mark scan")
        self.window.edit_in_design()
        self.assertEqual(self.design.project.registration, marks)
        self.edit(Shape("Rectangle", 120, 150, 25, 25, layer="Die"))
        self.send()
        self.assertTrue(self.window.job.registration)
        self.assertEqual(editor_model.Registration.from_marks(self.window.job.marks), marks)

    def test_nest_job_does_not_take_the_marks_off_a_cut_files_design(self):
        self.use_cut_file(page(Shape("Rectangle", 40, 40, 10, 10)),
                          inkscape_marks=InkscapeMarks(15, "three", 18, 0.5, insets_mm=(15, 15, 15, 15)))
        self.choose_marks()
        printed = editor_model.Registration.from_marks(self.window.job.marks)
        self.nested(nest_job.Options())
        self.assertEqual(self.window.job.blocked, [])
        self.assertFalse(self.window.job.registration, "a nested job is cut without the mark scan")
        self.window.edit_in_design()
        self.assertEqual(self.design.project.registration, printed)
        shape, = self.design.project.shapes
        self.assertEqual((round(shape.x, 3), round(shape.y, 3)), (40, 40), "the design stays as drawn")

    def test_inkscape_marks_at_uneven_distances_stay_where_they_are_printed(self):
        own = InkscapeMarks(12, "three", 18, 0.5, window_mm=(12, 14, 200, 262))
        for copied in (False, True):
            self.use_cut_file(page(Shape("Rectangle", 60, 60, 10, 10)), inkscape_marks=own)
            self.choose_marks()
            printed = self.window.job.marks
            if copied:
                self.copies(matrix_copy.Options(2, 1))
            self.window.edit_in_design()
            self.edit(Shape("Rectangle", 100, 100, 10, 10))
            self.send()
            marks = self.window.job.marks
            self.assertTrue(self.window.job.registration)
            for ours, theirs in zip(marks.ells, printed.ells):
                self.assertAlmostEqual(ours.corner_x, theirs.corner_x)
                self.assertAlmostEqual(ours.corner_y, theirs.corner_y)
            self.assertAlmostEqual(marks.square.x, printed.square.x)
            self.assertAlmostEqual(marks.square.y, printed.square.y)

    def test_inkscape_marks_further_in_than_a_design_can_hold_are_refused(self):
        self.two()
        self.use_cut_file(page(Shape("Rectangle", 90, 90, 10, 10)), inkscape_marks=InkscapeMarks(
            12, "three", 18, 0.5, window_mm=(12, 14, 215.9 - regmarks.MAX_INSET_MM - 5, 262)))
        self.choose_marks()
        self.window.edit_in_design()
        self.assertEqual(self.names(), ["square.svg", "circle.svg"], "no design with its marks in another place")

    def test_save_design_and_material_writes_the_page_chosen_in_send(self):
        self.open_layered()
        self.choose_page()
        self.save_package(self.folder / "saved.2mf")
        saved = twomf.open_cut_file(self.folder / "saved.2mf", "").project
        self.assertEqual((saved.width, saved.height, saved.mat), (297, 210, "none"))
        self.assertIsNotNone(saved.registration)
        self.assertEqual([layer.name for layer in saved.layers], ["Die", "Kiss"])

    def test_saving_an_unchanged_package_keeps_its_studio3_document(self):
        """PASSES ON BASE: the fork always wrote the page the file was opened with; a page changed in Send must not cost an unchanged one its document."""
        for marks in (editor_model.Registration(12, 15, 0.6, "three", insets_mm=(12, 14, 13, 15)),
                      editor_model.Registration(9.525, 15, 0.6, "three")):
            self.open_layered(registration=marks)
            artwork, _studio3, project = self.window.package_design
            self.window.package_design = (artwork, b"as opened", project)
            with mock.patch.object(twomf, "from_send", side_effect=ValueError("stop here")) as packed:
                self.save_package(self.folder / "saved.2mf")
            self.assertEqual(packed.call_args.args[:2], (project, b"as opened"))

    def test_edit_in_design_does_not_open_a_cut_file_twice(self):
        self.fresh_window()
        self.open_layered()
        self.window.edit_in_design()
        self.assertEqual(len(self.window.design.designs), 1)

    def test_a_blank_page_started_from_send_does_not_hide_later_edits(self):
        self.two()
        self.send()
        self.draw_in_design()
        self.assertIsNot(self.design.document, self.circle)
        self.send()
        self.assertTrue(self.design_shown(), "the open tab is blank: there is nothing of it to cut")
        self.design.show_design(self.circle)
        self.edit()
        self.window.show_send()     # what the Cutter menu's commands do: nothing is handed over
        self.assertEqual(self.refusal(), send_sections.DESIGN_PENDING)
        self.back_to_design()
        self.send()
        self.assertEqual(self.sending(), self.outline(self.circle.history.current))

    def test_an_export_leaves_an_unedited_design_as_it_is(self):
        self.use_cut_file(page(Shape("Rectangle", 5, 5, 10, 10)))
        self.window.edit_in_design()
        document, project = self.design.document, self.design.project
        path = self.export(CIRCLE)
        with mock.patch.object(self.window, "measure_sheet"):
            self.assertTrue(self.window.open_exported_bundle(path, project, document))
        self.assertIs(self.design.document, document)
        self.assertEqual(self.design.project, project)

    def test_closing_the_window_over_a_print_and_cut_file_asks_only_about_changes(self):
        self.two()
        self.edit()
        self.design.show_design(self.square)
        self.edit()
        with mock.patch.object(self.window, "measure_sheet"):
            self.open_bundle(self.export(page(Shape("Ellipse", 60, 60, 20, 20))))
        self.window.show_send()
        self.answer("discard", then="discard")
        self.assertTrue(self.close_window())
        self.assertEqual(self.asked, 2)

    def test_an_equal_design_opened_over_send_comes_on_view(self):
        self.two()
        self.send()
        self.assertFalse(self.design_shown())
        self.design.open_document(CIRCLE, None, "copy.svg")
        self.assertTrue(self.design_shown())

    def export(self, project):
        """A Print & Cut file of this design, as Tile Design writes it."""
        plan = design_tiles.plan(project, design_tiles.Options(215.9, 279.4))
        return design_tiles.export_print_and_cut(self.folder / "export.zip", plan, cutter="Silhouette Cameo 4")

    def test_a_file_opened_in_send_gives_way_to_a_chosen_tab(self):
        self.two()
        self.use_cut_file(page(Shape("Rectangle", 5, 5, 10, 10)))
        self.back_to_design()
        self.send()
        self.assertEqual(len(self.sending()[0]), 4, "the design was on screen before: Send keeps the file")
        self.back_to_design()
        self.design.show_design(self.square)
        self.design.show_design(self.circle)
        self.send()
        self.assertEqual(self.sending(), self.outline(CIRCLE))

    def test_registration_marks_follow_the_tab(self):
        marks = editor_model.Registration(12, 15, 0.6, "three")
        self.design.open_document(Project(215.9, 279.4, SQUARE.shapes, marks), None, "marked")
        marked = self.design.document
        self.design.open_document(CIRCLE, None, "plain")
        self.design.show_design(marked)
        self.send()
        self.assertTrue(self.window.job.registration)
        self.back_to_design()
        self.design.step_tab(1)
        self.send()
        self.assertFalse(self.window.job.registration)
        self.back_to_design()
        self.design.step_tab(-1)
        self.send()
        self.assertEqual(editor_model.Registration.from_marks(self.window.job.marks), marks)

    def test_an_export_finished_after_a_tab_change_belongs_to_its_own_tab(self):
        self.two()
        self.window.exported_design, self.window.exported_document = (Path("a.zip"), CIRCLE), self.circle
        self.hold_bundle(Path("a.zip"))
        self.design.show_design(self.square)
        self.assertEqual(self.handoff()[0], "apply")
        self.design.show_design(self.circle)
        self.assertEqual(self.handoff()[0], "keep", "Send already holds this design's export")

    def test_switching_tabs_during_a_cut_leaves_the_running_job_alone(self):
        self.two()
        self.send()
        plan = self.window.job
        finish = self.start_cut()
        self.assertIs(self.window.active_job, plan)
        self.show_design_view()
        self.design.show_design(self.square)
        self.edit()
        self.send()
        self.assertIs(self.window.active_job, plan)
        self.assertEqual(self.sending(), self.outline(CIRCLE), "Send still shows what is being cut")
        self.assertEqual(finish(), [plan.steps])
        # The finished job is not sent again for the tab now open.
        self.assertEqual(self.refusal(), send_sections.OTHER_DESIGN)
        self.assertEqual(self.start_cut(expect=False), [])
        edited = self.design.project
        self.show_design_view()
        self.send()
        self.assertEqual(self.sending(), self.outline(edited))
        second = self.window.job
        self.assertEqual(self.start_cut()(), [second.steps])
        self.assertNotEqual(second.steps, plan.steps)

    def test_a_tab_changed_while_a_cut_is_being_confirmed_stops_it(self):
        self.two()
        self.send()
        self.assertEqual(self.start_cut(before=lambda: self.design.show_design(self.square), expect=False), [])
        self.assertIsNone(self.window.active_job)

    def test_closing_the_window_during_a_cut_still_asks_about_changes(self):
        self.two()
        self.send()
        self.show_design_view()
        self.edit()
        finish = self.start_cut(force=True)
        self.answer("cancel")
        self.assertFalse(self.close_window(quit_cut=True))
        self.assertEqual(self.asked, 1)
        self.assertIsNotNone(self.window.active_job, "the cut goes on")
        finish()


@unittest.skipIf(qt_gui is None, "Install PySide6 to run Qt frontend tests")
class QtTabTests(TabChecks, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        qt_base.TestQtFrontend.setUp(self)      # the Send window, offline, with its own settings folder
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window.open_design(blank=True)
        self.design = self.window.design
        self.addCleanup(setattr, qt_design, "_clipboard", qt_design._clipboard)
        self.asked = 0

    def commit(self, shapes, selection):
        self.design.commit_shapes(shapes, selection)

    def select(self, indices):
        self.design.select(indices)

    def selection(self):
        return self.design.selection()

    def zoom_in(self):
        self.design.canvas.zoom_by(1.25)

    def zoom(self):
        return self.design.canvas.transform().m11()

    def draw_points(self, points):
        self.design.canvas.polygon[:] = points

    def undo(self):
        self.design.undo()

    def copy(self):
        self.design.copy_action.trigger()

    def paste(self):
        self.design.paste_action.trigger()

    def tab_labels(self):
        tabs = self.design.design_tabs
        return [tabs.tabText(at) for at in range(tabs.count())]

    def save_as(self, path):
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.design.save(as_new=True)

    def answer(self, choice, path=None, then=None):
        self.asked = 0
        answers = [getattr(QMessageBox.StandardButton, name.title()) for name in (choice, then) if name]

        def question(*_args):
            self.asked += 1
            return answers.pop(0)

        for patch in (mock.patch.object(QMessageBox, "question", side_effect=question),
                      mock.patch.object(QMessageBox, "exec", side_effect=lambda *_: question() and 0),
                      mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), ""))):
            patch.start()
            self.addCleanup(patch.stop)

    def close_window(self, quit_cut=False):
        from PySide6.QtGui import QCloseEvent

        event = QCloseEvent()
        with mock.patch.object(self.window, "confirm", return_value=quit_cut):
            self.window.closeEvent(event)
        return event.isAccepted()

    def artwork(self):
        return self.window.artwork

    def send(self):
        self.window.send_from_design()

    def back_to_design(self):
        self.window.open_design()

    def show_design_view(self):
        self.window.show_workspace(False)

    def design_shown(self):
        return not self.window.send_open

    def refusal(self):
        return self.window.send_refusal(self.window.job, self.window.connection())

    def use_cut_file(self, project, **marks):
        self.window.forget_sent_design()
        self.window.use_artwork(replace(project.artwork("Cut"), **marks), "part.svg", kind=qt_gui.sources.CUT_FILE)

    def fresh_window(self):
        self.window = qt_gui.Window()
        with mock.patch.object(self.window, "check_device"):
            self.window.refresh_usb()

    def copies(self, options):
        self.window.set_matrix_copy(options)
        self.window.rebuild()

    def nested(self, options):
        self.window.job_nest = options
        self.window.sync_layout_marks()
        self.window.rebuild()

    def save_package(self, path):
        with mock.patch.object(self.window, "choose_output", return_value=path):
            self.window.save_package()

    def choose_marks(self):
        self.window.controls["registration"].setChecked(True)
        self.window.rebuild()

    def choose_page(self):
        window = self.window
        window.select("sheet", "A4")
        window.select("portrait", "landscape")
        window.select("mat", "none")
        window.controls["registration"].setChecked(True)
        window.rebuild()

    def open_cut_file(self, path):
        self.window.load_artwork(path)

    def open_bundle(self, path):
        self.window.load_bundle(path)

    def draw_in_design(self):
        self.window.open_design(blank=True)

    def hold_bundle(self, path):
        self.window.bundle, self.window.pdf = mock.Mock(rows=[{}]), path

    def handoff(self):
        with mock.patch.object(self.window, "review_design") as review, mock.patch.object(self.window, "show_send"):
            self.window.send_from_design()
        return ("apply" if review.called else "keep",)

    def start_cut(self, before=lambda: None, expect=True, force=False):
        """Press Send to Cutter and Cut. Returns what lets the cut finish, which returns what was sent."""
        window, cutter, queued = self.window, mock.MagicMock(can_read=False), []
        window.checking_status = False
        cutter.__enter__.return_value = cutter

        def confirm(*_args, **_kwargs):
            before()
            return True

        refused = mock.patch.object(window, "send_refusal", return_value="") if force else mock.MagicMock()
        with refused, mock.patch.object(window, "confirm", side_effect=confirm), \
                mock.patch.object(window.tasks, "run", side_effect=lambda work, done: queued.append((work, done))):
            window.confirm_send()

        def finish():
            with mock.patch.object(window, "open_link", return_value=cutter):
                for work, done in queued:
                    done(work(), None)
            return [call.args[0] for call in cutter.run.call_args_list]

        self.assertEqual(bool(queued), expect)
        return finish if expect else finish()

    def test_a_tab_chosen_while_send_is_on_view_shows_its_design(self):
        self.two()
        self.design.open_document(CIRCLE, None, "copy.svg")
        copy = self.design.document
        for chosen in (self.square, self.circle, copy):     # the last two are equal designs
            self.send()
            self.assertTrue(self.window.send_open)
            self.design.show_design(chosen)
            self.assertFalse(self.window.send_open)
        # A running cut keeps Send, whose Pause and Cancel it needs, and says so.
        self.send()
        finish = self.start_cut()
        self.window.last_message = ""
        self.design.show_design(self.square)
        self.assertTrue(self.window.send_open)
        self.assertIn("Wait for the cutter", self.window.last_message)
        finish()

    def test_edit_in_design_opens_a_cut_file_in_a_tab_of_its_own(self):
        self.two()
        self.use_cut_file(page(Shape("Rectangle", 5, 5, 10, 10)))
        self.window.edit_in_design()
        self.assertEqual(len(self.design.designs), 3)
        self.assertFalse(self.window.send_open)
        self.window.show_workspace(True)
        self.window.edit_in_design()
        self.assertEqual(len(self.design.designs), 3, "the same cut paths are not opened twice")

    def test_what_is_being_typed_stays_in_its_own_tab(self):
        self.two()
        self.design.begin_text()
        self.design.text_box.setPlainText("Hi")
        self.design.show_design(self.square)
        self.assertEqual(self.design.project, SQUARE)
        self.assertEqual([shape.kind for shape in self.circle.history.current.shapes][:1], ["Ellipse"])
        self.assertEqual(self.circle.history.current.shapes[-1].text.value, "Hi")

    def test_tabs_are_clicked_moved_and_closed(self):
        self.two()
        tabs = self.design.design_tabs
        self.assertTrue(tabs.isVisibleTo(self.design))
        tabs.setCurrentIndex(0)
        self.assertIs(self.design.document, self.square)
        tabs.moveTab(0, 1)
        self.assertEqual(self.names(), ["circle.svg", "square.svg"])
        self.assertIs(self.design.document, self.square)
        tabs.tabCloseRequested.emit(0)
        self.assertEqual((self.names(), self.tab_labels()), (["square.svg"], ["square.svg"]))
        self.assertFalse(tabs.isVisibleTo(self.design), "one design has its name in the header")


@unittest.skipUnless(gui is not None, "GTK and PyGObject are required")
class GtkTabTests(TabChecks, unittest.TestCase):
    def setUp(self):
        gtk_base.TestDesignWorkspace.setUp(self)     # its own settings folder
        self.window = gtk_base.TestDesignWorkspace.make_window(self)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.window.on_edit_template(blank=True)
        self.design = self.window.design
        self.asked = 0

    def commit(self, shapes, selection):
        self.design.commit(shapes, selection)

    def select(self, indices):
        self.design.set_selection(indices)

    def selection(self):
        return self.design.selected_indices()

    def zoom_in(self):
        self.design.canvas.zoom_by(1.25)

    def zoom(self):
        return self.design.canvas.zoom

    def draw_points(self, points):
        self.design.polygon[:] = points

    def undo(self):
        self.design.change_history(self.design.history.undo)

    def copy(self):
        self.design.menu_actions.lookup_action("copy").activate(None)

    def paste(self):
        self.design.menu_actions.lookup_action("paste").activate(None)

    def tab_labels(self):
        view = self.design.tab_view
        return [view.get_nth_page(at).get_title() for at in range(view.get_n_pages())]

    def save_as(self, path):
        self.design.write_design(path, None)

    def answer(self, choice, path=None, then=None):
        self.asked = 0
        answers = [name for name in (choice, then) if name]

        def present(alert, _parent):
            self.asked += 1
            alert.emit("response", answers.pop(0))

        for patch in (mock.patch.object(gui.Adw.AlertDialog, "present", present),
                      mock.patch.object(self.design, "file_dialog", side_effect=lambda _t, chosen, **_k: chosen(path))):
            patch.start()
            self.addCleanup(patch.stop)

    def close_window(self, quit_cut=False):
        window = self.window
        asked = gui.Adw.AlertDialog.present
        with mock.patch.object(window, "close") as close:
            if quit_cut:
                alerts = []
                with mock.patch.object(gui.Adw.AlertDialog, "present", lambda alert, _parent: alerts.append(alert)):
                    self.assertTrue(window.confirm_window_close())
                self.assertIs(gui.Adw.AlertDialog.present, asked)
                alerts[0].emit("response", "quit")
                return close.called
            return not window.confirm_window_close() or close.called

    def artwork(self):
        return self.window.imported

    def send(self):
        self.window.send_from_design()

    def back_to_design(self):
        self.window.on_edit_template()

    def show_design_view(self):
        self.window.show_workspace(False)

    def design_shown(self):
        return not self.window.send_open

    def refusal(self):
        return gui.sheet_refusal(self.window)

    def use_cut_file(self, project, **marks):
        self.window.set_artwork(replace(project.artwork("Cut"), **marks), "part.svg", kind=gui.sources.CUT_FILE)

    def fresh_window(self):
        self.window = gtk_base.TestDesignWorkspace.make_window(self)

    def copies(self, options):
        self.window.set_matrix_copy(options)
        self.window.on_changed()

    def nested(self, options):
        self.window.job_nest = options
        self.window.sync_layout_marks()
        self.window.on_changed()

    def save_package(self, path):
        with mock.patch.object(gui, "save_file", side_effect=lambda _p, _t, _n, chosen: chosen(path)):
            self.window.on_save_package()

    def choose_marks(self):
        self.window.r_register.set_active(True)

    def choose_page(self):
        window = self.window
        names = [window.r_sheet.get_model().get_string(at) for at in range(window.r_sheet.get_model().get_n_items())]
        window.r_sheet.set_selected(names.index("A4"))
        window.r_orient.set_selected(2)
        window.r_mat.set_selected(list(gui.graphtec.MAT_OPTIONS).index("none"))
        window.r_register.set_active(True)

    def open_cut_file(self, path):
        self.window.load_artwork_file(path)

    def open_bundle(self, path):
        self.window.load_bundle_path(path)

    def draw_in_design(self):
        self.window.on_edit_template(blank=True)

    def hold_bundle(self, path):
        self.window.pdf_bundle, self.window.pdf_path = mock.Mock(rows=[{}]), path
        self.addCleanup(setattr, self.window, "pdf_bundle", None)

    def handoff(self):
        with mock.patch.object(self.window, "review_design") as review, mock.patch.object(self.window, "show_send"):
            self.window.send_from_design()
        return ("apply" if review.called else "keep",)

    def start_cut(self, before=lambda: None, expect=True, force=False):
        """Press Send to Cutter and Cut. Returns what lets the cut finish, which returns what was sent."""
        window, cutter, alerts = self.window, mock.MagicMock(can_read=False), []
        window._checking_status = False
        cutter.__enter__.return_value = cutter
        connection = ("auto", (1, 2), None)
        patches = [mock.patch.object(window, "wireless_ready", return_value=True),
                   mock.patch.object(window, "_connection", return_value=connection),
                   mock.patch.object(gui.cutters, "usb_refusal", return_value=""),
                   mock.patch.object(gui.Adw.AlertDialog, "present", lambda alert, _parent: alerts.append(alert)),
                   mock.patch.object(gui.threading, "Thread")]
        if force:
            patches.append(mock.patch.object(gui, "sheet_refusal", return_value=""))
        with contextlib.ExitStack() as stack:
            thread = [stack.enter_context(patch) for patch in patches][4]
            window.on_cut()
            if alerts:
                before()
                alerts[0].emit("response", "cut")

        def finish():
            with mock.patch.object(gui.cutters, "open_link", return_value=cutter), \
                    mock.patch.object(window, "_idle", side_effect=lambda call, *args: call(*args)):
                if thread.called:
                    thread.call_args.kwargs["target"]()
            return [call.args[0] for call in cutter.run.call_args_list]

        self.assertEqual(thread.called, expect)
        return finish if expect else finish()

    def test_tabs_are_clicked_moved_and_closed(self):
        self.two()
        view = self.design.tab_view
        view.set_selected_page(view.get_nth_page(0))
        self.assertIs(self.design.document, self.square)
        view.reorder_last(view.get_nth_page(0))
        self.assertEqual(self.names(), ["circle.svg", "square.svg"])
        self.assertIs(self.design.document, self.square)
        view.close_page(view.get_nth_page(0))
        self.assertEqual((self.names(), self.tab_labels()), (["square.svg"], ["square.svg"]))
        self.edit()
        self.answer("cancel")
        view.close_page(view.get_nth_page(0))
        self.assertEqual((self.asked, self.names(), view.get_n_pages()), (1, ["square.svg"], 1))

    def test_a_file_dialog_answers_the_design_it_was_opened_from(self):
        self.two()
        target = self.folder / "circle.scc-template"

        class Chooser:
            def __init__(self, **_values):
                pass

            def save(self, _parent, _cancel, finish):
                Chooser.finish = lambda: finish(self, None)

            def save_finish(self, _result):
                return gui.Gio.File.new_for_path(str(target))

            set_initial_name = set_initial_folder = set_filters = lambda *_: None

        with mock.patch.object(gui.Gtk, "FileDialog", Chooser):
            self.design.save_as(None)
            self.design.show_design(self.square)
            Chooser.finish()
        self.assertEqual(editor_model.load_project(target), CIRCLE)
        self.assertEqual((self.circle.path, self.square.path), (target, None))


if __name__ == "__main__":
    unittest.main()
