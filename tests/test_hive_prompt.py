from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import numpy as np
from natro_linux.config import Config
from natro_linux.engine import ConversionProgress, Engine, HiveError
from natro_linux.motion import Motion
from natro_linux.platform import TraceInput
from natro_linux.scheduler import State


class HivePromptTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = Engine(Config(ui_offset=22), state=State(Path(directory.name)/'state.json'))
        self.engine.input = TraceInput()
        self.engine.motion = Motion(self.engine.input, self.engine.config, self.engine.control)
        self.vision = self.engine.vision
        self.frame = np.full((400, 900, 4), [40, 130, 20, 255], np.uint8)
        self.frame[58:138, 250:650, :3] = [55, 110, 180]
        for key, x, y in [('general/colhey', 390, 65), ('convert/collectpollen', 388, 94)]:
            template = self.vision.templates.get(key)
            h, w = template.shape[:2]
            area = self.frame[y:y+h, x:x+w]
            # Upstream stores only sparse samples of the white strokes.
            ink = template[:, :, 3] > 0
            padded = np.pad(ink, 1)
            strokes = np.logical_or.reduce([padded[dy:dy+h, dx:dx+w]
                                             for dy, dx in ((1, 1), (1, 0), (0, 1))])
            area[strokes, :3] = 230

    def test_two_line_empty_hive_instruction(self):
        self.assertTrue(self.vision.empty_hive(self.frame, 22))
        self.assertEqual('empty', self.vision.conversion_prompt(self.frame, 22))

    def test_single_line_does_not_confirm_hive(self):
        self.frame[94:120, 250:650, :3] = [55, 110, 180]
        self.assertFalse(self.vision.empty_hive(self.frame, 22))

    def test_white_block_does_not_confirm_hive(self):
        self.frame[58:138, 250:650, :3] = 255
        self.assertFalse(self.vision.empty_hive(self.frame, 22))
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))

    def test_hud_fill_and_single_line_cannot_start_conversion(self):
        self.frame[58:138, 250:650, :3] = [55, 110, 180]
        self.frame[22:26, 250:440, :3] = [228, 233, 235]
        self.assertTrue(self.vision.has(self.frame, 'general/e_button', 15))
        self.assertFalse(self.vision.interaction_key(self.frame, 22))
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))
        self.frame[94:111, 388:430] = self.vision.templates.get('convert/collectpollen')
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))

    def test_make_honey_requires_key_and_text_and_changes_to_red_while_active(self):
        self.frame[58:138, 250:650, :3] = [43, 104, 197]
        self.frame[89:103, 359:384] = self.vision.templates.get('convert/makehoney')
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))
        self.frame[62:66, 274:324] = self.vision.templates.get('general/e_button')
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))
        self.frame[114:123, 271:282] = self.vision.templates.get('legacy/e_button')
        self.assertEqual('make', self.engine.start_conversion(self.frame))
        self.assertEqual([('e', True), ('e', False)], [event[1:] for event in self.engine.input.events])
        self.frame[58:124, 340:620, :3] = 255
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))
        self.frame[58:124, 340:620, :3] = [156, 34, 26]
        self.assertEqual('active', self.vision.conversion_prompt(self.frame, 22))
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22, require_hive=True))
        self.frame[114:123, 271:282] = 0
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))

    def test_stop_making_honey_confirms_ownership_only_with_key_and_complete_label(self):
        self.frame[58:124, 340:620, :3] = [155, 33, 25]
        # Horizontal extents of the white letters on the December 29 banner.
        for start, width in ((-92, 14), (-75, 8), (-64, 12), (-48, 13),
                             (-23, 17), (-2, 12), (13, 13), (32, 2), (39, 12), (55, 13),
                             (80, 14), (99, 12), (115, 12), (130, 12), (145, 15)):
            self.frame[85:89, 450+start:450+start+width, :3] = [247, 255, 249]
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22, require_hive=True))
        self.frame[62:66, 274:324] = self.vision.templates.get('general/e_button')
        self.frame[114:123, 271:282] = self.vision.templates.get('legacy/e_button')
        self.assertEqual('active', self.engine.start_conversion(self.frame))
        self.assertFalse(self.engine.input.events)
        self.assertEqual(0, self.engine.motion.now())
        self.frame[85:89, 482:484, :3] = [155, 33, 25]
        self.assertIsNone(self.engine.start_conversion(self.frame))
        self.assertFalse(self.engine.input.events)

    def test_unfilled_pollen_counter_needs_the_zero_and_slash(self):
        # Foreground of "0/" on the incident frame, with the capacity omitted.
        rows = (
            '.................#..',
            '......###........#..',
            '....######......##..',
            '....##..###.....##..',
            '...###...##.....#...',
            '...##....##.....#...',
            '...##....##.....#...',
            '...##....###...##...',
            '...##....##....##...',
            '...##....##....#....',
            '...###...##....#....',
            '....##..###...##....',
            '....######....##....',
            '......###.....#.....',
            '..............#.....',
            '..............#.....',
            '.............##.....',
            '.............##.....',
        )
        self.frame[28:54, 512:532, :3] = 98
        self.assertIsNone(self.vision.backpack(self.frame, None, 22))
        self.frame[33:51, 512:532, :3][np.array([list(row) for row in rows]) == '#'] = 255
        self.assertEqual(0, self.vision.backpack(self.frame, None, 22))
        self.frame[28:54, 525:532, :3] = 98
        self.assertIsNone(self.vision.backpack(self.frame, None, 22))

    def test_calibration_must_fit_the_current_pollen_counter(self):
        valid = [512, 27, 216, 3]
        self.assertEqual(valid, self.vision.pollen_region(self.frame, valid, 22))
        self.assertIsNone(self.vision.pollen_region(self.frame, valid, 40))
        self.assertIsNone(self.vision.pollen_region(self.frame[:, :800], valid, 22))
        self.assertIsNone(self.vision.pollen_region(self.frame, [79, 343, 604, 334], 22))
        self.assertIsNone(self.vision.pollen_region(self.frame, None, 22))

    def test_translucent_performance_overlay_dimming_first_line(self):
        # The live failure contained grey strokes near RGB (139, 143, 140).
        area = self.frame[58:90, 250:650, :3]
        area[:] = np.rint(area.astype(float)*.6).astype(np.uint8)
        self.assertTrue(self.vision.empty_hive(self.frame, 22))

    def test_grey_rectangle_does_not_replace_glyph_shapes(self):
        self.frame[65:87, 390:544, :3] = 140
        self.assertFalse(self.vision.empty_hive(self.frame, 22))

    def test_dimmed_single_line_still_cannot_confirm_hive(self):
        self.frame[58:90, 250:650, :3] //= 2
        self.frame[94:120, 250:650, :3] = [55, 110, 180]
        self.assertFalse(self.vision.empty_hive(self.frame, 22))

    def test_empty_backpack_needs_no_e_button_or_conversion_key(self):
        self.assertEqual('empty', self.engine.start_conversion(self.frame))
        self.assertFalse(self.engine.input.events)
        self.assertEqual(0, self.engine.motion.now())

    def test_reset_accepts_empty_prompt_after_camera_alignment(self):
        e = self.engine
        self.frame[-40:, :220] = np.tile(self.vision.templates.get('reset/hive/day'), (10, 10, 1))
        e.frame = Mock(return_value=self.frame)
        e.reset()
        self.assertTrue(e.at_hive)
        self.assertEqual(1, e.state.data['stats']['resets'])
        self.assertEqual(['esc', 'r', 'enter'] + ['.'] * 4 + ['o'] * 5,
                         [key for _, key, down in e.input.events if down])
        self.assertFalse(e.input.held)


