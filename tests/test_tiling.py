"""Tests for cutline.tiling."""

from __future__ import annotations

import unittest

from cutline.template import CutPath
from cutline.tiling import TilePage, TileSpec, tile_paths


def _rect_path(x0: float, y0: float, x1: float, y1: float, label: str = "rect") -> CutPath:
    return CutPath(
        points=((x0, y0), (x1, y0), (x1, y1), (x0, y1)),
        closed=True,
        label=label,
    )


def _segments(path: CutPath) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    pts = list(path.points)
    if path.closed and pts:
        pts.append(pts[0])
    return list(zip(pts, pts[1:]))


class TestTiling(unittest.TestCase):
    def test_single_tile_passthrough_keeps_closed_contour_closed(self) -> None:
        rect = _rect_path(10.0, 20.0, 60.0, 80.0, label="card")
        spec = TileSpec(tile_width_mm=100.0, tile_height_mm=100.0, overlap_mm=5.0)
        pages = tile_paths([rect], spec, bounds=(0.0, 0.0, 100.0, 100.0))

        self.assertEqual(len(pages), 1)
        page = pages[0]
        self.assertIsInstance(page, TilePage)
        self.assertEqual((page.col, page.row), (0, 0))
        self.assertEqual((page.origin_x_mm, page.origin_y_mm), (0.0, 0.0))
        self.assertEqual((page.width_mm, page.height_mm), (100.0, 100.0))
        self.assertEqual(len(page.paths), 1)
        self.assertTrue(page.paths[0].closed)
        self.assertEqual(page.paths[0].points, rect.points)
        self.assertEqual(page.paths[0].label, "card")

    def test_2x2_split_of_closed_rectangle_emits_open_runs_without_boundary_seams(self) -> None:
        rect = _rect_path(10.0, 10.0, 190.0, 190.0)
        spec = TileSpec(tile_width_mm=100.0, tile_height_mm=100.0, overlap_mm=0.0)
        pages = tile_paths([rect], spec, bounds=(0.0, 0.0, 200.0, 200.0))

        self.assertEqual(len(pages), 4)
        for page in pages:
            self.assertTrue(page.paths)
            for path in page.paths:
                self.assertFalse(path.closed)
                for (ax, ay), (bx, by) in _segments(path):
                    # No segment may lie along an interior cut seam (x=100 or y=100 in board space).
                    if page.col == 0:
                        self.assertFalse(abs(ax - 100.0) < 1e-9 and abs(bx - 100.0) < 1e-9)
                    else:
                        self.assertFalse(abs(ax - 0.0) < 1e-9 and abs(bx - 0.0) < 1e-9)
                    if page.row == 0:
                        self.assertFalse(abs(ay - 100.0) < 1e-9 and abs(by - 100.0) < 1e-9)
                    else:
                        self.assertFalse(abs(ay - 0.0) < 1e-9 and abs(by - 0.0) < 1e-9)

    def test_overlap_region_is_shared_between_adjacent_tiles(self) -> None:
        line = CutPath(points=((0.0, 50.0), (190.0, 50.0)), closed=False)
        spec = TileSpec(tile_width_mm=100.0, tile_height_mm=100.0, overlap_mm=10.0)
        pages = tile_paths([line], spec, bounds=(0.0, 0.0, 190.0, 100.0))

        self.assertEqual(len(pages), 2)
        left, right = pages
        self.assertEqual((left.origin_x_mm, left.width_mm), (0.0, 100.0))
        self.assertEqual((right.origin_x_mm, right.width_mm), (90.0, 100.0))
        # Left tile covers x in [0, 100], right tile covers x in [90, 190] -> [0, 100] local.
        self.assertEqual(left.paths[0].points, ((0.0, 50.0), (100.0, 50.0)))
        self.assertEqual(right.paths[0].points, ((0.0, 50.0), (100.0, 50.0)))

    def test_empty_tiles_are_skipped(self) -> None:
        # 3x3 grid over 300x300, but only the outer border is cut -> center tile (1, 1) is empty.
        border = _rect_path(5.0, 5.0, 295.0, 295.0)
        spec = TileSpec(tile_width_mm=100.0, tile_height_mm=100.0, overlap_mm=0.0)
        pages = tile_paths([border], spec, bounds=(0.0, 0.0, 300.0, 300.0))

        self.assertEqual(len(pages), 8)
        coords = {(p.col, p.row) for p in pages}
        self.assertNotIn((1, 1), coords)

    def test_marks_and_guides_stay_separate_from_cut_paths(self) -> None:
        line = CutPath(points=((10.0, 10.0), (180.0, 180.0)), closed=False, label="art")
        spec = TileSpec(tile_width_mm=100.0, tile_height_mm=100.0, overlap_mm=10.0, mark_arm_mm=5.0)
        pages = tile_paths([line], spec, bounds=(0.0, 0.0, 190.0, 190.0))

        # Diagonal crosses (0,0), (1,0), (0,1), (1,1)? Let's check:
        # tile (0,0): [0,100]x[0,100], tile (1,0): [90,190]x[0,100],
        # tile (0,1): [0,100]x[90,190], tile (1,1): [90,190]x[90,190].
        # Diagonal (10,10)->(180,180) passes through (90,90)-(100,100), so all 4 tiles are non-empty.
        self.assertEqual(len(pages), 4)
        for page in pages:
            self.assertEqual(len(page.marks), 3)
            self.assertTrue(all(p.label == "art" for p in page.paths))
            self.assertTrue(all(m.label == "mark" and not m.kerf for m in page.marks))
            self.assertTrue(all(g.label == "guide" and not g.kerf for g in page.guides))
            if page.col == 0 and page.row == 0:
                self.assertEqual(len(page.guides), 0)
            elif page.col > 0 and page.row > 0:
                self.assertEqual(len(page.guides), 4)
            else:
                self.assertEqual(len(page.guides), 2)

    def test_invalid_specs_raise_value_error(self) -> None:
        line = CutPath(points=((0.0, 0.0), (10.0, 10.0)), closed=False)

        with self.assertRaises(ValueError):
            tile_paths([line], TileSpec(tile_width_mm=0.0, tile_height_mm=100.0))
        with self.assertRaises(ValueError):
            tile_paths([line], TileSpec(tile_width_mm=100.0, tile_height_mm=-5.0))
        with self.assertRaises(ValueError):
            tile_paths([line], TileSpec(tile_width_mm=100.0, tile_height_mm=100.0, overlap_mm=-1.0))
        with self.assertRaises(ValueError):
            tile_paths([line], TileSpec(tile_width_mm=100.0, tile_height_mm=80.0, overlap_mm=80.0))
        with self.assertRaises(ValueError):
            tile_paths([line], TileSpec(tile_width_mm=100.0, tile_height_mm=80.0, overlap_mm=90.0))
        with self.assertRaises(ValueError):
            tile_paths(
                [line],
                TileSpec(tile_width_mm=10.0, tile_height_mm=10.0, max_tiles=4),
                bounds=(0.0, 0.0, 100.0, 100.0),
            )


if __name__ == "__main__":
    unittest.main()
