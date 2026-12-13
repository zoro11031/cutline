import os
from pathlib import Path
import unittest
from unittest import mock

from cutline import cli, config, importer, job, layout_presets


class TestCardSheetPreset(unittest.TestCase):
    def test_letter_matches_centered_card_sheet_coordinates_and_auto_arm(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        options = layout_presets.BUILTIN['mtg-cameo-letter'].options()
        j = job.build(**options, offset_mm=(0, 0))
        self.assertEqual((j.grid.cols, j.grid.rows), (4, 2))
        self.assertEqual((j.grid.sheet_w_mm, j.grid.sheet_h_mm), (279.4, 215.9))
        self.assertAlmostEqual(j.grid.cards[0].x, 11.825)
        self.assertAlmostEqual(j.grid.cards[0].y, 19.325)
        self.assertAlmostEqual(j.grid.cards[-1].x2, 267.575)
        self.assertAlmostEqual(j.grid.cards[-1].y2, 196.575)
        self.assertEqual(j.marks.length_mm, 8.0264)
        self.assertEqual(j.grid.card.radius_mm, 3.2)
        self.assertFalse(j.blocked)

    def test_a4_matches_centered_card_sheet_coordinates_and_auto_arm(self):
        """PASSES ON BASE: upstream's test, merged from zoro11031/cutline 1aa9c0c; the fork already behaved this way."""
        j = job.build(**layout_presets.BUILTIN['mtg-cameo-a4'].options(), offset_mm=(0, 0))
        self.assertEqual((j.grid.sheet_w_mm, j.grid.sheet_h_mm), (297, 210))
        self.assertAlmostEqual(j.grid.cards[0].x, 20.625)
        self.assertAlmostEqual(j.grid.cards[0].y, 16.375)
        self.assertEqual(j.marks.length_mm, 9.398)
        self.assertEqual(j.marks.pattern, 'three')
        self.assertEqual(j.marks.thickness_mm, 1.0)
        self.assertFalse(j.blocked)

    def test_stock_landscape_defaults_share_the_printed_arm(self):
        for preset in layout_presets.BUILTIN.values():
            for engine in ("scm", "centered"):
                with self.subTest(sheet=preset.sheet, engine=engine):
                    checked = job.build(sheet=preset.sheet, engine=engine)
                    self.assertEqual(checked.marks.length_mm, preset.arm_mm)
                    self.assertFalse(checked.blocked)

    def test_cli_applies_geometry_without_changing_blade_settings(self):
        build = job.build
        with mock.patch.object(cli.job_mod, 'build', wraps=build) as checked, \
             mock.patch.object(cli, 'say'):
            result = cli.main(['cut', '--layout-preset', 'mtg-cameo-letter',
                               '--force', '20', '--dry-run'])
        self.assertEqual(result, 0)
        options = checked.call_args.kwargs
        self.assertEqual(options['engine'], 'centered')
        self.assertEqual(options['radius_mm'], 3.2)
        self.assertEqual(options['mark_length_mm'], 8.0264)
        self.assertEqual(options['bleed_mm'], 0.625)
        self.assertEqual(options['force'], 20)
        self.assertEqual(options['preset_name'], config.DEFAULT_PRESET)

    def test_a_preset_s_marks_win_over_the_square_and_anchor_too(self):
        """The preset prints Card Maker's marks: a --mark-square or --mark-anchor given with it
        would describe marks the printed sheet does not have."""
        with mock.patch.object(cli.job_mod, 'build', wraps=job.build) as checked, mock.patch.object(cli, 'say'):
            self.assertEqual(cli.main(['cut', '--layout-preset', 'mtg-cameo-letter', '--mark-square', '6',
                                       '--mark-anchor', 'outer', '--dry-run']), 0)
        options = checked.call_args.kwargs
        self.assertEqual((options['mark_square_mm'], options['mark_anchor']), (None, None))
        made = job.build(**options)
        self.assertEqual((made.marks.square.w, made.marks.anchor), (5.0, 'center'))


class TestStandardPortraitPreset(unittest.TestCase):
    def build(self, sheet):
        options = dict(layout_presets.PortraitLayout.options(), sheet=sheet)
        return job.build(**options, offset_mm=(0, 0))

    def test_nine_up_matches_card_makers_borderless_template(self):
        for sheet, arm in (('Letter', 7.45), ('A4', 10.5)):
            with self.subTest(sheet=sheet):
                built = self.build(sheet)
                published = layout_presets.available()[f'scm-{sheet.lower()}-standard-borderless']
                self.assertEqual((built.grid.cols, built.grid.rows), (3, 3))
                self.assertEqual((built.grid.sheet_w_mm, built.grid.sheet_h_mm), published.size)
                self.assertEqual((built.marks.inset_mm, built.marks.length_mm), (3.5, arm))
                self.assertEqual(built.marks.length_mm, published.arm_mm)
                self.assertEqual(built.grid.card.radius_mm, 3.0)
                self.assertFalse(built.blocked, built.blocked)
                self.assertFalse(built.liveness_failures)

                def boxes(paths):
                    found = (tuple(f(p[i] for p in path.points) for i in (0, 1) for f in (min, max))
                             for path in paths)
                    return sorted(found, key=lambda box: (round(box[2]), round(box[0])))
                for ours, theirs in zip(boxes(built.paths), boxes(published.paths), strict=True):
                    for a, b in zip(ours, theirs):
                        self.assertAlmostEqual(a, b, delta=0.1)

    def test_printed_arm_is_pinned_only_for_the_borderless_inset(self):
        options = dict(layout_presets.PortraitLayout.options(), mark_inset_mm=10.0)
        self.assertNotEqual(job.build(**options, offset_mm=(0, 0)).marks.length_mm, 7.45)

    def test_matching_tells_the_two_card_layouts_apart(self):
        extra = dict(imported=None, skip=(), registration=True, auto_search=True)
        landscape = {**layout_presets.DefaultLayout.options(), **extra}
        portrait = {**layout_presets.PortraitLayout.options(), **extra}
        self.assertEqual(layout_presets.matching_card_layout(landscape), layout_presets.DEFAULT_KEY)
        self.assertEqual(layout_presets.matching_card_layout(portrait), layout_presets.PORTRAIT_KEY)
        self.assertTrue(layout_presets.uses_default(landscape))
        self.assertFalse(layout_presets.uses_default(portrait))
        self.assertIsNone(layout_presets.matching_card_layout({**portrait, 'mark_inset_mm': 10.0}))
        self.assertIsNone(layout_presets.matching_card_layout({**portrait, 'skip': (1,)}))

    def test_desktop_lists_it_beside_the_landscape_default(self):
        names = [preset.name for preset in layout_presets.desktop_presets().values()]
        self.assertIn('Letter · Standard (8 cards)', names)
        self.assertIn('Letter · Standard portrait (9 cards)', names)


class TestPublishedTemplates(unittest.TestCase):
    def test_common_letter_and_a4_templates_build_with_their_published_registration(self):
        expected = {'letter': (8, 8, 8, 8, 9, 4, 9), 'a4': (8, 8, 9, 9, 10, 4, 9)}
        cards = ('standard', 'poker', 'japanese', 'bridge', 'catan', 'tarot', 'standard-borderless')
        for paper, counts in expected.items():
            for card, count in zip(cards, counts, strict=True):
                key = f'scm-{paper}-{card}'
                with self.subTest(template=key):
                    preset = layout_presets.available()[key]
                    plan = job.build(**preset.options(), imported=preset.artwork(), use_document_page=True)
                    self.assertEqual(len(plan.paths), count)
                    self.assertEqual((plan.marks.inset_mm, plan.marks.length_mm), (preset.inset_mm, preset.arm_mm))
                    self.assertFalse(plan.blocked, plan.blocked)
                    self.assertFalse(plan.liveness_failures)

    def test_installed_paths_match_original_studio3_coordinates(self):
        # Upstream's templates, vendored at a pinned commit (fixtures/scm-templates/SOURCE.txt), so this runs offline
        # and in CI; SCM_REFERENCE_DIR points it at another copy, such as a newer upstream checkout.
        source = Path(os.environ.get('SCM_REFERENCE_DIR') or Path(__file__).parent / 'fixtures' / 'scm-templates')
        for preset in layout_presets.available().values():
            if not isinstance(preset, layout_presets.PublishedTemplate):
                continue
            with self.subTest(source=preset.source):
                original = importer.load(source / preset.source)
                shift = 10 - preset.inset_mm
                for original_path, built_in in zip(original.paths, preset.paths, strict=True):
                    self.assertEqual(original_path.closed, built_in.closed)
                    for a, b in zip(original_path.points, built_in.points, strict=True):
                        for actual, expected in zip(b, a, strict=True):
                            self.assertAlmostEqual(actual, expected - shift, delta=0.00001)

    def test_cli_selects_published_template_without_user_artwork(self):
        with mock.patch.object(cli.job_mod, 'build', wraps=job.build) as build, mock.patch.object(cli, 'say'):
            self.assertEqual(cli.main(['cut', '--layout-preset', 'scm-a4-bridge', '--dry-run']), 0)
        options = build.call_args.kwargs
        self.assertTrue(layout_presets.is_published(options['imported']))
        self.assertTrue(options['use_document_page'])
        self.assertTrue(options['portrait'])
