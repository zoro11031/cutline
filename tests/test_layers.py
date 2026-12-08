"""Design layers that carry their material, tool holder and overrides to Send."""

from dataclasses import replace
import json
import pathlib
import tempfile
import unittest

from cutline import actions, editor_model, job

Shape, Layer, Project = editor_model.Shape, editor_model.Layer, editor_model.Project


def design(*layers, holder=None):
    shapes = (Shape('Rectangle', 20, 20, 30, 30, layer='Kiss'),
              Shape('Ellipse', 80, 20, 30, 30, layer='Die', holder=holder),
              Shape('Rectangle', 20, 80, 30, 30))
    return Project(279.4, 215.9, shapes, layers=layers)


class TestLayerFile(unittest.TestCase):
    def test_layers_round_trip_as_version_12(self):
        project = design(Layer('Die', material='Plain paper test', holder=2, overrides=(('force', 25), ('passes', 2))),
                         Layer('Kiss', visible=False, locked=True, cut=False, color='#ff6600'))
        self.assertEqual(editor_model.project_document(project)['version'], 12)
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'layers.scc-template'
            editor_model.save_project(target, project)
            self.assertEqual(editor_model.load_project(target), project)
        self.assertNotIn('layers', editor_model.project_document(design()),
                         'a design without layer settings stays readable by older releases')

    def test_unusable_layers_are_refused(self):
        document = editor_model.project_document(design(Layer('Die')))
        good = document['layers'][0]
        cases = {
            'version 12': dict(document, version=11),
            'cannot override': dict(document, layers=[dict(good, overrides=[['blade', 3]])]),
            'from 1 to 33': dict(document, layers=[dict(good, overrides=[['force', 40]])]),
            'whole number': dict(document, layers=[dict(good, overrides=[['passes', 1.5]])]),
            'twice': dict(document, layers=[dict(good, overrides=[['force', 5], ['force', 6]])]),
            'holder 1 or 2': dict(document, layers=[dict(good, holder=3)]),
            'invalid color': dict(document, layers=[dict(good, color='red')]),
            'share a name': dict(document, layers=[good, good]),
            'needs a name': dict(document, layers=[dict(good, name=' ')]),
            'Invalid template layers': dict(document, layers=[dict(good, colour='red')]),
        }
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / 'bad.scc-template'
            for message, broken in cases.items():
                with self.subTest(message):
                    target.write_text(json.dumps(broken))
                    with self.assertRaisesRegex(ValueError, message):
                        editor_model.load_project(target)


class TestLayerSend(unittest.TestCase):
    def test_send_takes_each_layers_material_holder_and_cut_order(self):
        project = design(Layer('Die', material='Plain paper test', holder=2), Layer('Kiss'))
        self.assertEqual(editor_model.send_defaults(project, project.artwork()), {
            'Die': (True, 'Plain paper test', 2, 1),
            'Kiss': (True, actions.CURRENT_SETTINGS, None, 2),
            'Cut': (True, actions.CURRENT_SETTINGS, None, 3)})

    def test_a_shapes_own_holder_still_picks_that_holders_settings(self):
        project = design(Layer('Die', material='Plain paper test', holder=2), holder=1)
        rows = editor_model.send_defaults(project, project.artwork())
        self.assertEqual(rows['Die / Tool Holder 1 settings'], (True, actions.HOLDER_SETTINGS[1], None, 1))

    def test_hidden_or_uncut_layers_send_nothing(self):
        for layer in (Layer('Kiss', visible=False), Layer('Kiss', cut=False)):
            with self.subTest(layer):
                project = design(layer)
                # The rectangle naming no layer sits on the first one, Kiss, so it goes with it.
                self.assertEqual(list(actions.group_paths(project.artwork().paths, 'layer')), ['Die'])
        only_kiss = replace(design(Layer('Kiss', cut=False)), shapes=design().shapes[:1])
        self.assertEqual(editor_model.send_handoff(only_kiss, None, None), ('empty', None))

    def test_overrides_reach_the_cut_over_the_material(self):
        project = design(Layer('Die', material='Plain paper test', overrides=(('force', 7), ('passes', 3))))
        drawing = project.artwork()
        overrides = editor_model.send_overrides(project, drawing)
        self.assertEqual(overrides, {'Die': (('force', 7), ('passes', 3))})

        def settings(extra):
            plan = job.build(imported=drawing, send_mode='layer', offset_mm=(0, 0),
                             assignments=(actions.Assignment('Die', 'Plain paper test', None, extra),))
            self.assertEqual(plan.blocked, [])
            return plan.action_groups[0].settings

        plain, layered = settings(()), settings(overrides['Die'])
        self.assertNotEqual((plain.force, plain.passes), (7, 3), 'the material alone must differ for this to measure')
        self.assertEqual((layered.force, layered.passes), (7, 3))
        self.assertEqual(layered.speed, plain.speed, 'a value the layer does not set comes from the material')
        self.assertEqual(actions.describe_overrides(overrides['Die']), 'force 7, passes 3')


