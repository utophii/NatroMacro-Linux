"""Collect evidence from one real Sober cycle without changing normal settings."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
from signal import SIGINT, SIGTERM, getsignal, signal
from tempfile import mkdtemp
from threading import Event, Timer
from time import monotonic

import numpy as np
from PySide6.QtGui import QImage

from .config import PlanterSettings, atomic_json, number, state_path
from .control import ControlServer
from .engine import DetectionError, Engine
from .inventory import Inventory
from .motion import Cancelled, Control
from .scheduler import State


MAX_BUFF_STRIPS = 300


def validation_config(config, seconds):
    number('validation seconds', seconds, 6, 300)
    field = replace(config.fields[0], minutes=seconds / 60, return_method='walk')
    result = replace(config, fields=[field], backpack_region=None, collections=[],
                     memory_matches=[], hotbar=[], planters=PlanterSettings(),
                     reconnect=False, server_url='', balloon_seconds=0)
    result.validate()
    return result


class EvidenceEngine(Engine):
    def __init__(self, config, control, folder, report):
        self.folder = folder
        self.report = report
        self.started = monotonic()
        self.returning = False
        self.buff_strips = 0
        self.last_buffs = None
        super().__init__(config, control, self.record_event, State(folder / 'state.json'))
        self.buff_observer = self.record_buffs

    def record_buffs(self, pixels, offset, value):
        # Runs on the sampler thread. It writes only its own files, never the
        # shared report, and must not turn a diagnostics error into a stop.
        try:
            values = asdict(value)
            if values == self.last_buffs or self.buff_strips >= MAX_BUFF_STRIPS:
                return
            self.last_buffs = values
            self.buff_strips += 1
            name = f'buffs-{self.buff_strips:03d}.png'
            strip = np.ascontiguousarray(pixels[offset+48:offset+78])
            image = QImage(strip.data, strip.shape[1], strip.shape[0], strip.strides[0],
                           QImage.Format.Format_RGBA8888)
            saved = image.save(str(self.folder / name))
            entry = {'elapsed_seconds': round(monotonic() - self.started, 3),
                     'file': name if saved else None, 'buffs': values,
                     'speed': round(value.speed(self.config), 2)}
            with (self.folder / 'buffs.jsonl').open('a') as stream:
                stream.write(json.dumps(entry) + '\n')
        except Exception:
            pass

    def record_event(self, event):
        event = dict(event, elapsed_seconds=round(monotonic() - self.started, 3))
        with (self.folder / 'events.jsonl').open('a') as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + '\n')
        print(json.dumps(event, ensure_ascii=False), flush=True)

    def save_report(self):
        atomic_json(self.folder / 'report.json', self.report)

    def connect(self):
        super().connect()
        self.report['config'] = asdict(self.config)
        self.report['session'] = {'window_id': self.window_id, 'output': self.output,
                                  'capture': self.capture.backend}
        self.save_report()

    def evidence(self, stage):
        # Extra captures are restricted to stationary boundaries. They must not
        # extend a timed movement or a held tool/button interval.
        if self.input.held:
            raise RuntimeError('Cannot collect validation evidence while input is held')
        frame = self.frame(fresh=True)
        filename = f'{len(self.report["frames"]):02d}-{stage}.png'
        path = self.save_diagnostic_frame(frame, filename)
        if path is None:
            raise RuntimeError('Could not save validation screenshot')
        entry = {
            'stage': stage, 'file': path.name,
            'elapsed_seconds': round(monotonic() - self.started, 3),
            'capture': self.capture.backend, 'shape': list(frame.shape),
            'backpack_percent': self.vision.backpack(frame, None, self.config.ui_offset),
            'empty_hive': self.vision.empty_hive(frame, self.config.ui_offset),
            'hive_prompt': bool(self.hive_prompt(frame)),
            'buffs': asdict(self.vision.buffs(frame, self.config.ui_offset)),
        }
        self.report['frames'].append(entry)
        self.save_report()
        self.record_event({'evidence': entry})
        return entry

    def pointer_checks(self):
        inventory = Inventory(self)
        inventory.open()
        self.evidence('menus-closed')
        inventory.open('itemmenu')
        self.evidence('inventory-open')
        self.report['checks']['inventory_open_click'] = True
        height, width = self.shape[:2]
        # Only movement here. The open menu releases Sober's game pointer lock.
        points = [(width * x, height * y) for x, y in
                  ((.15, .2), (.85, .2), (.5, .5), (.15, .8), (.85, .8))]
        for index, (x, y) in enumerate(points):
            self.move_pointer(x, y)
            self.motion.wait(.2)
            path = self.folder / f'pointer-{index + 1}.png'
            window = self.niri.require_focus(self.window_id)
            self.niri.action('screenshot-window', '--id', self.window_id,
                             '--path', str(path), '--show-pointer', 'true')
            deadline = monotonic() + 3
            while True:
                self.motion.checkpoint()
                image = QImage(str(path)) if path.exists() else QImage()
                if not image.isNull():
                    break
                if monotonic() >= deadline:
                    raise DetectionError('Pointer screenshot did not finish')
                self.motion.wait(.05)
            logical_size = window['layout']['window_size']
            expected = [x / self.config.capture_scale * image.width() / logical_size[0],
                        y / self.config.capture_scale * image.height() / logical_size[1]]
            self.report['pointer_frames'].append({
                'file': path.name, 'target_in_capture': [x, y],
                'expected_cursor_hotspot_in_png': expected,
                'png_size': [image.width(), image.height()],
                'geometry': asdict(self.capture.geometry),
            })
            self.save_report()
        inventory.open()
        self.evidence('inventory-closed')
        self.report['checks']['inventory_close_click'] = True
        self.save_report()

    def reset(self):
        if self.returning:
            self.report['checks']['walk_return_without_reset'] = False
            self.save_report()
        super().reset()
        self.evidence('hive-after-reset')

    def sprinklers(self, field):
        self.evidence('field-arrival')
        super().sprinklers(field)
        self.evidence('sprinklers-finished')

    def convert(self):
        self.input.release_all()
        self.evidence('return-before-conversion' if self.returning else 'initial-before-conversion')
        super().convert()
        result = self.evidence('return-after-conversion' if self.returning else 'initial-after-conversion')
        if self.returning:
            self.report['checks']['empty_hive_after_conversion'] = result['empty_hive']
        self.save_report()

    def gather(self, field):
        self.returning = True
        self.report['checks']['walk_return_without_reset'] = True
        super().gather(field)
        self.report['checks']['cycle_finished'] = True
        self.save_report()


def validate_in_game(config, seconds=60, timeout=900, output=None):
    config = validation_config(config, seconds)
    number('validation timeout', timeout, 30, 3600)
    if output is None:
        parent = state_path().parent / 'validation'
        parent.mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix='run-', dir=parent))
    else:
        folder = Path(output).expanduser().absolute()
        folder.mkdir(parents=True, exist_ok=False)
    report = {
        'schema': 1, 'started_utc': datetime.now(timezone.utc).isoformat(),
        'status': 'running', 'config': asdict(config), 'timeout_seconds': timeout,
        'checks': {'inventory_open_click': False, 'inventory_close_click': False,
                   'walk_return_without_reset': False, 'empty_hive_after_conversion': False,
                   'cycle_finished': False},
        'frames': [], 'pointer_frames': [],
        'review_required': [
            'Compare visible cursor hotspots with all five recorded target coordinates',
            'Confirm the character reaches the selected field and stays there while gathering',
            'Compare Pollen counters before gathering and before conversion to confirm collection',
            'Confirm walking reaches the owned hive without a fallback reset',
            'Confirm Pollen decreases during conversion and ends at zero',
        ],
        'limits': 'Controller completion and template matches alone do not prove an in-game pass. '
                  'Gather duration is checked between patterns and may exceed the requested seconds.',
    }
    control = Control()
    engine = EvidenceEngine(config, control, folder, report)
    engine.save_report()
    print(f'Validation report: {folder / "report.json"}', flush=True)
    timed_out = Event()

    def expire():
        timed_out.set()
        control.stop()

    def handle(action):
        if action == 'stop':
            control.stop()
        elif action != 'status':
            return {'error': 'Validation supports stop and status only'}
        return {'action': 'Validation', 'report': str(folder / 'report.json'), 'status': report['status']}

    server = None
    timer = Timer(timeout, expire)
    timer.daemon = True
    old_handlers = {}
    result = 1
    try:
        server = ControlServer(handle)
        for signum in (SIGINT, SIGTERM):
            old_handlers[signum] = getsignal(signum)
            signal(signum, lambda *_: control.stop())
        timer.start()
        engine.connect()
        engine.evidence('connected')
        engine.pointer_checks()
        engine.reset()
        engine.convert()
        engine.gather(config.fields[0])
        if not all(report['checks'].values()):
            raise DetectionError('Cycle finished, but a validation check failed. Inspect report.json.')
        report['status'] = 'needs_review'
        result = 0
    except Cancelled:
        report['status'] = 'timed_out' if timed_out.is_set() else 'cancelled'
    except Exception as exc:
        report['status'] = 'failed'
        report['error'] = str(exc)
        engine.report_failure(exc)
    finally:
        timer.cancel()
        try:
            if engine.input:
                engine.input.close()
        finally:
            if engine.buff_sampler:
                engine.buff_sampler.close()
            if server:
                server.close()
            for signum, handler in old_handlers.items():
                signal(signum, handler)
            report['finished_utc'] = datetime.now(timezone.utc).isoformat()
            engine.save_report()
    print(f'Validation {report["status"]}: {folder / "report.json"}', flush=True)
    return result
