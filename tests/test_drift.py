from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock

import numpy as np

from natro_linux.beesmas import parse_beesmas_flag
from natro_linux.config import Config, Field
from natro_linux.engine import Engine
from natro_linux.scheduler import State


class BeesmasFlagTests(TestCase):
    def test_upstream_flag_ignores_surrounding_whitespace(self):
        self.assertTrue(parse_beesmas_flag(b'1\n'))
        self.assertFalse(parse_beesmas_flag(b' \t0\r\n'))

    def test_invalid_or_oversized_flags_are_rejected(self):
        for data in (b'', b'2', b'10', b'0\n1', b'<html>', b'1' + b' ' * 64):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_beesmas_flag(data)


class DriftTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.engine = Engine(Config(ui_offset=22), state=State(Path(self.temp.name) / 'state.json'))
        self.engine.shape = (1390, 2560, 4)
        self.clock = [0.]
        self.engine.motion = Mock()
        self.engine.motion.now = lambda: self.clock[0]
        self.engine.motion.wait = lambda seconds: self.clock.__setitem__(0, self.clock[0] + seconds)
        self.engine.input = Mock()
        self.field = Field(name='pepper', pattern='e_lol')

    def frame_with_saturator(self, x, y, name='fdc/saturator'):
        frame = np.zeros((1390, 2560, 4), dtype=np.uint8)
        frame[:, :, 3] = 255
        self.place_saturator(frame, x, y, name)
        return frame

    def place_saturator(self, frame, x, y, name):
        template = self.engine.vision.templates.get(name)
        h, w = template.shape[:2]
        ink = template[:, :, 3] > 0
        frame[y:y+h, x:x+w][ink] = template[ink]

    def pressed(self):
        return [(c.args[0], c.args[1]) for c in self.engine.motion.key.call_args_list]

    def test_buff_icons_above_hud_line_are_not_a_saturator(self):
        # The live run matched the template in the buff bar at y=58.
        self.engine.frame = Mock(return_value=self.frame_with_saturator(80, 58))
        self.assertIsNone(self.engine.locate_sprinkler())

    def test_saturator_below_hud_line_is_found(self):
        self.engine.frame = Mock(return_value=self.frame_with_saturator(400, 300))
        self.assertEqual((400, 300), self.engine.locate_sprinkler())

    def test_nearest_saturator_to_capture_centre_wins(self):
        frame = self.frame_with_saturator(100, 1200)
        self.place_saturator(frame, 1100, 600, 'fdc/saturator')
        self.engine.frame = Mock(return_value=frame)
        self.assertEqual((1100, 600), self.engine.locate_sprinkler())

    def test_winter_saturator_requires_active_beesmas(self):
        frame = self.frame_with_saturator(400, 300, 'fdc/saturatorws')
        locate = self.engine.vision.sprinkler_position
        self.assertIsNone(locate(frame, 22, beesmas_active=False))
        self.assertEqual((400, 300), locate(frame, 22, beesmas_active=True))

    def test_winter_saturator_respects_hud_offset(self):
        frame = self.frame_with_saturator(400, 96, 'fdc/saturatorws')
        self.assertIsNone(self.engine.vision.sprinkler_position(frame, 22, beesmas_active=True))

    def test_beesmas_selects_nearest_across_both_templates(self):
        for near, far in [('fdc/saturatorws', 'fdc/saturator'), ('fdc/saturator', 'fdc/saturatorws')]:
            with self.subTest(near=near):
                frame = self.frame_with_saturator(100, 200, far)
                self.place_saturator(frame, 1280, 740, near)
                self.assertEqual((1280, 740), self.engine.vision.sprinkler_position(frame, 22, beesmas_active=True))

    def test_moves_each_axis_until_it_enters_the_centre_box(self):
        # Box is x 1196..1361, y 649..739 for 2560x1390.
        self.engine.locate_sprinkler = Mock(side_effect=[(1000, 500), (1100, 600), (1200, 640), (1250, 700)])
        self.engine.drift(self.field)
        self.assertEqual([('a', True), ('w', True), ('a', False), ('w', False)], self.pressed())
        released = {c.args[0] for c in self.engine.input.key.call_args_list if c.args[1] is False}
        self.assertEqual({'w', 'a', 's', 'd'}, released)

    def test_centred_saturator_sends_no_movement(self):
        self.engine.locate_sprinkler = Mock(return_value=(1300, 700))
        self.engine.drift(self.field)
        self.engine.motion.key.assert_not_called()

    def test_lost_saturator_stops_after_half_second(self):
        self.engine.locate_sprinkler = Mock(side_effect=[(2000, 1000)] + [None] * 100)
        self.engine.drift(self.field)
        self.assertIn(('d', True), self.pressed())
        self.assertIn(('s', True), self.pressed())
        self.assertLess(self.clock[0], 1)
        self.assertFalse([k for k in self.pressed()[2:] if k[1]])

    def test_saturator_out_of_reach_stops_after_six_seconds(self):
        self.engine.locate_sprinkler = Mock(return_value=(2000, 1000))
        self.engine.drift(self.field)
        self.assertGreaterEqual(self.clock[0], 6)
        self.assertLess(self.clock[0], 6.1)

    def test_stationary_pattern_skips_compensation(self):
        self.engine.locate_sprinkler = Mock()
        self.engine.drift(Field(name='pepper', pattern='Stationary'))
        self.engine.locate_sprinkler.assert_not_called()

    def test_disabled_compensation_skips_capture(self):
        self.field.drift_compensation = False
        self.engine.drift(self.field)
        self.engine.motion.key.assert_not_called()


if __name__ == '__main__':
    main()
