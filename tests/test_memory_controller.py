from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from natro_linux.config import Config
from natro_linux.engine import DetectionError, Disconnected, Engine
from natro_linux.memory_match import MemoryMatch, card_content, cleared_card
from natro_linux.motion import Motion
from natro_linux.platform import TraceInput
from natro_linux.scheduler import State
from natro_linux.vision import Vision


def board_frame(columns, back=(177, 128, 62)):
    # Upstream spacing and Sober colours. Leave the title blank to exercise
    # recognition when the font does not match either title template.
    frame = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
    left = 500 - 40 * columns
    frame[142:558, left-32:1000-left+32, :3] = [235, 200, 76]
    for x in range(left+40, 1000-left, 80):
        for y in range(230, 510, 80):
            frame[y-32:y+32, x-32:x+32, :3] = back
    return frame


class MemoryMatchScreenTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        state = State(Path(directory.name) / 'state.json', clock=lambda: 10000)
        self.engine = Engine(Config(ui_offset=22), state=state)
        self.engine.input = TraceInput()
        self.engine.motion = Motion(self.engine.input, self.engine.config)

    def add_hud(self, frame):
        middle = frame.shape[1]//2
        for x in (middle-300, middle):
            frame[22:58, x:x+294, :3] = [228, 233, 235]
            frame[26:54, x+60:x+288, :3] = 110
        text = self.engine.vision.templates.get('offset/toppollen')
        ink = text[:, :, 3] > 0
        frame[36:46, middle+8:middle+49][ink] = text[ink]

    def add_button(self, frame):
        # Key cap and E glyph from the 1440p interaction prompt.
        key = frame[58:124, 320:393, :3]
        key[:] = [144, 144, 149]
        key[4:-4, 4:-4] = [238, 238, 242]
        key[19:53, 28:32] = 88
        for y in (19, 34, 49):
            key[y:y+4, 28:48] = 88

    def test_night_requires_exact_ground_below_centre(self):
        vision = self.engine.vision
        for terrain in ('snow', 'grass'):
            with self.subTest(terrain=terrain):
                ground = vision.templates.get('night/confirm_night/' + terrain)
                frame = np.full((700, 1400, 4), 255, np.uint8)
                frame[22:32, 600:610] = ground
                frame[450:460, 50:60] = ground
                frame[450:460, 660:670] = ground
                frame[450:460, 660:670, 0] += 1
                self.assertFalse(vision.confirm_night(frame))
                frame[450:460, 660:670] = ground
                self.assertTrue(vision.confirm_night(frame))
                self.assertTrue(vision.confirm_night(frame[150:550, 400:1000]))

    def test_grid_without_readable_title_selects_the_right_board_size(self):
        for columns, back in [(4, (177, 128, 62)), (5, (190, 140, 67))]:
            frame = board_frame(columns, back)
            for game in ('Normal', 'Mega', 'Night', 'Extreme', 'Winter'):
                with self.subTest(game=game, columns=columns):
                    match = MemoryMatch(self.engine, game)
                    self.assertEqual(match.tiles == 4 * columns, match.title(frame))

    def test_wide_board_is_not_accepted_by_the_narrow_title_template(self):
        frame = board_frame(5)
        frame[155:160, 300:700] = self.engine.vision.templates.get('memorymatch/mmtitlewide')
        self.assertTrue(MemoryMatch(self.engine, 'Extreme').title(frame))
        self.assertFalse(MemoryMatch(self.engine, 'Normal').title(frame))

    def test_grid_fits_minimum_supported_window_with_clipped_title(self):
        frame = board_frame(4)[150:550, 200:800]
        self.assertTrue(MemoryMatch(self.engine, 'Normal').title(frame))

    def test_grid_survives_hover_disappearing_pairs_and_revealed_cards(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = board_frame(4)
        frame[198:502, 348:412, :3] = [235, 200, 76]
        frame[198:262, 428:492, :3] = [159, 115, 56]
        frame[368:412, 518:562, :3] = [30, 190, 230]
        frame[448:492, 518:562, :3] = [200, 30, 30]
        self.assertTrue(match.title(frame))

    def test_last_card_only_counts_on_a_board_with_confirmed_pairs(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = board_frame(4)
        frame[190:510, 340:580, :3] = [235, 200, 76]
        frame[190:350, 580:660, :3] = [235, 200, 76]
        frame[368:412, 598:642, :3] = [30, 190, 230]
        self.assertFalse(match.title(frame))
        match.memory.matched.update(range(14))
        self.assertTrue(match.title(frame))
        frame[190:510, 340:660, :3] = [25, 35, 45]
        self.assertFalse(match.title(frame))

    def test_yellow_panel_solid_brown_block_and_single_row_are_not_boards(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = board_frame(4)
        frame[270:510, 340:660, :3] = [235, 200, 76]
        self.assertFalse(match.title(frame))
        frame[190:510, 340:660, :3] = [177, 128, 62]
        self.assertFalse(match.title(frame))
        frame[190:510, 340:660, :3] = [235, 200, 76]
        self.assertFalse(match.title(frame))
        self.assertFalse(match.title(frame[180:520]))

    def test_already_open_board_does_not_press_e(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = board_frame(4)
        self.add_button(frame)
        self.assertTrue(match.activate(match.machine_prompt(frame)))
        self.assertEqual([], self.engine.input.events)

    def test_hud_and_light_strip_are_not_an_e_prompt(self):
        match = MemoryMatch(self.engine, 'Night')
        frame = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
        self.add_hud(frame)
        self.assertTrue(self.engine.has('general/e_button', frame, 15, True))
        self.assertFalse(match.machine_prompt(frame))
        frame[70:74, 320:370] = self.engine.vision.templates.get('general/e_button')
        self.assertFalse(match.machine_prompt(frame))

    def test_unavailable_machine_defers_without_input_or_success(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
        # Light HUD and red cooldown banner from the failed Normal run.
        frame[22:58, 200:800, :3] = 220
        frame[62:120, 324:676, :3] = [171, 50, 42]
        self.assertFalse(match.activate(match.machine_prompt(frame)))
        self.assertEqual([], self.engine.input.events)
        saved = State(self.engine.state.path).data
        self.assertEqual({'memorymatch-Normal': 10300}, saved['retry_after'])
        self.assertEqual({}, saved['completed'])
        self.assertNotIn('memory_matches', saved['stats'])

    def test_available_machine_presses_e_once(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
        self.add_button(frame)
        self.assertTrue(match.activate(match.machine_prompt(frame)))
        self.assertEqual([('e', True), ('e', False)], [event[1:] for event in self.engine.input.events])

    def test_e_without_board_defers_only_night_and_never_clicks(self):
        match = MemoryMatch(self.engine, 'Night')
        frame = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
        self.add_hud(frame)
        prompt = frame.copy()
        self.add_button(prompt)
        self.assertTrue(match.activate(match.machine_prompt(prompt)))
        self.assertFalse(match.board_open(frame))
        self.assertFalse(match.board_timeout(frame))
        self.assertEqual([('e', True), ('e', False)], [event[1:] for event in self.engine.input.events])
        saved = State(self.engine.state.path).data
        self.assertEqual({'memorymatch-Night': 10300}, saved['retry_after'])
        self.assertEqual({}, saved['completed'])
        self.assertEqual({'collection_failures': 1}, saved['stats'])

    def test_unrecognized_screen_or_visible_cards_cannot_be_skipped_after_e(self):
        match = MemoryMatch(self.engine, 'Night')
        blank = np.zeros((700, 1000, 4), np.uint8)
        partial = board_frame(4)
        partial[270:510, 340:660, :3] = [235, 200, 76]
        wide = board_frame(5)
        self.add_hud(partial)
        self.add_hud(wide)
        for frame in (blank, partial, wide):
            self.assertFalse(match.board_open(frame))
            with self.assertRaises(DetectionError):
                match.board_timeout(frame)
        self.assertEqual([], self.engine.input.events)

    def test_disconnection_is_not_an_unavailable_machine(self):
        match = MemoryMatch(self.engine, 'Normal')
        frame = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
        self.add_button(frame)
        template = self.engine.vision.templates.get('general/disconnected')
        h, w = template.shape[:2]
        frame[300:300+h, 400:400+w] = template
        with self.assertRaises(Disconnected):
            match.machine_prompt(frame)
        with self.assertRaises(Disconnected):
            match.board_open(frame)


class BoardRecognitionTests(unittest.TestCase):
    def test_title_with_different_font_shading(self):
        v = Vision()
        f = np.full((700, 1000, 4), [25, 35, 45, 255], np.uint8)
        f[140:558, 308:692, :3] = [235, 200, 76]
        template = v.templates.get('memorymatch/mmtitle')
        ink = template[:, :, :3].max(2) < 100
        patch = f[155:160, 350:650]
        patch[ink, :3] = 70
        e = SimpleNamespace(vision=v)
        m = MemoryMatch(e, 'Normal')
        self.assertTrue(m.title(f))
        f[530:550, 340:660, :3] = 25
        self.assertFalse(m.title(f))

    def test_closed_hover_and_empty_cards_are_not_items(self):
        for color in ([177,128,62,255], [159,115,56,255], [235,200,76,255]):
            patch = np.full((50,50,4),color,np.uint8)
            self.assertFalse(card_content(patch))
        self.assertTrue(cleared_card(patch))
        self.assertFalse(cleared_card(np.full((50,50,4),[177,128,62,255],np.uint8)))


class RevealTests(unittest.TestCase):
    def engine(self, frames):
        now = [0.]
        def wait(seconds): now[0] += seconds
        e = SimpleNamespace(frame=Mock(side_effect=frames), status=Mock(), move_pointer=Mock(),
                            input=Mock(), motion=SimpleNamespace(now=lambda:now[0],wait=wait,key=Mock()))
        m = MemoryMatch(e,'Normal')
        m.title = Mock(return_value=True)
        return e,m

    def frame(self, item=False, clear=False):
        f=np.full((700,1000,4),[235,200,76,255],np.uint8)
        x,y=380,230
        f[y-25:y+25,x-25:x+25]=[177,128,62,255]
        if item: f[y-15:y+15,x-12:x+12]=[30,190,230,255]
        if clear:f[y-25:y+25,x-25:x+25]=[235,200,76,255]
        return f

    def test_capture_after_reveal_is_stable_and_not_the_card_back(self):
        back=self.frame()
        item=self.frame(item=True)
        e,m=self.engine([back,item,item])
        self.assertTrue(m.reveal(0))
        self.assertTrue(card_content(m.memory.images[0]))
        e.input.key.assert_called_once_with('lbutton',False)
        self.assertEqual(3,e.frame.call_count)

    def test_failed_click_is_not_saved_as_item(self):
        e,m=self.engine([])
        e.frame=Mock(return_value=self.frame())
        self.assertIsNone(m.reveal(0))
        self.assertEqual({},m.memory.images)
        e.input.key.assert_called_once_with('lbutton', False)

    def test_matching_cards_cleared_before_capture_reuse_first_item(self):
        before=self.frame()
        after=self.frame(clear=True)
        e,m=self.engine([before,after])
        m.memory.images[1]=self.frame(item=True)[205:255,355:405].copy()
        self.assertTrue(m.reveal(0,partner=1))
        np.testing.assert_array_equal(m.memory.images[0],m.memory.images[1])

    def test_board_closing_after_second_click_finishes(self):
        e,m=self.engine([self.frame(),self.frame(),self.frame()])
        m.title=Mock(side_effect=[True,False,False])
        self.assertFalse(m.reveal(0,partner=1))
        self.assertEqual({},m.memory.images)


class UnreadCardSolverTests(unittest.TestCase):
    def solver(self, outcomes, cached=False, last=False):
        e = SimpleNamespace(frame=Mock(return_value=np.zeros((700,1000,4),np.uint8)),
                            wait_for=Mock(return_value=True), motion=SimpleNamespace(wait=Mock()))
        m = MemoryMatch(e, 'Normal')
        m.title = Mock(return_value=True)
        m.last_chance = Mock(return_value=last)
        if cached:
            m.memory.images[0] = np.full((50,50,4), 100, np.uint8)
            m.memory.images[1] = m.memory.images[0].copy()
        sequence = iter(outcomes)
        def reveal(index, partner=None):
            result = next(sequence)
            if result is True:
                m.memory.images[index] = np.full((50,50,4), 20*index, np.uint8)
            return result
        m.reveal = Mock(side_effect=reveal)
        return m

    def test_unread_first_card_continues_to_other_cards(self):
        m = self.solver([None, True, True, False])
        m.solve()
        self.assertEqual([0,1,2,3], [c.args[0] for c in m.reveal.call_args_list])
        self.assertNotIn(0, m.memory.images)
        self.assertIsNone(m.reveal.call_args_list[1].kwargs['partner'])
        self.assertEqual(set(), m.memory.matched)

    def test_unread_second_card_does_not_discard_first_item(self):
        m = self.solver([True, None, True, False])
        m.solve()
        self.assertEqual([0,1,2,3], [c.args[0] for c in m.reveal.call_args_list])
        self.assertIn(0, m.memory.images)
        self.assertNotIn(1, m.memory.images)
        self.assertEqual(set(), m.memory.matched)

    def test_failed_known_pair_is_not_marked_matched_from_cached_images(self):
        m = self.solver([None, None, False], cached=True)
        m.solve()
        self.assertEqual([0,2,3], [c.args[0] for c in m.reveal.call_args_list])
        self.assertEqual(set(), m.memory.matched)

    def test_unread_selection_does_not_end_last_chance_early(self):
        m = self.solver([None, True, False], last=True)
        m.solve()
        self.assertEqual(3, m.reveal.call_count)

    def test_unresponsive_board_has_bounded_retries(self):
        m = self.solver([])
        m.reveal = Mock(return_value=None)
        m.engine.wait_for = Mock(side_effect=[True, False])
        with self.assertRaisesRegex(DetectionError, 'после повторных попыток'):
            m.solve()
        clicks = [c.args[0] for c in m.reveal.call_args_list]
        self.assertEqual(list(range(16)), clicks[:16])
        self.assertEqual(64, len(clicks))


if __name__=='__main__':unittest.main()
