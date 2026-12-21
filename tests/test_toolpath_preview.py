"""The Tool Path view reads the stream the job checks, move by move."""
import dataclasses
import io
import math
import unittest

from cutline import graphtec, importer, job, perforation, template, toolpath, verify, toolpath_preview as preview
from tests.exact_cuts import without_software_overcut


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



class TestPointOvercut(unittest.TestCase):
    """Point Overcut is a setting the cutter acts on (FF): the stream has no move for
    it, so the view draws its two extensions from the setting, at each corner of a cut."""

    def setUp(self):
        super().setUp()
        without_software_overcut(self)

    OVERCUT = dict(sharpen_corners=True, corner_start_mm=0.3, corner_end_mm=0.5)

    def path(self, *shapes, cutter="Silhouette Cameo 4", passes=None, **blade):
        art = importer.Imported(tuple(shapes), 215.9, 279.4, "test", "millimeters", [],
                                page_size_mm=(215.9, 279.4), use_document_page=True)
        built = job.build(imported=art, registration=False, cutter=cutter, passes=passes, blade_options=blade)
        self.assertFalse(built.blocked, built.blocked)
        return preview.from_job(built), built

    @staticmethod
    def square(x0=30, y0=30, x1=80, y1=80):
        return template.CutPath(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), True)

    def rounded(self, extensions):
        return [(tuple(round(v, 2) for v in start), tuple(round(v, 2) for v in end)) for start, end, _at in extensions]

    def test_each_corner_gets_an_end_extension_past_it_and_a_start_extension_before_it(self):
        path, built = self.path(self.square(), **self.OVERCUT)
        # The stream carries the setting, in tenths of a millimeter, and no move for it.
        self.assertIn("FF3,5,1", [c for c in verify.decode(built.stream).commands if c.startswith("FF")])
        self.assertEqual(sum(move.cut for move in path.moves), 4)
        # Cut clockwise from (30, 30). At (80, 30) the blade runs on 0.5 mm along the first
        # side, then comes down 0.3 mm short of the corner on the line of the second.
        self.assertEqual(self.rounded(path.overcuts)[:2], [((80.0, 30.0), (80.5, 30.0)), ((80.0, 30.0), (80.0, 29.7))])
        # Four corners, the one the cut starts and ends on among them.
        self.assertEqual(len(path.overcuts), 8)
        self.assertEqual(self.rounded(path.overcuts)[-2:], [((30.0, 30.0), (30.0, 29.5)), ((30.0, 30.0), (29.7, 30.0))])
        # Each runs from its corner, which is where a drawing rings it.
        self.assertEqual({start for start, _end in self.rounded(path.overcuts)},
                         {(30.0, 30.0), (80.0, 30.0), (80.0, 80.0), (30.0, 80.0)})
        # Each is reached when the tool reaches its corner, in order.
        reached = [at for _start, _end, at in path.overcuts]
        self.assertEqual(reached, sorted(reached))
        origin_to_start = math.dist((0, 0), (30, 30))
        self.assertAlmostEqual(reached[0], origin_to_start + 50, delta=0.1)
        self.assertAlmostEqual(reached[-1], origin_to_start + 200, delta=0.1)

    def test_nothing_is_drawn_when_the_setting_is_off_or_an_extension_is_zero(self):
        path, _built = self.path(self.square())
        self.assertEqual(path.overcuts, ())
        self.assertNotIn("overcut", [row[3] for row in path.legend()])
        self.assertNotIn("overcut", {stroke.key for stroke in path.strokes()})
        self.assertNotIn("overcut", path.blocks[0].label)
        ends_only, _built = self.path(self.square(), sharpen_corners=True, corner_start_mm=0, corner_end_mm=0.5)
        self.assertEqual(len(ends_only.overcuts), 4)
        self.assertEqual({round(math.dist(start, end), 2) for start, end, _at in ends_only.overcuts}, {0.5})

    def test_a_curve_s_chords_are_not_corners_and_a_shallow_bend_is_not_one(self):
        # A circle arrives as chords a few degrees apart; a bend of 20 degrees is under the 30 the view takes for a corner.
        circle = template.CutPath(tuple((60 + 20 * math.cos(math.radians(a)), 60 + 20 * math.sin(math.radians(a)))
                                        for a in range(0, 360, 5)), True)
        path, _built = self.path(circle, **self.OVERCUT)
        self.assertEqual(path.overcuts, ())
        bend = math.radians(20)
        shallow = template.CutPath(((30, 120), (60, 120), (60 + 30 * math.cos(bend), 120 + 30 * math.sin(bend))), False)
        sharp = template.CutPath(((30, 160), (60, 160), (60 + 30 * math.cos(2 * bend), 160 + 30 * math.sin(2 * bend))), False)
        path, _built = self.path(shallow, sharp, **self.OVERCUT)
        self.assertEqual(self.rounded(path.overcuts)[0], ((60.0, 160.0), (60.5, 160.0)))
        self.assertEqual(len(path.overcuts), 2)
        self.assertEqual(preview.OVERCUT_CORNER_DEGREES, 30.0)

    def test_an_open_cut_s_ends_are_not_corners_and_a_second_pass_adds_none(self):
        angle = template.CutPath(((30, 30), (80, 30), (80, 80)), False)
        path, _built = self.path(angle, **self.OVERCUT)
        self.assertEqual(len(path.overcuts), 2)
        once, _built = self.path(self.square(), **self.OVERCUT)
        twice, _built = self.path(self.square(), passes=2, **self.OVERCUT)
        self.assertGreater(sum(move.cut for move in twice.moves), sum(move.cut for move in once.moves))
        self.assertEqual(self.rounded(twice.overcuts), self.rounded(once.overcuts))

    def test_a_cut_that_turns_straight_back_has_no_corner_where_it_turns(self):
        # Two passes along an open cut, the second coming back: the far end is a turn of 180 degrees, not a corner.
        angle = template.CutPath(((30, 30), (80, 30), (80, 80)), False)
        path, _built = self.path(angle, passes=2, alternate_direction=True, pass_order="path", **self.OVERCUT)
        corners = {start for start, _end in self.rounded(path.overcuts)}
        self.assertEqual(corners, {(80.0, 30.0)})
        self.assertGreater(len(path.overcuts), 2, "the corner is reached from both sides")

    def test_the_extensions_are_strokes_of_their_own_row_drawn_as_the_tool_reaches_them(self):
        path, _built = self.path(self.square(), **self.OVERCUT)
        strokes = path.strokes()
        ticks = [stroke for stroke in strokes if stroke.key == "overcut"]
        self.assertEqual(len(ticks), 8)
        self.assertEqual(strokes[-8:], tuple(ticks), "after the cuts, so over them")
        self.assertEqual({(stroke.cut, stroke.starts_cut, stroke.color) for stroke in ticks},
                         {(True, False, preview.OVERCUT_COLOR)})
        # The key has a row for them, named as the setting is, and it switches them off alone.
        rows = {row[3]: row for row in path.legend()}
        self.assertEqual(rows["overcut"][:3], (preview.OVERCUT_COLOR, "Point Overcut", False))
        shown = len(preview.frame(strokes, path.total_mm))
        self.assertEqual(shown - len(preview.frame(strokes, path.total_mm, hidden={"overcut"})), 8)
        # Before the tool reaches the first corner none is drawn; just past it, that corner's two.
        first = ticks[0].begins_mm
        drawn = lambda position: [strokes[index].key for index, _points in preview.frame(strokes, position)].count("overcut")
        self.assertEqual((drawn(first - 1), drawn(first + 0.01)), (0, 2))
        # The cuts themselves are the stream's, as without the setting.
        plain, _built = self.path(self.square())
        self.assertEqual([stroke.points for stroke in strokes if stroke.key != "overcut"],
                         [stroke.points for stroke in plain.strokes()])
        self.assertIn("corner overcut 0.3+0.5 mm", path.blocks[0].label)

    def test_a_cutter_that_has_no_such_setting_draws_none(self):
        path, built = self.path(self.square(), cutter="Silhouette Cameo 2", **self.OVERCUT)
        # An older cutter is sent the setting only cleared, with the cut window.
        self.assertEqual([c for c in verify.decode(built.stream).commands if c.startswith("FF")], ["FF0,0,0"])
        self.assertEqual(path.overcuts, ())

    def test_the_help_says_the_extensions_are_drawn_from_the_setting(self):
        from cutline import desktop_help
        self.assertIn("Point Overcut", desktop_help.TOOL_PATH_HELP["view"])
        self.assertIn(f"{preview.OVERCUT_CORNER_DEGREES:g}°", desktop_help.TOOL_PATH_HELP["view"])


