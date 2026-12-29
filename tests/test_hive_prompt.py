from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import numpy as np
from natro_linux.config import Config
from natro_linux.engine import ConversionProgress, Engine, HiveError
from natro_linux.scheduler import State
from natro_linux.vision import Vision


class HivePromptTests(unittest.TestCase):
    def setUp(self):
        self.vision = Vision()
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
        self.assertEqual('make', self.vision.conversion_prompt(self.frame, 22))
        self.frame[58:124, 340:620, :3] = 255
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))
        self.frame[58:124, 340:620, :3] = [156, 34, 26]
        self.assertEqual('active', self.vision.conversion_prompt(self.frame, 22))
        self.frame[114:123, 271:282] = 0
        self.assertIsNone(self.vision.conversion_prompt(self.frame, 22))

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

    def engine(self, directory):
        e = Engine(Config(ui_offset=22), state=State(Path(directory)/'state.json'))
        e.frame = Mock(return_value=self.frame)
        e.input = Mock()
        e.motion = Mock()
        e.motion.vars = {'a_keydelay': 50}
        e.has = Mock(return_value=False)
        e.dismiss_dialogs = Mock()
        e.check_disconnected = Mock()
        e.wait_for = Mock(return_value=True)
        return e

    def test_empty_backpack_needs_no_e_button_or_conversion_key(self):
        with tempfile.TemporaryDirectory() as directory:
            e = self.engine(directory)
            e.convert()
            e.motion.press.assert_not_called()
            e.motion.wait.assert_not_called()

    def test_reset_accepts_empty_prompt_after_camera_alignment(self):
        with tempfile.TemporaryDirectory() as directory:
            e = self.engine(directory)
            e.vision.hive = Mock(return_value=True)
            e.reset()
            self.assertTrue(e.at_hive)
            self.assertEqual(1, e.state.data['stats']['resets'])
            e.vision.hive.assert_called_once()
            self.assertEqual(1, e.motion.send.call_count)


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
