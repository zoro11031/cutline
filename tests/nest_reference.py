"""Deterministic nesting inputs shared by the nesting reference test."""

from __future__ import annotations

import random

from cutline import editor_model as model, transforms

# (count, area, padding, rotations, seed)
CASES = (
    (10, (5.0, 7.0, 120.0, 90.0), 1.0, 4, 1),
    (10, (0.0, 0.0, 60.0, 40.0), 0.0, 1, 2),
    (50, (10.0, 10.0, 300.0, 200.0), 1.0, 4, 3),
    (50, (10.0, 10.0, 200.0, 150.0), 2.5, 8, 4),
    (50, (0.0, 0.0, 400.0, 300.0), 0.0, 1, 5),
    (150, (12.5, 18.0, 500.0, 400.0), 1.0, 4, 6),
    (150, (0.0, 0.0, 300.0, 250.0), 3.0, 2, 7),
    (150, (0.0, 0.0, 600.0, 500.0), 0.5, 3, 8),
    (300, (0.0, 0.0, 600.0, 500.0), 1.0, 4, 9),
    (300, (20.0, 20.0, 400.0, 350.0), 2.0, 1, 10),
)


def make_shapes(count: int, seed: int):
    rng = random.Random(seed)
    shapes = []
    for _ in range(count):
        w = rng.choice((8.0, 12.0, 20.0, 25.5, 30.0, 45.0, 63.0, 88.0)) + rng.random() * 4
        h = rng.choice((8.0, 12.0, 20.0, 25.5, 30.0, 45.0, 63.0, 88.0)) + rng.random() * 4
        shapes.append(model.Shape("Rectangle", rng.uniform(0, 300), rng.uniform(0, 300), w, h))
    return tuple(shapes)


def run_case(case):
    count, area, padding, rotations, seed = case
    shapes = make_shapes(count, seed)
    out, placed, left_out = transforms.nest(
        shapes, range(len(shapes)), area, padding=padding, rotations=rotations)
    rows = []
    for shape in out:
        box = model.bounds((shape,))
        rows.append([shape.rotation, box.x, box.y, box.w, box.h])
    return {"placed": list(placed), "left_out": list(left_out), "shapes": rows}
