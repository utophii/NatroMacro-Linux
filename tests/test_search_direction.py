from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from numpy import full, uint8

from natro_linux.config import Config
from natro_linux.engine import Engine
from natro_linux.inventory import Inventory
from natro_linux.scheduler import State
from natro_linux.vision import Vision


class SearchDirectionTests(TestCase):
    def setUp(self):
        self.vision = Vision()

    def frame_with(self, key, positions):
        frame = full((420, 640, 4), [80, 100, 75, 255], dtype=uint8)
        template = self.vision.templates.get(key)
        h, w = template.shape[:2]
        ink = template[:, :, 3] > 0
        for x, y in positions:
            frame[y:y+h, x:x+w][ink] = template[ink]
        return frame

    def test_inventory_uses_top_label_in_leftmost_column(self):
        key = 'inventory/paperplanter'
        frame = self.frame_with(key, [(10, 100), (130, 180), (70, 260), (70, 340)])
        with TemporaryDirectory() as directory:
            engine = Engine(Config(ui_offset=22), state=State(Path(directory)/'state.json'))
            self.assertEqual((30, 300), Inventory(engine).visible_item(frame, key))

    def test_dialog_uses_bottom_right_match_in_centre_strip(self):
        frame = self.frame_with('general/dialog', [(280, 290), (280, 330), (340, 330), (500, 350)])
        match = self.vision.dialog_match(frame, 'dialog')
        self.assertEqual((340, 330), (match.x, match.y))

    def test_confirmation_buttons_search_bottom_row_from_opposite_sides(self):
        for name, x in [('yes', 150), ('no', 300)]:
            with self.subTest(button=name):
                frame = self.frame_with('general/'+name, [(400, 180), (150, 240), (300, 240), (300, 355)])
                match = self.vision.dialog_match(frame, name)
                self.assertEqual((x, 240), (match.x, match.y))

    def test_matches_outside_the_prompt_are_ignored(self):
        for name in ('yes', 'no'):
            with self.subTest(button=name):
                frame = self.frame_with('general/'+name, [(20, 200), (150, 100), (300, 355)])
                self.assertIsNone(self.vision.dialog_match(frame, name))
