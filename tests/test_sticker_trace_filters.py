import unittest

from cutline import sticker_trace


class DespeckleMaskTests(unittest.TestCase):
    def test_removes_small_islands_and_keeps_large_ones(self):
        mask = [[False] * 10 for _ in range(10)]
        # 3x3 island (area 9) -> kept for min_area=4
        for y in range(1, 4):
            for x in range(1, 4):
                mask[y][x] = True
        # 2x1 speck (area 2) -> removed for min_area=4
        mask[7][6] = True
        mask[7][7] = True

        original_snapshot = [row[:] for row in mask]
        result = sticker_trace.despeckle_mask(mask, min_area=4)

        self.assertEqual(mask, original_snapshot)
        self.assertTrue(result[2][2])
        self.assertFalse(result[7][6])
        self.assertFalse(result[7][7])

    def test_uses_four_way_connectivity(self):
        mask = [
            [True, False, False, False],
            [False, True, False, False],
            [False, False, True, False],
            [False, False, False, False],
        ]
        result = sticker_trace.despeckle_mask(mask, min_area=2)
        self.assertEqual(result, [[False] * 4 for _ in range(4)])

    def test_handles_empty_and_invalid_inputs(self):
        self.assertEqual(sticker_trace.despeckle_mask([]), [])
        self.assertEqual(sticker_trace.despeckle_mask([[]]), [[]])
        with self.assertRaises(ValueError):
            sticker_trace.despeckle_mask([[True]], min_area=0)
        with self.assertRaises(ValueError):
            sticker_trace.despeckle_mask([[True]], min_area=True)
        with self.assertRaises(ValueError):
            sticker_trace.despeckle_mask([[True, False], [True]])


class LowPassMaskTests(unittest.TestCase):
    def test_blurs_lone_noise_and_keeps_solid_region(self):
        values = [[0.0] * 12 for _ in range(12)]
        # Lone bright spike at (2, 2)
        values[2][2] = 255.0
        # Solid 5x5 bright block at x=6..10, y=6..10
        for y in range(6, 11):
            for x in range(6, 11):
                values[y][x] = 255.0

        blurred = sticker_trace.low_pass_mask(values, threshold=128.0, radius=1)
        self.assertFalse(blurred[2][2])
        self.assertTrue(blurred[8][8])

        unblurred = sticker_trace.low_pass_mask(values, threshold=128.0, radius=0)
        self.assertTrue(unblurred[2][2])
        self.assertTrue(unblurred[8][8])

    def test_handles_empty_and_invalid_inputs(self):
        self.assertEqual(sticker_trace.low_pass_mask([], threshold=128), [])
        with self.assertRaises(ValueError):
            sticker_trace.low_pass_mask([[10.0]], threshold=5.0, radius=-1)
        with self.assertRaises(ValueError):
            sticker_trace.low_pass_mask([[10.0]], threshold=5.0, radius=True)
        with self.assertRaises(ValueError):
            sticker_trace.low_pass_mask([[10.0]], threshold=float("nan"))
        with self.assertRaises(ValueError):
            sticker_trace.low_pass_mask([[1.0, 2.0], [3.0]], threshold=1.0)


class ExtractPaletteTests(unittest.TestCase):
    def test_extracts_dominant_colors_sorted_darkest_first(self):
        row = [(200, 20, 20)] * 10 + [(20, 200, 20)] * 10 + [(20, 20, 200)] * 10
        image = [row[:] for _ in range(10)]

        colors = sticker_trace.extract_palette(image, max_colors=8)
        self.assertEqual(len(colors), 3)
        self.assertEqual(set(colors), {(200, 20, 20), (20, 200, 20), (20, 20, 200)})
        sums = [sum(c) for c in colors]
        self.assertEqual(sums, sorted(sums))

    def test_ignores_thin_antialiased_edge_and_transparent_pixels(self):
        # 199 black, 1 mid-gray (<1%), 200 white -> 2 colors (anti-aliased pixel ignored as its own color)
        soft = [[(0, 0, 0)] * 199 + [(128, 128, 128)] + [(255, 255, 255)] * 200]
        soft_palette = sticker_trace.extract_palette(soft, max_colors=4)
        self.assertEqual(len(soft_palette), 2)
        self.assertEqual(soft_palette[0], (0, 0, 0))

        clear = [[(10, 20, 30, 0)] * 4 for _ in range(4)]
        self.assertEqual(sticker_trace.extract_palette(clear, max_colors=2), [])

        flat = [(10, 10, 10), (240, 240, 240)]
        self.assertEqual(sticker_trace.extract_palette(flat, max_colors=2), [(10, 10, 10), (240, 240, 240)])

    def test_guards_max_colors_and_pixel_shape(self):
        self.assertEqual(sticker_trace.extract_palette([]), [])
        self.assertEqual(sticker_trace.extract_palette([[]]), [])
        with self.assertRaises(ValueError):
            sticker_trace.extract_palette([[(0, 0, 0)]], max_colors=0)
        with self.assertRaises(ValueError):
            sticker_trace.extract_palette([[(0, 0, 0)]], max_colors=17)
        with self.assertRaises(ValueError):
            sticker_trace.extract_palette([[(0, 0, 0)]], max_colors=True)
        with self.assertRaises(ValueError):
            sticker_trace.extract_palette([[(0, 0)]], max_colors=2)
        with self.assertRaises(ValueError):
            sticker_trace.extract_palette([[(0, 0, 0), (1, 1, 1)], [(2, 2, 2)]])


class ColorMaskTests(unittest.TestCase):
    def test_matches_within_euclidean_rgb_tolerance(self):
        pixels = [
            [(200, 10, 10), (210, 20, 10), (10, 200, 10)],
            [(200, 10, 10, 255), (200, 10, 10, 0), (224, 10, 10)],
        ]
        # (210, 20, 10) distance to (200, 10, 10) = sqrt(200) ~= 14.14 <= 24
        # (224, 10, 10) distance to (200, 10, 10) = 24 <= 24
        mask = sticker_trace.color_mask(pixels, (200, 10, 10), tolerance=24)
        self.assertEqual(
            mask,
            [
                [True, True, False],
                [True, False, True],
            ],
        )

        exact = sticker_trace.color_mask(pixels, (200, 10, 10), tolerance=0)
        self.assertEqual(
            exact,
            [
                [True, False, False],
                [True, False, False],
            ],
        )

    def test_guards_invalid_target_tolerance_and_pixels(self):
        self.assertEqual(sticker_trace.color_mask([], (0, 0, 0)), [])
        with self.assertRaises(ValueError):
            sticker_trace.color_mask([[(0, 0, 0)]], (0, 0))
        with self.assertRaises(ValueError):
            sticker_trace.color_mask([[(0, 0, 0)]], (0, 256, 0))
        with self.assertRaises(ValueError):
            sticker_trace.color_mask([[(0, 0, 0)]], (0, 0, 0), tolerance=-1)
        with self.assertRaises(ValueError):
            sticker_trace.color_mask([[(0, 0, 0)]], (0, 0, 0), tolerance=float("inf"))
        with self.assertRaises(ValueError):
            sticker_trace.color_mask([[(0, 0)]], (0, 0, 0))
        with self.assertRaises(ValueError):
            sticker_trace.color_mask([[(0, 0, 0), (1, 1, 1)], [(2, 2, 2)]], (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