def _reference_decode(stream, origin_mm=(0.0, 0.0)):
    """The reader as it was written in Python, move by move, kept to check the native one against."""
    ox, oy = origin_mm
    tools = {}
    selected = 1
    here = (0, 0)
    moves, blocks, seen = [], [], {}
    travelled = 0.0
    cuts = 0
    cutting = False
    block = 0
    commands = verify.decode(stream).commands

    def sheet(point):
        return ox + graphtec.su_to_mm(point[0]), oy + graphtec.su_to_mm(point[1])

    def add(target, cut):
        nonlocal here, travelled
        if target == here:
            return
        length = math.dist(sheet(here), sheet(target))
        passes = 1
        if cut:
            stretch = frozenset((here, target))
            passes = seen[stretch] = seen.get(stretch, 0) + 1
        moves.append(preview.Move(sheet(here), sheet(target), cut, cuts - 1 if cut else cuts, block, passes,
                                  travelled, length))
        travelled += length
        here = target

    for command in commands:
        if command in ("J1", "J2"):
            selected = int(command[1:])
        elif command.startswith(("FX", "!", "TF")):
            prefix = "!" if command.startswith("!") else command[:2]
            values = command[len(prefix):].split(",")
            holder = int(values[1]) if len(values) > 1 else 1
            tools.setdefault(holder, {})[prefix] = int(values[0])
        elif command.startswith("FF"):
            values = command[2:].split(",")
            if len(values) == 3:
                tools.setdefault(int(values[2]), {})["FF"] = (int(values[0]), int(values[1]))
        elif command.startswith(("M", "D")):
            y, x = (int(value) for value in command[1:].split(","))
            if command.startswith("M"):
                cutting = False
                add((x, y), False)
                continue
            if not cutting:
                cutting = True
                cuts += 1
                tool = tools.get(selected, {})
                state = preview.Block(selected, tool.get("FX"), tool.get("!"), tool.get("TF"),
                                      tuple(tenths / 10 for tenths in tool.get("FF", (0, 0))))
                if state not in blocks:
                    blocks.append(state)
                block = blocks.index(state)
            add((x, y), True)
        elif command == "H":
            cutting = False
            add((0, 0), False)
    return preview.ToolPath(tuple(moves), tuple(blocks), cuts, (ox, oy))


