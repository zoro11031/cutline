"""Golden tests for the native toolpath kernels in cutline_core.

tests/fixtures/golden/toolpath/scheduling.json holds the nesting depths and the
cutting order that the native core produced before the Python copies were
removed. The Python path agreed with every value. Schedules are stored as the
source order plus a SHA-256 of the pen-down vertices, so a change in any vertex
fails the test.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import unittest
from pathlib import Path

from cutline import graphtec, template, toolpath

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden" / "toolpath" / "scheduling.json"
DATA = json.loads(GOLDEN.read_text())


def _rect(x, y, w, h, closed=True):
    return template.CutPath(
        ((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
        closed=closed,
    )


def _polygon(rng, cx, cy, radius, count, jitter=0.0):
    turn = rng.uniform(0.0, 2.0 * math.pi)
    return tuple(
        (
            cx + radius * (1.0 + rng.uniform(-jitter, jitter)) * math.cos(turn + 2.0 * math.pi * k / count),
            cy + radius * (1.0 + rng.uniform(-jitter, jitter)) * math.sin(turn + 2.0 * math.pi * k / count),
        )
        for k in range(count)
    )


def _sheet_200():
    """Fifty cards, each with two cutouts and a score line: 200 paths, shuffled with a seed."""
    rng = random.Random(20261215)
    paths = []
    for row in range(5):
        for col in range(10):
            ox = 10.0 + col * 26.0
            oy = 10.0 + row * 38.0
            paths.append(_rect(ox, oy, 24.0, 34.0, closed=True))
            paths.append(template.CutPath(_polygon(rng, ox + 12.0, oy + 12.0, 6.5, 12, 0.1), closed=True))
            paths.append(template.CutPath(_polygon(rng, ox + 12.0, oy + 12.0, 2.5, 8, 0.05), closed=True))
            paths.append(template.CutPath(((ox + 4.0, oy + 26.0), (ox + 20.0, oy + 26.0)), closed=False))
    rng.shuffle(paths)
    assert len(paths) == 200
    return paths


def _noise_scene(crossing):
    """A triangle on edge a-b inside a border with edge c-d, for one rounding crossing.

    The border is built around the two edges in the line's frame, with its other
    sides cut into many short edges, so the two edges land in different cells.
    """
    a, b, c, d = (tuple(p) for p in crossing)
    length = math.dist(a, d)
    dx, dy = (d[0] - a[0]) / length, (d[1] - a[1]) / length
    ts = [(p[0] - a[0]) * dx + (p[1] - a[1]) * dy for p in (a, b, c, d)]
    span = ts[3] - ts[0]

    def at(t, n):
        return (a[0] + t * dx - n * dy, a[1] + t * dy + n * dx)

    triangle = (a, b, at((ts[0] + ts[1]) / 2, -(ts[1] - ts[0]) / 2))
    corners = [(ts[3], -span), (ts[0] - span / 2, -span), (ts[0] - span / 2, span),
               ((ts[1] + ts[2]) / 2, span)]
    border = [c, d]
    for (t, n), (t2, n2) in zip([(ts[3], 0)] + corners, corners + [(ts[2], 0)]):
        border.extend(at(t + (t2 - t) * k / 200, n + (n2 - n) * k / 200) for k in range(1, 201))
    border.pop()            # that last point is c again
    return [(0, tuple(border), True), (1, triangle, True)]


def _digest(result):
    body = [[i, [[x, y] for x, y in verts]] for i, verts in result]
    return hashlib.sha256(json.dumps(body, separators=(",", ":")).encode()).hexdigest()


def _contours(paths):
    return [(i, p.points, p.closed) for i, p in enumerate(paths)]


def _paths_from(key):
    if key == "sheet_200":
        return _sheet_200()
    return [template.CutPath(tuple(map(tuple, points)), closed) for points, closed in DATA["inputs"][key]]


class TestInteriorDepthsGolden(unittest.TestCase):
    def test_depths_match_golden(self):
        for case in DATA["depths"]:
            with self.subTest(case=case["name"]):
                if "crossing" in case:
                    contours = _noise_scene(case["crossing"])
                else:
                    contours = [(i, tuple(map(tuple, pts)), closed) for i, pts, closed in case["contours"]]
                self.assertEqual(toolpath._interior_depths(contours),
                                 {i: d for i, d in case["depths"]})

    def test_sheet_of_200_paths_matches_golden(self):
        contours = _contours(_sheet_200())
        self.assertEqual(toolpath._interior_depths(contours),
                         {i: d for i, d in DATA["sheet_200_depths"]})

    def test_nested_holes_and_touching_boundaries(self):
        contours = [(i, tuple(map(tuple, pts)), closed) for i, (pts, closed) in
                    enumerate(DATA["inputs"]["nested"])]
        depths = toolpath._interior_depths(contours)
        self.assertEqual(depths, {i: d for i, d in DATA["nested_depths"]})
        self.assertEqual(depths[4], 3)  # deep_a1 inside hole_a1 inside mid_a inside outer
        self.assertEqual(depths[6], 2)  # inside_b inside mid_b inside outer
        self.assertEqual(depths[7], 1)  # crossing_b crosses mid_b, inside outer
        self.assertEqual(depths[8], 0)  # touching_outer shares edge with outer

    def test_two_rings_of_800_points(self):
        def ring(radius):
            return tuple((100 + radius * math.cos(2 * math.pi * k / 800),
                          100 + radius * math.sin(2 * math.pi * k / 800)) for k in range(800))
        contours = [(0, ring(60), True), (1, ring(45), True)]
        self.assertEqual(toolpath._interior_depths(contours), {0: 0, 1: 1})


class TestScheduleGolden(unittest.TestCase):
    def test_schedules_match_golden(self):
        for case in DATA["schedules"]:
            with self.subTest(case=case["name"], start=case["start"]):
                paths = _paths_from(case["paths"])
                settings = graphtec.CutSettings(**case["settings"])
                result = toolpath.schedule(paths, settings, start=tuple(case["start"]))
                self.assertEqual([i for i, _ in result], case["order"])
                self.assertEqual(_digest(result), case["sha256"])


class TestNativeRefusals(unittest.TestCase):
    """Input the native core cannot take exactly is refused, not computed another way."""

    def test_integer_coordinates_beyond_the_native_limit_are_refused(self):
        big = 1 << 40
        contours = [(0, ((0, 0), (big, 0), (big, big), (0, big)), True),
                    (1, ((10, 10), (20, 10), (20, 20), (10, 20)), True)]
        with self.assertRaisesRegex(ValueError, "beyond"):
            toolpath._interior_depths(contours)
        outer = template.CutPath(((0, 0), (big, 0), (big, big), (0, big)), closed=True)
        with self.assertRaisesRegex(ValueError, "beyond"):
            toolpath.schedule([outer], graphtec.CutSettings(interior_first=True))

    def test_non_finite_coordinates_are_refused(self):
        contours = [(0, ((0.0, 0.0), (10.0, 0.0), (float("nan"), 10.0)), True)]
        with self.assertRaisesRegex(ValueError, "not finite"):
            toolpath._interior_depths(contours)

    def test_malformed_points_and_empty_paths_are_refused(self):
        with self.assertRaisesRegex(ValueError, "2D"):
            toolpath._interior_depths([(0, ((0.0, 0.0, 0.0), (1.0, 0.0)), True)])
        with self.assertRaisesRegex(ValueError, "at least one point"):
            toolpath._interior_depths([(0, (), True)])

    def test_unknown_path_order_is_refused(self):
        paths = [_rect(0.0, 0.0, 10.0, 10.0)]
        with self.assertRaisesRegex(ValueError, "Unknown path or pass order"):
            toolpath.schedule(paths, graphtec.CutSettings(path_order="spiral"))


if __name__ == "__main__":
    unittest.main()
