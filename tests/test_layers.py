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
                         Layer('Kiss', visible=False, locked=True, cut=False))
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
                self.assertEqual(list(actions.group_paths(project.artwork().paths, 'layer')), ['Die', 'Cut'])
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


if __name__ == '__main__':
    unittest.main()
