"""Pause after a layer: Studio stops sending after the group and waits for Resume; no command is sent."""

import threading
import unittest

from cutline import actions, config, editor_model as em, graphtec, presets, transport


def two_layers(pause=True):
    shapes = (em.Shape("Rectangle", 10, 10, 30, 30, radius=0, layer="A"),
              em.Shape("Rectangle", 60, 10, 30, 30, radius=0, layer="B"))
    return em.Project(216, 279, shapes, layers=(em.Layer("A", pause_after=pause), em.Layer("B")))


class TestGroups(unittest.TestCase):
    def test_the_layer_group_carries_the_pause_and_resolve_moves_it_off_the_settings(self):
        project = two_layers()
        drawing = em.artwork(project.shapes, 216, 279, layers=project.layers)
        overrides = em.send_overrides(project, drawing)
        self.assertEqual(overrides, {"A": (("pause_after", 1),)})
        device = graphtec.device_by_name("Silhouette Cameo 4")
        preset = presets.get(config.DEFAULT_PRESET, device.name)
        current = graphtec.CutSettings()
        groups = actions.resolve(drawing.paths, "layer",
                                 tuple(actions.Assignment(k, actions.CURRENT_SETTINGS, None, overrides.get(k, ()))
                                       for k in ("A", "B")),
                                 preset, current, device)
        self.assertEqual([g.pause_after for g in groups], [True, False])
        self.assertFalse(hasattr(groups[0].settings, "pause_after"))

    def test_staged_passes_pause_once_after_the_full_passes(self):
        from cutline.template import CutPath
        group = actions.CutGroup("A", None, graphtec.CutSettings(passes=3, light_passes=1),
                                 (CutPath(((0, 0), (1, 0), (1, 1)), True),), pause_after=True)
        staged = actions.stage_passes((group,))
        self.assertEqual([g.pause_after for g in staged], [False, True])

    def test_the_overrides_show_the_pause_in_words(self):
        self.assertEqual(actions.describe_overrides((("force", 25), ("pause_after", 1))), "force 25, pause after")


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.job = graphtec.CutJob(graphtec.device_by_name("Silhouette Cameo 4"), graphtec.CutSettings(),
                                   registration=False)
        self.square = ((10.0, 10.0), (40.0, 10.0), (40.0, 40.0), (10.0, 40.0))
        from cutline.template import CutPath
        self.groups = [(graphtec.CutSettings(), (CutPath(self.square, True),)),
                       (graphtec.CutSettings(), (CutPath(self.square, True),))]

    def test_a_pause_step_follows_the_group_and_adds_no_bytes(self):
        plain = self.job.plan_matrix(self.groups, wait_between=True)
        paused = self.job.plan_matrix(self.groups, wait_between=True, pause_after={0})
        self.assertEqual([s.kind for s in paused].count("pause"), 1)
        self.assertEqual(b"".join(s.data for s in plain), b"".join(s.data for s in paused))
        index = [s.kind for s in paused].index("pause")
        self.assertEqual(paused[index - 1].note, "1 path(s)")

    def test_no_pause_after_the_last_group(self):
        paused = self.job.plan_matrix(self.groups, wait_between=True, pause_after={1})
        self.assertNotIn("pause", [s.kind for s in paused])


class _Fake(transport.Transport):
    name = "fake"
    can_read = True

    def __init__(self):
        self.device = graphtec.device_by_name("Silhouette Cameo 4")
        self.written = []

    def write(self, data):
        self.written.append(data)
        return len(data)

    def read(self, timeout_ms=0):
        return b"0\x03"

    def status(self):
        return "ready"

    def close(self):
        pass


class TestTransport(unittest.TestCase):
    def steps(self):
        return (graphtec.Step("write", b"A\x03"), graphtec.Step("pause", note="Paused after layer A."),
                graphtec.Step("write", b"B\x03"))

    def test_without_pause_control_the_job_is_refused_before_anything_is_sent(self):
        fake = _Fake()
        with self.assertRaisesRegex(transport.TransportError, "pauses after a layer"):
            fake.run(self.steps())
        self.assertEqual(fake.written, [])

    def test_the_job_waits_at_the_pause_until_resumed(self):
        fake = _Fake()
        changed = threading.Event()
        control = transport.CutControl(changed.set)
        done = threading.Event()
        threading.Thread(target=lambda: (fake.run(self.steps(), control=control), done.set()), daemon=True).start()
        for _ in range(200):
            if control.state == "paused":
                break
            threading.Event().wait(0.01)
        self.assertEqual(control.state, "paused")
        self.assertEqual(fake.written, [b"A\x03"])
        self.assertIn("Paused after layer A.", control.status_text)
        control.toggle_pause()
        self.assertTrue(done.wait(2))
        self.assertEqual(fake.written, [b"A\x03", b"B\x03"])

    def test_a_dry_run_reports_the_pause(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as folder:
            out = transport.FileTransport(os.path.join(folder, "x.bin"), graphtec.device_by_name("Silhouette Cameo 4"))
            log = []
            out.run(self.steps(), log.append)
            out.close()
        self.assertTrue(any("Paused after layer A." in line for line in log))



class TestCommandLine(unittest.TestCase):
    def test_enter_resumes_and_end_of_input_cancels(self):
        from unittest import mock
        from cutline import cli
        for answer, state in ((lambda *_: "", "running"), (mock.Mock(side_effect=EOFError), "canceling")):
            with self.subTest(state=state), mock.patch("builtins.input", answer):
                control = cli._resume_on_enter()
                control.pause_here("Paused after cut group 1.")
                for _ in range(200):
                    if control.state != "paused":
                        break
                    threading.Event().wait(0.01)
                self.assertEqual(control.state, state)


if __name__ == "__main__":
    unittest.main()
