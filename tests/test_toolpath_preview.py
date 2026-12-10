"""The Tool Path view reads the stream the job checks, move by move."""
import math
import unittest

from cutline import graphtec, job, toolpath, toolpath_preview as preview


def cuts_of(path):
    """Each cut's vertices, in the order the blade visits them."""
    cuts = {}
    for move in path.moves:
        if move.cut:
            cuts.setdefault(move.path, [move.start]).append(move.end)
    return [cuts[index] for index in sorted(cuts)]


class TestDecodedMoves(unittest.TestCase):
    def test_cuts_are_the_scheduled_paths_where_the_blade_lands(self):
        # A calibration offset moves the blade, so it moves the picture: the
        # moves are the scheduled vertices plus the offset, to one cutter unit.
        offset = (0.3, -0.2)
        built = job.build(offset_mm=offset, passes=2,
                          blade_options=dict(path_order="nearest", overcut_mm=0.5))
        self.assertFalse(built.blocked)
        path = preview.from_job(built)
        ox, oy = built.marks.origin_mm
        scheduled = toolpath.schedule(built.paths, built.settings, (ox - offset[0], oy - offset[1]))
        cuts = cuts_of(path)
        self.assertEqual(path.cuts, len(scheduled))
        self.assertEqual(len(cuts), 16)
        worst = 0.0
        for (_source, wanted), got in zip(scheduled, cuts):
            self.assertEqual(len(got), len(wanted))
            for (x, y), point in zip(wanted, got):
                worst = max(worst, math.dist((x + offset[0], y + offset[1]), point))
        self.assertLess(worst, 0.04)
        self.assertGreater(worst, 0)

    def test_an_offset_shifts_every_cut_by_the_offset(self):
        plain = cuts_of(preview.from_job(job.build(offset_mm=(0, 0))))
        shifted = cuts_of(preview.from_job(job.build(offset_mm=(1.0, 0))))
        self.assertEqual(len(plain), 8)
        for before, after in zip(plain, shifted):
            self.assertAlmostEqual(after[0][0] - before[0][0], 1.0, places=6)
            self.assertAlmostEqual(after[0][1], before[0][1], places=6)

    def test_the_tool_travels_from_the_origin_between_cuts_and_to_the_end_position(self):
        built = job.build()
        path = preview.from_job(built)
        self.assertEqual(path.moves[0].start, built.marks.origin_mm)
        self.assertFalse(path.moves[0].cut)
        for before, after in zip(path.moves, path.moves[1:]):
            self.assertEqual(after.start, before.end)
            self.assertAlmostEqual(after.begins_mm, before.ends_mm)
        travels = [move for move in path.moves if not move.cut]
        # One travel to each card and one to park the head.
        self.assertEqual(len(travels), 9)
        self.assertEqual([move.path for move in travels], list(range(9)))
        park = path.moves[-1]
        self.assertEqual(park.end[0], built.marks.origin_mm[0])
        self.assertGreater(park.end[1], max(card.y + card.h for card in built.grid.cards) - 0.05)
        self.assertAlmostEqual(path.total_mm, path.cut_mm + path.travel_mm)
        self.assertAlmostEqual(path.cut_mm, built.cut_length_mm, delta=0.5)
        self.assertGreater(path.travel_mm, 500)

    def test_without_registration_the_moves_are_in_sheet_coordinates(self):
        built = job.build(registration=False, end_position="start", blade_options=dict(software_overcut=False))
        path = preview.from_job(built)
        self.assertEqual(path.start, (0.0, 0.0))
        self.assertEqual(path.moves[0].start, (0.0, 0.0))
        first = built.paths[0].points[0]
        self.assertLess(math.dist(path.moves[0].end, first), 0.04)
        # Return to Origin ends where the job began.
        self.assertEqual(path.moves[-1].end, (0.0, 0.0))
        self.assertFalse(path.moves[-1].cut)

    def test_an_older_cutter_homes_with_one_command(self):
        built = job.build(cutter="Silhouette Portrait", sheet="A4", registration=False, end_position="start",
                          preset_name="Silhouette starting point")
        self.assertIn(b"H\x03", built.stream)
        path = preview.from_job(built)
        self.assertEqual(path.moves[-1].end, (0.0, 0.0))
        self.assertFalse(path.moves[-1].cut)
        self.assertEqual(path.blocks[0].holder, 1)

    def test_a_second_pass_over_a_stretch_is_counted(self):
        sheet_order = preview.from_job(job.build(passes=2, blade_options=dict(software_overcut=False)))
        self.assertEqual(sheet_order.cuts, 16)
        self.assertEqual(sheet_order.max_passes, 2)
        self.assertEqual({move.passes for move in sheet_order.moves if move.cut and move.path < 8}, {1})
        self.assertEqual({move.passes for move in sheet_order.moves if move.cut and move.path >= 8}, {2})
        # Finish each path: one cut per card, twice round it.
        path_order = preview.from_job(job.build(passes=2, blade_options=dict(pass_order="path",
                                                                              software_overcut=False)))
        self.assertEqual(path_order.cuts, 8)
        first = [move.passes for move in path_order.moves if move.cut and move.path == 0]
        self.assertEqual(first, [1] * (len(first) // 2) + [2] * (len(first) // 2))
        self.assertEqual({move.passes for move in path_order.moves if not move.cut}, {1})

    def test_lighter_first_passes_are_their_own_settings_block(self):
        built = job.build(passes=3, force=30, speed=8,
                          blade_options=dict(light_passes=1, light_force=12, light_speed=4))
        self.assertFalse(built.blocked)
        path = preview.from_job(built)
        self.assertEqual([(block.force, block.speed) for block in path.blocks], [(12, 4), (30, 8)])
        self.assertEqual([move.block for move in path.moves if move.cut and move.path in (0, 8)][::40], [0, 1])
        self.assertEqual({move.block for move in path.moves if move.cut and move.path < 8}, {0})
        self.assertEqual({move.block for move in path.moves if move.cut and move.path >= 8}, {1})
        legend = path.legend("settings")
        self.assertIn("force 12, speed 4", legend[0][1])
        self.assertIn("force 30, speed 8", legend[1][1])
        self.assertNotEqual(legend[0][0], legend[1][0])

    def test_settings_the_stream_comes_back_to_are_one_block(self):
        # Two Send groups on one material with a lighter first pass: light, full, light, full.
        square = ("M0,200", "D0,600", "D400,600", "D400,200", "D0,200")
        light, full = ("FX5,1", "!2,1"), ("FX25,1", "!25,1")
        path = preview.decode(graphtec.frame(("J1", *light, *square, *full, *square, *light, *square, *full, *square)))
        self.assertEqual(path.cuts, 4)
        self.assertEqual([(block.force, block.speed) for block in path.blocks], [(5, 2), (25, 25)])
        firsts = [next(move for move in path.moves if move.cut and move.path == cut) for cut in range(4)]
        self.assertEqual([move.block for move in firsts], [0, 1, 0, 1])
        self.assertEqual([label for _color, label, _style, key in path.legend("settings") if key and key.startswith("block")],
                         ["Holder 1, force 5, speed 2", "Holder 1, force 25, speed 25"])
        colors = [path.color(move, "settings") for move in firsts]
        self.assertEqual(colors[0], colors[2])
        self.assertEqual(colors[1], colors[3])
        self.assertNotEqual(colors[0], colors[1])

    def test_a_stream_without_cuts_has_nothing_to_play(self):
        path = preview.decode(graphtec.frame(("FX20,1", "!5,1")))
        self.assertEqual(path.moves, ())
        self.assertEqual(path.total_mm, 0.0)
        self.assertEqual(path.locate(5), (None, (0.0, 0.0)))
        self.assertEqual(path.legend(), ())
        self.assertEqual(path.describe(0), "This job has no cuts.")


class TestFrames(unittest.TestCase):
    def setUp(self):
        # A 10 mm travel, then a 20 mm square cut twice with force 20 and once more with force 30.
        square = ("M0,200", "D0,600", "D400,600", "D400,200", "D0,200")
        self.path = preview.decode(graphtec.frame(
            ("J1", "FX20,1", "!5,1", *square, *square[1:], "FX30,1", *square, "M800,0", "SO0")), (10.0, 10.0))

    def test_the_stream_is_read_as_y_then_x_from_the_origin(self):
        travel, first = self.path.moves[:2]
        self.assertEqual((travel.start, travel.end, travel.cut), ((10.0, 10.0), (20.0, 10.0), False))
        self.assertEqual((first.start, first.end, first.cut), ((20.0, 10.0), (40.0, 10.0), True))
        self.assertEqual(self.path.cuts, 2)
        self.assertEqual((self.path.cut_mm, self.path.max_passes), (240.0, 3))
        self.assertEqual(self.path.bounds(), (10.0, 10.0, 40.0, 50.0))

    def test_locate_finds_the_move_and_the_point_part_way_along_it(self):
        self.assertEqual(self.path.locate(0), (0, (10.0, 10.0)))
        self.assertEqual(self.path.locate(15), (1, (25.0, 10.0)))
        self.assertEqual(self.path.locate(35), (2, (40.0, 15.0)))
        last = len(self.path.moves) - 1
        self.assertEqual(self.path.locate(1e9), (last, self.path.moves[-1].end))
        self.assertEqual(self.path.locate(-3), (0, (10.0, 10.0)))

    def test_the_tool_is_up_on_a_travel_and_down_on_a_cut(self):
        self.assertEqual(self.path.tool(5), ((15.0, 10.0), False))
        self.assertEqual(self.path.tool(15), ((25.0, 10.0), True))
        # The move that starts at a distance is the one under way there.
        self.assertEqual(self.path.tool(10), ((20.0, 10.0), True))
        self.assertEqual(self.path.tool(self.path.total_mm - 1)[1], False)
        self.assertEqual(preview.ToolPath().tool(3), ((0.0, 0.0), False))
        self.assertNotEqual(preview.HEAD_COLOR, preview.LIFTED_HEAD_COLOR)

    def test_a_frame_holds_what_the_tool_has_done_and_no_more(self):
        strokes = self.path.strokes("order")
        self.assertEqual([stroke.cut for stroke in strokes], [False, True, True, False])
        self.assertEqual([stroke.starts_cut for stroke in strokes], [False, True, True, False])
        self.assertEqual(preview.frame(strokes, 0), [])
        self.assertEqual(preview.frame(strokes, 5), [(0, ((10.0, 10.0), (15.0, 10.0)))])
        index, points = preview.frame(strokes, 45)[-1]
        self.assertEqual((index, points), (1, ((20.0, 10.0), (40.0, 10.0), (40.0, 25.0))))
        everything = preview.frame(strokes, self.path.total_mm)
        self.assertEqual([index for index, _points in everything], [0, 1, 2, 3])
        self.assertTrue(all(points is strokes[index].points for index, points in everything))
        hidden = preview.frame(strokes, self.path.total_mm, {"travel"})
        self.assertEqual([index for index, _points in hidden], [1, 2])

    def test_a_legend_row_switched_off_hides_its_strokes_and_no_others(self):
        for color_by in preview.COLOR_MODES:
            strokes = self.path.strokes(color_by)
            keys = [key for *_row, key in self.path.legend(color_by) if key]
            # Every row that can be switched has strokes, and every stroke has a row.
            self.assertEqual(set(keys), {stroke.key for stroke in strokes}, color_by)
            self.assertEqual(len(keys), len(set(keys)), color_by)
            for key in keys:
                shown = [index for index, _points in preview.frame(strokes, self.path.total_mm, {key})]
                self.assertEqual(shown, [index for index, stroke in enumerate(strokes) if stroke.key != key], key)
                self.assertLess(len(shown), len(strokes), key)
        self.assertEqual([stroke.key for stroke in self.path.strokes("pass")],
                         ["travel", "pass1", "pass2", "pass3", "travel"])

    def test_color_modes_split_the_cut_where_the_color_changes(self):
        by_order = self.path.strokes("order")
        self.assertNotEqual(by_order[1].color, by_order[2].color)
        self.assertEqual(by_order[0].color, preview.TRAVEL_COLOR)
        # The first cut goes round twice: one stroke by order, two by pass. The
        # second cut is the third time along the same square.
        by_pass = [stroke for stroke in self.path.strokes("pass") if stroke.cut]
        self.assertEqual(len(by_pass), 3)
        self.assertEqual(len({stroke.color for stroke in by_pass}), 3)
        self.assertEqual([stroke.starts_cut for stroke in by_pass], [True, False, True])
        by_settings = [stroke for stroke in self.path.strokes("settings") if stroke.cut]
        self.assertEqual(len(by_settings), 2)
        self.assertNotEqual(by_settings[0].color, by_settings[1].color)

    def test_the_legend_names_what_each_color_means(self):
        def labels(color_by):
            return [label for _color, label, _style, _key in self.path.legend(color_by)]
        markers = ["Tool, blade down", "Tool, lifted"]
        self.assertEqual(labels("order"), ["Cuts, first to last (2)", "Travel, tool up", *markers])
        self.assertEqual(labels("pass"), ["Pass 1", "Pass 2", "Pass 3", "Travel, tool up", *markers])
        self.assertEqual(labels("settings"),
                         ["Holder 1, force 20, speed 5", "Holder 1, force 30, speed 5", "Travel, tool up", *markers])
        # The style says what to draw beside the label; only a path's row has a key to switch it by.
        self.assertEqual([(style, key) for _color, _label, style, key in self.path.legend("order")],
                         [(preview.RAMP, "cuts"), (True, "travel"), (preview.MARKER_DOWN, None), (preview.MARKER_UP, None)])
        self.assertEqual([row[0] for row in self.path.legend("order")[2:]], [preview.HEAD_COLOR, preview.LIFTED_HEAD_COLOR])
        self.assertEqual((preview.ORDER_STOPS[0], preview.ORDER_STOPS[-1]),
                         (self.path.strokes("order")[1].color, self.path.strokes("order")[2].color))

    def test_passes_past_the_palette_share_a_row_that_names_them(self):
        square = ("D0,600", "D400,600", "D400,200", "D0,200")
        path = preview.decode(graphtec.frame(("FX20,1", "M0,200", *square * 8)))
        self.assertEqual(path.max_passes, 8)
        rows = [(label, key) for _color, label, _style, key in path.legend("pass") if key and key.startswith("pass")]
        self.assertEqual(rows, [("Passes 1, 7", "pass1"), ("Passes 2, 8", "pass2"), ("Pass 3", "pass3"),
                                ("Pass 4", "pass4"), ("Pass 5", "pass5"), ("Pass 6", "pass6")])
        seventh = next(move for move in path.moves if move.passes == 7)
        self.assertEqual(path.key(seventh, "pass"), "pass1")
        self.assertEqual(preview.rgb("#ff8000"), (1.0, 128 / 255, 0.0))

    def test_the_status_line_says_where_playback_is(self):
        total = self.path.total_mm
        self.assertEqual(self.path.describe(0), f"Travel to cut 1 of 2 · 0 of {total:,.0f} mm")
        self.assertEqual(self.path.describe(100),
                         f"Cut 1 of 2 · pass 2 · Holder 1, force 20, speed 5 · 100 of {total:,.0f} mm")
        self.assertEqual(self.path.describe(190),
                         f"Cut 2 of 2 · pass 3 · Holder 1, force 30, speed 5 · 190 of {total:,.0f} mm")
        self.assertEqual(self.path.describe(total - 1),
                         f"Travel to the end position · {total - 1:,.0f} of {total:,.0f} mm")
        self.assertEqual(self.path.describe(total),
                         f"2 cuts · 240 mm cut · {self.path.travel_mm:,.0f} mm travel · up to 3 passes")


class TestPlayback(unittest.TestCase):
    def test_a_new_tool_path_is_shown_whole_and_stopped(self):
        playback = preview.Playback()
        playback.load(400.0)
        self.assertEqual((playback.position_mm, playback.fraction, playback.playing), (400.0, 1.0, False))
        self.assertFalse(playback.advance(1.0))
        self.assertEqual(playback.position_mm, 400.0)

    def test_play_starts_over_from_the_end_and_stops_there(self):
        playback = preview.Playback()
        playback.load(400.0)
        playback.play()
        self.assertEqual((playback.position_mm, playback.playing), (0.0, True))
        self.assertTrue(playback.advance(1.5))
        self.assertEqual(playback.position_mm, 1.5 * preview.PLAYBACK_MM_PER_S)
        playback.advance(100)
        self.assertEqual((playback.position_mm, playback.playing), (400.0, False))

    def test_the_speed_scales_how_far_a_second_goes(self):
        distances = {}
        for speed in preview.PLAYBACK_SPEEDS:
            playback = preview.Playback()
            playback.load(1e6)
            playback.speed = speed
            playback.play()
            playback.advance(2.0)
            distances[speed] = playback.position_mm
        self.assertEqual(distances[1.0], 2 * preview.PLAYBACK_MM_PER_S)
        self.assertEqual(distances[0.25], distances[1.0] / 4)
        self.assertEqual(distances[16.0], distances[1.0] * 16)
        self.assertEqual(sorted(distances.values()), list(distances.values()))
        self.assertEqual(len(set(distances.values())), len(preview.PLAYBACK_SPEEDS))

    def test_pause_holds_the_place_and_play_carries_on_from_it(self):
        playback = preview.Playback()
        playback.load(400.0)
        playback.seek(0.25)
        self.assertEqual((playback.position_mm, playback.playing), (100.0, False))
        playback.toggle()
        playback.advance(1.0)
        playback.toggle()
        self.assertEqual((playback.position_mm, playback.playing), (200.0, False))
        self.assertFalse(playback.advance(1.0))
        playback.seek(7)
        self.assertEqual(playback.position_mm, 400.0)
        playback.seek(-1)
        self.assertEqual(playback.position_mm, 0.0)

    def test_nothing_plays_without_a_tool_path(self):
        playback = preview.Playback()
        playback.play()
        self.assertFalse(playback.playing)
        self.assertEqual(playback.fraction, 1.0)


if __name__ == "__main__":
    unittest.main()
