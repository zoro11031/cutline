"""Filled path operations return the same rings, in the same order."""

import unittest

from cutline import vector_regions as vr


def sq(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def r(*points):
    return tuple(tuple(map(float, p)) for p in points)


def same_start(value):
    """Each ring turned to begin at its lowest point: GEOS versions begin the same ring at different ones."""
    if value and isinstance(value[0], tuple) and value[0] and isinstance(value[0][0], float):
        first = value.index(min(value))
        return value[first:] + value[:first]
    return type(value)(same_start(v) if isinstance(v, (tuple, list)) else v for v in value)


class VectorRegionsTests(unittest.TestCase):
    def setUp(self):
        try:
            vr._library()
        except ValueError:
            self.skipTest("GEOS is not installed")

    def assertRings(self, got, want):
        self.assertEqual(same_start(got), same_start(want))

    def test_weld_keeps_hole(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        self.assertRings(
            vr.modify("Weld", [[sq(0, 0, 40, 40), sq(10, 10, 10, 10)]]),
            (r((0, 0), (0, 40), (40, 40), (40, 0)), r((10, 10), (20, 10), (20, 20), (10, 20))))

    def test_weld_touching_squares(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        self.assertRings(
            vr.modify("Weld", [[sq(0, 0, 10, 10)], [sq(10, 0, 10, 10)]]),
            (r((0, 0), (0, 10), (10, 10), (20, 10), (20, 0), (10, 0)),))

    def test_subtract_to_nothing(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        self.assertEqual(vr.modify("Subtract", [[sq(0, 0, 10, 10)], [sq(-1, -1, 20, 20)]]), ())

    def test_divide(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        pieces = vr.divide([[sq(0, 0, 20, 20)], [sq(10, 10, 20, 20)]])
        self.assertEqual([owner for owner, _ in pieces], [0, 1, 1])
        self.assertRings(pieces[0][1], ((r((20, 10), (20, 0), (0, 0), (0, 20), (10, 20), (10, 10)),),))

    def test_subtract_all_and_crop(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        shapes = [[sq(0, 0, 20, 20)], [sq(10, 10, 20, 20)]]
        self.assertRings(vr.subtract_all(shapes), [
            ((r((0, 0), (0, 20), (10, 20), (10, 10), (20, 10), (20, 0)),),),
            ((r((10, 10), (10, 30), (30, 30), (30, 10)),),)])
        self.assertRings(vr.crop(shapes), ((r((10, 20), (20, 20), (20, 10), (10, 10)),),))
        self.assertEqual(vr.crop([[sq(0, 0, 5, 5)], [sq(9, 9, 5, 5)]]), ())

    def test_erase_and_slice(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        out = vr.erase([(True, [sq(0, 0, 10, 10)]), (False, [[(0, 0), (30, 0)]]), (True, [sq(50, 50, 5, 5)])],
                       [(-5, 5), (15, 5)], 1)
        self.assertRings(out[0], ((r((0, 0), (0, 4), (10, 4), (10, 0)),), (r((0, 6), (0, 10), (10, 10), (10, 6)),)))
        self.assertEqual(out[1:], [None, None])
        self.assertRings(vr.slice_contours([sq(0, 0, 10, 10)], (-5, 5), (15, 5)),
                         ((r((10, 5), (10, 0), (0, 0), (0, 5)),), (r((0, 5), (0, 10), (10, 10), (10, 5)),)))


if __name__ == "__main__":
    unittest.main()
