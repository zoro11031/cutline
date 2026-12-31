"""Insets of a closed outline, and a spiral that works inward through them."""

from __future__ import annotations

import math

from . import geometry, vector_regions

MAX_RINGS = 400
MAX_POINTS = 100_000
MIN_RING_MM = 0.2       # smaller than this is a dent, and too small for a saved object


def inset(rings, distance):
    """The outline moved inward, without pieces too small to press."""
    if distance <= 0:
        return tuple(rings)
    moved = vector_regions.modify("Offset", (rings,), distance=-distance, join="corner")
    return tuple(ring for ring in moved if min(_size(ring)) >= MIN_RING_MM)


def _size(ring):
    left, top, right, bottom = geometry.points_bounds(ring)
    return right - left, bottom - top


def levels(rings, start, spacing, too_dense):
    """(depth, rings) from `start` inward until nothing is left. Raises ValueError with the text
    `too_dense` when there are too many."""
    found, points = [], 0
    while True:
        depth = start + len(found) * spacing
        level = inset(rings, depth)
        if not level:
            return found
        points += sum(map(len, level))
        if len(found) == MAX_RINGS or points > MAX_POINTS:
            raise ValueError(too_dense)
        found.append((depth, level))


def _nearest(ring, point):
    """(distance, edge index, place) of the closest place on a ring to a point."""
    best = (math.inf, 0, point)
    x, y = point
    for i, ((ax, ay), (bx, by)) in enumerate(zip(ring, (*ring[1:], ring[0]))):
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = min(max(((x - ax) * dx + (y - ay) * dy) / length, 0.0), 1.0) if length else 0.0
        place = ax + t * dx, ay + t * dy
        distance = math.dist(point, place)
        if distance < best[0]:
            best = distance, i, place
    return best


def _turn(ring, edge, place):
    """Once around a ring from a place on one of its edges back to it."""
    points = [place, *ring[edge + 1:], *ring[:edge + 1], place]
    return [p for i, p in enumerate(points) if not i or math.dist(p, points[i - 1]) > 1e-9]


def spiral(levels):
    """Lines that work inward one turn at a time without lifting. A turn steps in to the next one
    only where the step stays inside the shape; elsewhere a new line starts."""
    lines, ends = [], []
    for depth, rings in levels:
        waiting, ends = ends, []
        for ring in rings:
            found = min(((*_nearest(ring, line[-1]), line) for line in waiting), key=lambda f: f[0], default=None)
            # A place on this turn is at least `depth` inside the outline, so a shorter step cannot cross it.
            if found and found[0] <= depth + 1e-6:
                _distance, edge, place, line = found
                waiting = [other for other in waiting if other is not line]
            else:
                # Mid-edge, where the next turn in is closest.
                edge = max(range(len(ring)), key=lambda i: math.dist(ring[i], ring[(i + 1) % len(ring)]))
                (ax, ay), (bx, by) = ring[edge], ring[(edge + 1) % len(ring)]
                place, line = ((ax + bx) / 2, (ay + by) / 2), []
                lines.append(line)
            line.extend(_turn(ring, edge, place))
            ends.append(line)
    return lines