def _reference_strokes(path, color_by):
    """The strokes as they were grouped move by move, kept to check the column grouping against."""
    runs = []
    previous = None
    for move in path.moves:
        color, key = path.color(move, color_by), path.key(move, color_by)
        starts_cut = move.cut and (previous is None or not previous.cut or previous.path != move.path)
        if not runs or starts_cut or (runs[-1][3], runs[-1][5]) != (color, key):
            runs.append([[move.start], [move.begins_mm], move.cut, color, starts_cut, key])
        runs[-1][0].append(move.end)
        runs[-1][1].append(move.ends_mm)
        previous = move
    return (tuple(preview.Stroke(tuple(points), tuple(marks), cut, color, first, key)
                  for points, marks, cut, color, first, key in runs)
            + tuple(preview.Stroke((start, end), (at, at), True, preview.OVERCUT_COLOR, False, "overcut")
                    for start, end, at in path.overcuts))


def _mixed_drawing(count=120):
    shapes = []
    for n in range(count):
        x, y = 10 + (n % 12) * 20, 10 + (n // 12) * 17
        if n % 3 == 0:
            shapes.append(f'<rect x="{x}" y="{y}" width="14" height="9" rx="2"/>')
        elif n % 3 == 1:
            shapes.append(f'<circle cx="{x + 7}" cy="{y + 5}" r="{3 + n % 4}"/>')
        else:
            shapes.append(f'<path d="M {x},{y} C {x + 9},{y - 4} {x + 14},{y + 6} {x + 5},{y + 9} L {x},{y + 3}"/>')
    return importer.load_svg(io.StringIO(
        '<svg xmlns="http://www.w3.org/2000/svg" width="279.4mm" height="215.9mm" viewBox="0 0 279.4 215.9">'
        + "".join(shapes) + "</svg>"))


class TestNativeDecodeMatchesReference(unittest.TestCase):
    """The native reader gives the moves, blocks, cut count and distances the Python one did."""

    def assertSame(self, stream, origin=(0.0, 0.0)):
        got, wanted = preview.decode(stream, origin), _reference_decode(stream, origin)
        self.assertEqual(got, wanted)
        self.assertEqual((got.cuts, got.cut_mm, got.travel_mm, got.total_mm, got.max_passes, got.bounds()),
                         (wanted.cuts, wanted.cut_mm, wanted.travel_mm, wanted.total_mm, wanted.max_passes,
                          wanted.bounds()))
        for color_by in preview.COLOR_MODES:
            self.assertEqual(got.strokes(color_by), _reference_strokes(wanted, color_by))
            self.assertEqual(wanted.strokes(color_by), _reference_strokes(wanted, color_by))
            self.assertEqual(got.legend(color_by), wanted.legend(color_by))
        self.assertEqual(got.overcuts, wanted.overcuts)
        return got

    def assertSameJob(self, built):
        self.assertSame(built.stream, built.marks.origin_mm if built.registration else (0.0, 0.0))

    def test_card_jobs(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        self.assertSameJob(job.build())
        self.assertSameJob(job.build(end_position="start"))
        self.assertSameJob(job.build(passes=3, offset_mm=(0.3, -0.2), blade_options=dict(path_order="nearest")))
        self.assertSameJob(job.build(registration=False))
        self.assertSameJob(job.build(blade_options=dict(overcut_mm=0.5)))

    def test_imported_shapes_and_perforation(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        drawing = _mixed_drawing()
        self.assertSameJob(job.build(imported=drawing))
        dashed = [dash for path in drawing.paths for dash in perforation.perforate(path, perforation.PATTERNS["dashed"])]
        self.assertSameJob(job.build(imported=dataclasses.replace(drawing, paths=dashed)))

    def test_holders_blocks_and_overcut_settings(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        square = ("M0,200", "D0,600", "D400,600", "D400,200", "D0,200")
        stream = graphtec.frame((
            "J1", "FX5,1", "!2,1", "TF3,1", *square,
            "J2", "FX9,2", "!7,2", "FF3,5,2", *square, *square[1:],
            "J1", "FX5,1", *square, "M800,0", "D800,400", "D800,0", "H", "J2", "D100,100", "M0,0", "SO0"))
        path = self.assertSame(stream, (12.5, 7.25))
        self.assertEqual([block.holder for block in path.blocks], [1, 2])

    def test_each_test_stream_in_this_file(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        square = ("M0,200", "D0,600", "D400,600", "D400,200", "D0,200")
        light, full = ("FX5,1", "!2,1"), ("FX25,1", "!25,1")
        self.assertSame(graphtec.frame(("J1", *light, *square, *full, *square, *light, *square, *full, *square)))
        self.assertSame(graphtec.frame(("FX20,1", "!5,1")))
        self.assertSame(graphtec.frame(
            ("J1", "FX20,1", "!5,1", *square, *square[1:], "FX30,1", *square, "M800,0", "SO0")), (10.0, 10.0))
        self.assertSame(graphtec.frame(("FX20,1", "M0,200", *square * 8)))
        self.assertSame(b"")

    def test_a_malformed_move_is_refused(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 7f68d17; the native rewrite keeps what the base did."""
        with self.assertRaises(ValueError):
            preview.decode(graphtec.frame(("M10",)))


if __name__ == "__main__":
    unittest.main()