class ConversionProgressTests(unittest.TestCase):
    def test_missing_prompt_cannot_count_as_empty_even_with_zero_reading(self):
        progress = ConversionProgress()
        self.assertFalse(progress.observe('active', 50))
        self.assertFalse(progress.observe(None, 0))
        self.assertFalse(progress.observe(None, 0))
        with self.assertRaisesRegex(HiveError, 'пропала'):
            progress.observe(None, 0)

    def test_transient_loss_resets_empty_streak_and_allows_completion(self):
        progress = ConversionProgress()
        for prompt in ('active', 'active', None, None, 'active', None, None):
            self.assertFalse(progress.observe(prompt, 0))
        self.assertTrue(progress.observe('empty'))

    def test_missed_e_is_not_success(self):
        progress = ConversionProgress()
        self.assertFalse(progress.observe('make', 0))
        self.assertFalse(progress.observe('make', 0))
        with self.assertRaisesRegex(HiveError, 'не начала'):
            progress.observe('make', 0)

    def test_returned_make_prompt_or_low_pollen_confirms_after_three_samples(self):
        for prompt, pack in (('make', None), ('active', 1)):
            with self.subTest(prompt=prompt):
                progress = ConversionProgress()
                self.assertFalse(progress.observe('active', 100))
                self.assertFalse(progress.observe(prompt, pack))
                self.assertFalse(progress.observe(prompt, pack))
                self.assertTrue(progress.observe(prompt, pack))


if __name__ == '__main__':
    unittest.main()