class TestLayerEditing(unittest.TestCase):
    def test_layers_from_a_file_are_listed_after_the_saved_ones(self):
        project = design(Layer('Die', material='Cardstock'))
        self.assertEqual([layer.name for layer in editor_model.layer_list(project)], ['Die', 'Kiss'])

    def test_a_new_layer_takes_the_next_free_name(self):
        project, name = editor_model.add_layer(design())
        self.assertEqual(name, 'Layer 1')
        project, name = editor_model.add_layer(project)
        self.assertEqual(name, 'Layer 2')
        self.assertEqual([layer.name for layer in project.layers], ['Layer 2', 'Layer 1', 'Kiss', 'Die'],
                         'a new layer goes on top, as in Illustrator')

    def test_a_layers_eye_and_lock_sit_over_its_objects_and_never_change_them(self):
        base = design()
        project = editor_model.update_layer(base, 'Kiss', visible=False, locked=True)
        self.assertEqual([(s.visible, s.locked) for s in project.shapes], [(s.visible, s.locked) for s in base.shapes],
                         "the objects' own eye and lock stay as they were")
        kiss, die, loose = project.shapes
        self.assertEqual(loose.layer, 'Kiss', 'an object on no layer is pinned to the first one when layers change')
        self.assertEqual([editor_model.shown(project, s) for s in (kiss, die, loose)], [False, True, False])
        self.assertEqual([editor_model.locked(project, s) for s in (kiss, die, loose)], [True, False, True])
        self.assertTrue(editor_model.has_locked(project.shapes, (0,), project.layers))
        self.assertEqual(list(actions.group_paths(project.artwork().paths, 'layer')), ['Die'])

    def test_an_object_hidden_on_its_own_stays_hidden_when_its_layer_is_shown_again(self):
        own = replace(design(), shapes=(replace(design().shapes[0], visible=False), *design().shapes[1:]))
        hidden = editor_model.update_layer(own, 'Kiss', visible=False)
        shown = editor_model.update_layer(hidden, 'Kiss', visible=True)
        self.assertFalse(shown.shapes[0].visible)
        self.assertFalse(editor_model.shown(shown, shown.shapes[0]))
        with_visible = replace(design(Layer('Kiss', visible=False)), shapes=design().shapes)
        self.assertTrue(editor_model.shown(editor_model.update_layer(with_visible, 'Kiss', visible=True),
                                           with_visible.shapes[0]), 'an object left visible shows with its layer')

    def test_renaming_a_layer_renames_it_on_its_objects_and_refuses_a_taken_name(self):
        project = editor_model.update_layer(design(Layer('Kiss', material='Cardstock')), 'Kiss', name='Kiss cut')
        self.assertEqual(project.shapes[0].layer, 'Kiss cut')
        self.assertEqual(project.layers[0], Layer('Kiss cut', material='Cardstock',
                                                  color=editor_model.layer_color(Layer('Kiss'))),
                         'a renamed layer keeps the color it had')
        with self.assertRaisesRegex(ValueError, 'already has that name'):
            editor_model.update_layer(project, 'Kiss cut', name='Die')
        with self.assertRaisesRegex(ValueError, 'from 1 to 33'):
            editor_model.update_layer(project, 'Die', overrides=(('force', 99),))

    def test_layers_take_illustrators_colors_and_keep_them_when_moved(self):
        self.assertEqual([editor_model.layer_color(Layer(f'Layer {n}')) for n in (1, 2, 3, 11)],
                         ['#4f80ff', '#ff4f4f', '#4fff4f', '#4f80ff'], 'Light Blue, Red, Green, then round again')
        self.assertEqual(editor_model.layer_color(Layer('Kiss', color='#123456')), '#123456')
        project = design(Layer('Kiss'), Layer('Die'))
        kiss = editor_model.layer_color(Layer('Kiss'))
        moved = editor_model.place_layer(project, 'Kiss', 1)
        self.assertEqual([layer.name for layer in moved.layers], ['Die', 'Kiss'])
        self.assertEqual(editor_model.layer_color(moved.layers[1]), kiss)
        self.assertEqual(editor_model.selection_color(project, (0,)), kiss, 'the Kiss rectangle is marked in its color')
        self.assertIsNone(editor_model.selection_color(project, (0, 1)), 'a selection on two layers has no one color')
        shapes = (Shape('Rectangle', 20, 20, 30, 30, layer='Kiss'), Shape('Ellipse', 80, 20, 30, 30, layer='Die'))
        colored = Project(279.4, 215.9, shapes, layers=(Layer('Die', color='#123456'), Layer('Kiss')))
        plain = Project(279.4, 215.9, shapes, layers=(Layer('Die'), Layer('Kiss')))
        self.assertEqual(editor_model.send_defaults(colored, colored.artwork()),
                         editor_model.send_defaults(plain, plain.artwork()),
                         'a color is no cut setting: Send keeps its rows and their order')
        self.assertIn('layers', editor_model.project_document(Project(279.4, 215.9, (), layers=(Layer('Layer 1', color='#ff4f4f'),))),
                      'a lone Layer 1 given a color is saved with it')
        lone = Project(279.4, 215.9, (Shape('Rectangle', 20, 20, 30, 30),))
        back = editor_model.update_layer(editor_model.update_layer(lone, 'Layer 1', name='Kiss'), 'Kiss', name='Layer 1')
        self.assertNotIn('layers', editor_model.project_document(back),
                         'Layer 1 renamed and back is untouched again: it keeps its own default color')

    def test_deleting_a_layer_deletes_its_objects_and_the_last_one_stays(self):
        project = editor_model.with_layers(design(Layer('Kiss')))
        self.assertEqual([shape.layer for shape in project.shapes], ['Kiss', 'Die', 'Kiss'],
                         'an object on no layer joins the first')
        project = editor_model.remove_layer(project, 'Kiss')
        self.assertEqual([shape.layer for shape in project.shapes], ['Die'], "the Kiss layer's objects went with it")
        self.assertEqual([layer.name for layer in project.layers], ['Die'])
        with self.assertRaisesRegex(ValueError, 'at least one layer'):
            editor_model.remove_layer(project, 'Die')

    def test_layer_order_is_cut_order(self):
        project = editor_model.move_layer(design(Layer('Kiss', material='Cardstock'), Layer('Die')), 'Die', -1)
        self.assertEqual([layer.name for layer in project.layers], ['Die', 'Kiss'])
        self.assertEqual(list(editor_model.send_defaults(project, project.artwork()))[:2], ['Die', 'Kiss'])

    def test_objects_moved_to_a_hidden_layer_disappear_but_keep_their_own_eye(self):
        project = editor_model.update_layer(design(Layer('Kiss')), 'Kiss', visible=False)
        moved = editor_model.move_to_layer(project, (2,), 'Kiss')
        self.assertEqual((moved.shapes[2].layer, moved.shapes[2].visible), ('Kiss', True))
        self.assertFalse(editor_model.shown(moved, moved.shapes[2]))

    def test_a_hidden_layer_does_not_print_snap_or_match_colours(self):
        from cutline import sticker_print

        filled = replace(design().shapes[0], fill='#ff0000')
        project = replace(design(Layer('Kiss', visible=False)), shapes=(filled, *design().shapes[1:]))
        printed, _, _ = sticker_print.export_readiness(project)
        self.assertNotIn(filled, printed)
        self.assertEqual(editor_model.matching_color(project.shapes, (0,), 'stroke', editor_model.hidden_layers(project)),
                         (1, 2))
        def snap(hidden):
            return editor_model.snap_move(project.shapes, (2,), 1, 0, 279.4, 215.9, 1.5, hidden=hidden)
        self.assertEqual(snap(frozenset()), (0, 0), 'control: the visible Kiss rectangle snaps it back')
        self.assertEqual(snap(editor_model.hidden_layers(project)), (1, 0), 'no snapping to a hidden layer')


if __name__ == '__main__':
    unittest.main()
