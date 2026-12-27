from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch
import json

import numpy as np
from PySide6.QtGui import QImage

from natro_linux.config import Config, Field
from natro_linux.engine import DetectionError, Engine
from natro_linux.motion import Buffs, Cancelled
from natro_linux.platform import Capture, FocusLost, Geometry, GeometryUnavailable, PlatformError
from natro_linux.scheduler import State
from natro_linux.validation import EvidenceEngine, validate_in_game, validation_config


class FullscreenGeometryTests(TestCase):
    def setUp(self):
        self.output = {'x': -46, 'y': -1, 'width': 2560, 'height': 1440, 'scale': 1.0}
        self.layout = {'window_size': [2560, 1440], 'tile_size': [2560., 1440.],
                       'tile_pos_in_workspace_view': None, 'window_offset_in_tile': [0., 0.]}
        self.window = {'is_focused': True, 'is_floating': False, 'layout': self.layout}

    def test_missing_position_on_fullscreen_tile_uses_logical_output_origin(self):
        geo = Geometry.from_window(self.window, 'DP-2', self.output)
        self.assertEqual('-46,-1 2560x1440', geo.grim_region)
        self.assertEqual((0, 0), (geo.x - geo.output_x, geo.y - geo.output_y))

    def test_ambiguous_origins_still_require_window_capture(self):
        for change in ({'is_focused': False}, {'is_floating': True},
                       {'layout': dict(self.layout, window_offset_in_tile=[0, 1])},
                       {'layout': dict(self.layout, tile_size=[2560, 1450])},
                       {'layout': dict(self.layout, window_size=[2560, 1390], tile_size=[2560, 1390])}):
            with self.subTest(change=change), self.assertRaises(GeometryUnavailable):
                Geometry.from_window(dict(self.window, **change), 'DP-2', self.output)

    def test_explicit_position_is_never_overridden_by_size(self):
        self.layout['tile_pos_in_workspace_view'] = [10, 0]
        with self.assertRaisesRegex(PlatformError, 'fully visible'):
            Geometry.from_window(self.window, 'DP-2', self.output)


class PointerTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.engine = Engine(Config(), state=State(Path(self.temp.name) / 'state.json'))
        self.engine.motion = Mock()
        self.engine.input = Mock()
        self.engine.niri = Mock()
        self.engine.capture = Mock()
        self.engine.shape = (600, 800, 4)
        self.engine.capture.latest = np.zeros(self.engine.shape, dtype=np.uint8)
        self.engine.output = 'DP-2'
        self.geo = Geometry('DP-2', -1800, -480, 800, 600, -1920, -500, 1920, 1080)
        self.engine.capture.locate.return_value = self.geo

    def test_negative_output_origin_and_capture_scale(self):
        for scale in (.5, 1, 2):
            with self.subTest(scale=scale):
                self.engine.config.capture_scale = scale
                self.engine.move_pointer(200, 100)
                self.engine.input.absolute.assert_called_with(120 + 200/scale, 20 + 100/scale, 1920, 1080)

    def test_focus_loss_during_calibration_sends_no_pointer_event(self):
        self.engine.niri.require_focus.side_effect = FocusLost('Focus changed')
        with self.assertRaises(FocusLost):
            self.engine.move_pointer(200, 100)
        self.engine.input.absolute.assert_not_called()

    def test_output_change_during_calibration_sends_no_pointer_event(self):
        self.engine.capture.locate.return_value = replace(self.geo, output='DP-1')
        with self.assertRaises(DetectionError):
            self.engine.move_pointer(200, 100)
        self.engine.input.absolute.assert_not_called()

    def test_resize_during_calibration_sends_no_pointer_event(self):
        self.engine.capture.latest = np.zeros((500, 800, 4), dtype=np.uint8)
        with self.assertRaises(DetectionError):
            self.engine.move_pointer(200, 100)
        self.engine.input.absolute.assert_not_called()

    def test_outside_window_is_rejected_even_if_inside_output(self):
        for point in ((800, 100), (-1, 100), (200, 600)):
            with self.assertRaises(ValueError):
                self.engine.move_pointer(*point)
        self.engine.input.absolute.assert_not_called()

    def test_cached_geometry_is_refreshed_before_pointer_mapping(self):
        capture = Capture(Mock(), 123)
        capture.geometry = self.geo
        moved = replace(self.geo, x=-1700)
        def refresh():
            capture.geometry = moved
        capture.frame = Mock(side_effect=refresh)
        self.assertEqual(moved, capture.locate())
        capture.frame.assert_called_once()

    def test_patch_calibration_on_scaled_negative_origin_output(self):
        frame = np.random.default_rng(42).integers(0, 255, (400, 600, 4), dtype=np.uint8)
        frame[:, :, 3] = 255
        pixels = np.zeros((540, 960, 4), dtype=np.uint8)
        pixels[40:440, 80:680] = frame
        image = QImage(pixels.data, 960, 540, pixels.strides[0], QImage.Format.Format_RGBA8888)
        capture = Capture(Mock(), 123, scale=.5)
        capture.frame = Mock(return_value=frame)
        capture.latest = frame
        capture.output = 'DP-2'
        capture.logical = {'x': -1920, 'y': -500, 'width': 1920, 'height': 1080}
        with patch('natro_linux.platform.command', return_value=b'image'), \
             patch.object(QImage, 'fromData', return_value=image):
            geo = capture.locate()
        self.assertEqual((-1760, -420, 1200, 800), (geo.x, geo.y, geo.width, geo.height))
        self.assertEqual((-1920, -500), (geo.output_x, geo.output_y))

    def test_transient_locate_failure_is_retried_with_fresh_captures(self):
        self.engine.capture.locate.side_effect = [GeometryUnavailable('overlay'), self.geo]
        self.engine.move_pointer(200, 100)
        self.assertEqual(2, self.engine.capture.locate.call_count)
        self.engine.motion.wait.assert_called_once_with(.3)
        self.engine.input.absolute.assert_called_once()

    def test_persistent_locate_failure_saves_both_captures(self):
        frame = np.full((600, 800, 4), 255, dtype=np.uint8)
        output = np.full((700, 900, 4), 255, dtype=np.uint8)
        tiles = [{'tile': [8, 8], 'std': 40.0, 'offsets': [[0, 50]]}]
        self.engine.capture.locate_evidence = {'frame': frame, 'output': output, 'tiles': tiles}
        self.engine.capture.output = 'DP-2'
        self.engine.capture.locate.side_effect = GeometryUnavailable('disagree')
        with self.assertRaises(GeometryUnavailable):
            self.engine.move_pointer(200, 100)
        self.assertEqual(3, self.engine.capture.locate.call_count)
        self.engine.input.absolute.assert_not_called()
        folder = Path(self.temp.name)
        self.assertEqual((900, 700), QImage(str(folder / 'locate-output.png')).size().toTuple())
        self.assertEqual((800, 600), QImage(str(folder / 'locate-window.png')).size().toTuple())
        report = json.loads((folder / 'locate.json').read_text())
        self.assertEqual(tiles, report['tiles'])
        self.assertEqual('DP-2', report['output_name'])

    def test_cancel_between_locate_attempts_sends_no_pointer_event(self):
        self.engine.capture.locate.side_effect = GeometryUnavailable('overlay')
        self.engine.motion.wait.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            self.engine.move_pointer(200, 100)
        self.assertEqual(1, self.engine.capture.locate.call_count)
        self.engine.input.absolute.assert_not_called()

    def test_failed_patch_vote_records_tile_offsets(self):
        frame = np.random.default_rng(7).integers(0, 255, (400, 600, 4), dtype=np.uint8)
        frame[:, :, 3] = 255
        pixels = np.zeros((540, 960, 4), dtype=np.uint8)
        pixels[40:440, 80:680] = frame
        # Cover all but one sample tile, as a transient overlay would.
        pixels[40:440, 80:680][:, 72:] = 0
        pixels[40:440, 80:680][32:, :] = 0
        image = QImage(pixels.data, 960, 540, pixels.strides[0], QImage.Format.Format_RGBA8888)
        capture = Capture(Mock(), 123)
        capture.frame = Mock(return_value=frame)
        capture.latest = frame
        capture.output = 'DP-2'
        capture.logical = {'x': 0, 'y': 0, 'width': 960, 'height': 540}
        with patch('natro_linux.platform.command', return_value=b'image'), \
             patch.object(QImage, 'fromData', return_value=image):
            with self.assertRaises(GeometryUnavailable):
                capture.locate()
        tiles = {tuple(t['tile']): t['offsets'] for t in capture.locate_evidence['tiles']}
        self.assertEqual([[80, 40]], tiles[(8, 8)])
        self.assertEqual([], tiles[(260, 80)])
        self.assertEqual((540, 960, 4), capture.locate_evidence['output'].shape)

    def test_flat_output_cannot_invent_window_position(self):
        frame = np.zeros((400, 600, 4), dtype=np.uint8)
        image = QImage(960, 540, QImage.Format.Format_RGBA8888)
        image.fill(0)
        capture = Capture(Mock(), 123)
        capture.frame = Mock(return_value=frame)
        capture.latest = frame
        with patch('natro_linux.platform.command', return_value=b'image'), \
             patch.object(QImage, 'fromData', return_value=image):
            with self.assertRaises(GeometryUnavailable):
                capture.locate()


class ValidationTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / 'run'

    def test_configuration_is_isolated_and_uses_default_pollen_reader(self):
        source = Config(fields=[Field(name='pepper', minutes=15)], base_speed=29,
                        backpack_region=[79, 343, 604, 334], collections=['clock'],
                        memory_matches=['Normal'], hotbar=[{'key': '2', 'seconds': 60}],
                        server_url='private server', balloon_seconds=60)
        before = asdict(source)
        result = validation_config(source, 60)
        self.assertEqual(before, asdict(source))
        self.assertIsNone(result.backpack_region)
        self.assertEqual((29, 'pepper', 1, 'walk'),
                         (result.base_speed, result.fields[0].name,
                          result.fields[0].minutes, result.fields[0].return_method))
        self.assertFalse(result.collections or result.memory_matches or result.hotbar)
        self.assertEqual('', result.server_url)
        self.assertEqual('off', result.planters.mode)
        self.assertEqual(0, result.balloon_seconds)

    def test_invalid_duration_rejected_before_creating_report(self):
        for seconds in (0, float('nan'), 301):
            with self.assertRaises(ValueError):
                validate_in_game(Config(), seconds=seconds, output=self.folder)
        self.assertFalse(self.folder.exists())

    def test_existing_evidence_cannot_be_overwritten(self):
        self.folder.mkdir()
        with self.assertRaises(FileExistsError):
            validate_in_game(Config(), output=self.folder)

    def test_connect_failure_records_error_and_closes_control_server(self):
        with patch('natro_linux.validation.ControlServer') as server, \
             patch.object(EvidenceEngine, 'connect', side_effect=RuntimeError('No Wayland socket')):
            self.assertEqual(1, validate_in_game(Config(), output=self.folder))
        report = json.loads((self.folder / 'report.json').read_text())
        self.assertEqual('failed', report['status'])
        self.assertEqual('No Wayland socket', report['error'])
        self.assertFalse(report['checks']['cycle_finished'])
        server.return_value.close.assert_called_once()

    def test_controller_completion_still_requires_visual_review(self):
        events = []
        backend = Mock()
        def connect(engine):
            engine.input = backend
            events.append('connect')
        def pointers(engine):
            events.append('pointer')
            engine.report['checks']['inventory_open_click'] = True
            engine.report['checks']['inventory_close_click'] = True
        def convert(engine):
            events.append('convert')
            engine.report['checks']['empty_hive_after_conversion'] = True
        def gather(engine, field):
            events.append('gather')
            engine.report['checks']['walk_return_without_reset'] = True
            engine.report['checks']['cycle_finished'] = True
        with patch('natro_linux.validation.ControlServer'), \
             patch.object(EvidenceEngine, 'connect', connect), \
             patch.object(EvidenceEngine, 'evidence'), \
             patch.object(EvidenceEngine, 'pointer_checks', pointers), \
             patch.object(EvidenceEngine, 'reset'), \
             patch.object(EvidenceEngine, 'convert', convert), \
             patch.object(EvidenceEngine, 'gather', gather):
            self.assertEqual(0, validate_in_game(Config(), output=self.folder))
        report = json.loads((self.folder / 'report.json').read_text())
        self.assertEqual('needs_review', report['status'])
        self.assertTrue(report['review_required'])
        self.assertEqual(['connect', 'pointer', 'convert', 'gather'], events)
        backend.close.assert_called_once()

    def test_cancelled_run_releases_input_and_never_passes(self):
        backend = Mock()
        def cancel(engine):
            engine.input = backend
            raise Cancelled()
        with patch('natro_linux.validation.ControlServer'), \
             patch.object(EvidenceEngine, 'connect', cancel):
            self.assertEqual(1, validate_in_game(Config(), output=self.folder))
        report = json.loads((self.folder / 'report.json').read_text())
        self.assertEqual('cancelled', report['status'])
        backend.close.assert_called_once()

    def test_fallback_reset_is_not_a_successful_walk_return(self):
        report = {'checks': {}, 'frames': []}
        self.folder.mkdir()
        engine = EvidenceEngine(Config(), Mock(), self.folder, report)
        engine.returning = True
        with patch.object(Engine, 'reset'), patch.object(engine, 'evidence'):
            engine.reset()
        self.assertFalse(report['checks']['walk_return_without_reset'])

    def test_evidence_does_not_pause_a_held_movement_for_capture(self):
        self.folder.mkdir()
        engine = EvidenceEngine(Config(), Mock(), self.folder, {'checks': {}, 'frames': []})
        engine.input = Mock(held={'w'})
        engine.frame = Mock()
        with self.assertRaises(RuntimeError):
            engine.evidence('moving')
        engine.frame.assert_not_called()

    def test_buff_changes_save_strip_and_log_from_sampler(self):
        self.folder.mkdir()
        engine = EvidenceEngine(Config(), Mock(), self.folder, {'checks': {}, 'frames': []})
        self.assertEqual(engine.record_buffs, engine.buff_observer)
        pixels = np.zeros((200, 640, 4), dtype=np.uint8)
        for value in (Buffs(haste=10), Buffs(haste=10), Buffs(), Buffs(haste=3)):
            engine.buff_observer(pixels, 22, value)
        entries = [json.loads(line) for line in (self.folder / 'buffs.jsonl').read_text().splitlines()]
        self.assertEqual([10, 0, 3], [e['buffs']['haste'] for e in entries])
        self.assertEqual(['buffs-001.png', 'buffs-002.png', 'buffs-003.png'], [e['file'] for e in entries])
        self.assertEqual((640, 30), QImage(str(self.folder / 'buffs-001.png')).size().toTuple())
        self.assertAlmostEqual(Config().base_speed * 2, entries[0]['speed'])

    def test_buff_evidence_failure_never_reaches_the_sampler(self):
        engine = EvidenceEngine(Config(), Mock(), self.folder, {'checks': {}, 'frames': []})
        # The folder does not exist, so every write fails.
        engine.buff_observer(np.zeros((200, 640, 4), dtype=np.uint8), 22, Buffs(haste=1))


if __name__ == '__main__':
    main()
