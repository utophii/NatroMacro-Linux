from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
from unittest import TestCase

import numpy as np

from natro_linux.config import Config, PUBLIC_SERVER, validate_server_url
from natro_linux.engine import ConversionFailed, Engine, ResetFailed
from natro_linux.motion import Cancelled, Motion
from natro_linux.platform import TraceInput
from natro_linux.reconnect import (Disconnected, GameLoad, Reconnector, SoberLog,
                                   server_attempts, visit_hives)
from natro_linux.scheduler import State
from natro_linux.vision import Vision


CODE = '12aB' * 8
SHARE = f'https://www.roblox.com/share?code={CODE}&type=Server'
PRIVATE = f'https://www.roblox.com/games/1537690962/Bee-Swarm-Simulator?privateServerLinkCode={CODE}'


class ServerTests(TestCase):
    def test_public_does_not_need_a_url(self):
        Config(reconnect=True).validate()
        for url in ('', 'https://roblox.com/games/1537690962', 'roblox://placeID=1537690962',
                    'roblox://experiences/start?placeId=1537690962'):
            with self.subTest(url=url):
                self.assertEqual([(PUBLIC_SERVER, i) for i in (1, 2, 3)], list(server_attempts(url)))

    def test_vip_codes_preserve_case_and_retry_before_public(self):
        link = f'roblox://placeId=1537690962&linkCode={CODE}'
        share = f'roblox://navigation/share_links?code={CODE}&type=Server'
        for url, expected in ((PRIVATE, link), (PRIVATE.replace('/games/', '/ru/games/'), link),
                              (link, link), (SHARE, share), (share, share),
                              (f'https://roblox.com/share?type=Server&code={CODE}', share)):
            with self.subTest(url=url):
                self.assertEqual([(expected, 1), (expected, 2), (expected, 3),
                                  (PUBLIC_SERVER, 1), (PUBLIC_SERVER, 2), (PUBLIC_SERVER, 3)],
                                 list(server_attempts(url)))

    def test_invalid_vip_never_becomes_public_or_appears_in_errors(self):
        for url in (SHARE.replace('Server', 'ExperienceInvite'), SHARE.replace(CODE, '123'),
                    SHARE.replace('roblox.com', 'roblox.com.invalid'), SHARE + '&code=' + CODE,
                    SHARE.replace('www.', 'other@'), PRIVATE.replace('1537690962', '15376909620'),
                    PRIVATE.replace(CODE, ''), PRIVATE.replace('https:', 'http:'),
                    'roblox://other?placeId=1537690962', PUBLIC_SERVER + '&userId=1',
                    PUBLIC_SERVER + '&linkCode=' + CODE + '&LinkCode=' + CODE,
                    PRIVATE + '\n', PRIVATE + '#fragment', ' ', None):
            with self.subTest(url=url), self.assertRaises(ValueError) as error:
                validate_server_url(url)
            self.assertNotIn(CODE, str(error.exception))

    def test_disabled_default_and_round_trip(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'config.json'
            path.write_text('{}')
            self.assertFalse(Config.load(path).reconnect)
            for url in ('', SHARE, PRIVATE):
                config = Config(reconnect=True, server_url=url)
                config.save(path)
                self.assertEqual(config, Config.load(path))
            with self.assertRaises(ValueError):
                Config(reconnect='false').validate()


class DisconnectLogTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/'latest.log'

    def test_only_new_complete_events_from_current_log(self):
        self.path.write_bytes(SoberLog.DISCONNECT + b' old\n')
        log = SoberLog(self.path)
        self.assertFalse(log.disconnected())
        with self.path.open('ab', buffering=0) as stream:
            stream.write(b'[DFLog::NetworkClient] Client:Disconnect\n' + SoberLog.DISCONNECT[:20])
            self.assertFalse(log.disconnected())
            stream.write(SoberLog.DISCONNECT[20:] + b' Lost connection\n')
            self.assertTrue(log.disconnected())
            self.assertFalse(log.disconnected())
            stream.write(SoberLog.DISCONNECT + b' lost\n' + SoberLog.JOIN + b'new\n')
            self.assertFalse(log.disconnected())

    def test_missing_or_rotated_log_cannot_trigger_reconnect(self):
        self.assertFalse(SoberLog(self.path).disconnected())
        self.path.touch()
        log = SoberLog(self.path)
        self.path.rename(self.path.with_name('old.log'))
        self.path.write_bytes(SoberLog.DISCONNECT + b' another session\n')
        self.assertFalse(log.disconnected())

    def test_idle_disconnect_requires_new_complete_278_record_after_last_join(self):
        prefix = b'Info [DFLog::NetworkClient] Client:Disconnect setting replicator disconnect reason to '
        self.path.write_bytes(prefix + b'278\n')
        log = SoberLog(self.path)
        with self.path.open('ab', buffering=0) as stream:
            stream.write(prefix + b'285\n' + prefix + b'2780\n')
            self.assertFalse(log.disconnected())
            stream.write(prefix + b'278\n' + SoberLog.JOIN + b'new\n')
            self.assertFalse(log.disconnected())
            stream.write(prefix + b'27')
            self.assertFalse(log.disconnected())
            stream.write(b'8\n')
            self.assertTrue(log.disconnected())
            self.assertFalse(log.disconnected())


class RejoinVisionTests(TestCase):
    def setUp(self):
        self.vision = Vision()
        self.load = GameLoad(self.vision)
        self.frame = np.full((500, 900, 4), [45, 145, 15, 255], np.uint8)
        for x in (150, 450):
            self.frame[22:58, x:x+294, :3] = [213, 223, 207]
            self.frame[25:53, x+60:x+288, :3] = 110
        self.place('offset/toppollen', 458, 36)

    def place(self, name, x, y):
        template = self.vision.templates.get(name)
        h, w = template.shape[:2]
        ink = template[:, :, 3] > 0
        self.frame[y:y+h, x:x+w][ink] = template[ink]

    def test_hud_must_be_stable_after_loading(self):
        self.assertIsNone(self.load.observe(self.frame, 0))
        clean = self.frame.copy()
        self.place('reconnect/loading', 300, 180)
        self.assertIsNone(self.load.observe(self.frame, 3))
        self.assertIsNone(self.load.observe(clean, 4))
        self.assertIsNone(self.load.observe(clean[1:], 6))
        self.assertIsNone(self.load.observe(clean, 9))
        self.assertEqual(22, self.load.observe(clean, 11))
        self.assertIsNone(self.load.observe(np.zeros_like(clean), 12))

    def test_disconnected_dialog_overrides_hud_but_sidebar_does_not(self):
        self.place('general/disconnected', 5, 200)
        self.assertFalse(self.vision.disconnected(self.frame))
        self.place('general/disconnected', 460, 270)
        with self.assertRaises(Disconnected):
            self.load.observe(self.frame, 0)

    def test_hovering_pointer_can_split_the_reconnect_button_edge(self):
        edge = self.vision.templates.get('general/disconnected')
        # A pointer in the middle breaks every 100-pixel run on the upper edge.
        self.frame[310:328, 462:622] = np.tile(edge, (1, 2, 1))[:, :160]
        self.frame[310:328, 534:550, :3] = 0
        self.frame[346:364, 10:110] = edge[::-1]
        self.assertFalse(self.vision.disconnected(self.frame))
        self.frame[346:364, 462:562] = edge[::-1]
        with self.assertRaises(Disconnected):
            self.load.observe(self.frame, 1)
        self.frame[310:328, 462:622, :3] = 0
        self.assertFalse(self.vision.disconnected(self.frame))

    def test_claim_requires_both_e_and_lettering(self):
        self.place('reconnect/claimhive', 440, 82)
        self.assertFalse(self.vision.claim_hive(self.frame, 22))
        self.place('general/e_button', 274, 62)
        self.assertFalse(self.vision.claim_hive(self.frame, 22))
        self.place('legacy/e_button', 271, 114)
        self.assertTrue(self.vision.claim_hive(self.frame, 22))
        self.frame[82:102, 440:491, :3] = 255
        self.assertFalse(self.vision.claim_hive(self.frame, 22))
        self.frame[82:102, 440:491, :3] = 0
        self.place('convert/makehoney', 359, 85)
        self.assertFalse(self.vision.claim_hive(self.frame, 22))


class RejoinControlTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.engine = Engine(Config(reconnect=True), state=State(Path(temp.name)/'state.json'))

    def test_all_six_starting_slots_and_fallbacks_release_movement(self):
        for preferred in range(1, 7):
            with self.subTest(preferred=preferred):
                trace = TraceInput()
                motion = Motion(trace, Config(hive_slot=preferred))
                visited = []
                for slot in visit_hives(motion, preferred):
                    self.assertFalse(trace.held)
                    visited.append(slot)
                self.assertEqual(preferred, visited[0])
                self.assertEqual(list(range(1, 7)), sorted(visited))
                self.assertNotIn('e', [key for _, key, _ in trace.events])

    def test_stop_cancels_before_window_actions_and_releases_input(self):
        e = self.engine
        trace = e.input = TraceInput()
        e.motion = Motion(trace, e.config, e.control)
        e.motion.send('{w down}{lbutton down}')
        e.at_hive = e.camera_down = True
        e.control.stop()
        with self.assertRaises(Cancelled):
            e.reconnect()
        self.assertFalse(trace.held)
        self.assertFalse(e.at_hive or e.camera_down)
        self.assertIsNone(e.motion)
        self.assertIsNone(e.input)

    def test_stop_interrupts_pause_without_a_game_window(self):
        self.engine.control.pause()
        stop = Timer(.05, self.engine.control.stop)
        stop.start()
        self.addCleanup(stop.join)
        with self.assertRaises(Cancelled):
            Reconnector(self.engine).wait()

    def test_stop_on_first_attempt_keeps_invitation_out_of_status(self):
        events = []
        e = self.engine
        e.config.server_url = SHARE

        def stop_on_attempt(event):
            events.append(event)
            e.control.stop()

        e.emit = stop_on_attempt
        with self.assertRaises(Cancelled):
            e.reconnect()
        self.assertEqual(len(events), 1)
        self.assertIn('VIP-сервер', events[0]['detail'])
        self.assertNotIn(CODE, str(events))

    def test_disabled_reconnect_never_starts_sober(self):
        self.engine.config.reconnect = False
        with self.assertRaisesRegex(Disconnected, 'выключен'):
            self.engine.reconnect()
        with self.assertRaisesRegex(ConversionFailed, 'timeout'):
            self.engine.reconnect(hive_error=ConversionFailed('timeout'))
        with self.assertRaisesRegex(ResetFailed, 'reset'):
            self.engine.reconnect(hive_error=ResetFailed('reset'))

    def test_reset_and_conversion_share_one_rejoin_without_limiting_disconnects(self):
        e = self.engine
        e.config.server_url = SHARE
        trace = e.input = TraceInput()
        e.motion = Motion(trace, e.config, e.control)
        e.motion.send('{w down}{lbutton down}')
        events = []

        def stop_before_window_actions(event):
            events.append(event['detail'])
            if len(events) >= 2:
                e.control.stop()

        e.emit = stop_before_window_actions
        with self.assertRaises(Cancelled):
            e.reconnect(hive_error=ConversionFailed('timeout'))
        self.assertFalse(trace.held)
        self.assertEqual('timeout', events[0])
        self.assertIn('VIP-сервер', events[1])
        self.assertNotIn(CODE, str(events))
        e.control.stopped.clear()
        with self.assertRaisesRegex(ConversionFailed, 'still stuck'):
            e.reconnect(hive_error=ConversionFailed('still stuck'))
        with self.assertRaisesRegex(ResetFailed, 'reset'):
            e.reconnect(hive_error=ResetFailed('reset'))
        self.assertEqual(2, len(events))
        with self.assertRaises(Cancelled):
            e.reconnect()
        self.assertEqual(events[1], events[2])
