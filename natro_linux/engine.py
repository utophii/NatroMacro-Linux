from __future__ import annotations
from collections import deque
from dataclasses import asdict, dataclass
from threading import Event
import time
from .beesmas import start_beesmas_check
from .buff_sampler import BuffSampler
from .config import Config, atomic_json
from .memory_match import GAMES, MemoryMatch
from .motion import Motion, Control, Cancelled, RestartCycle
from .platform import Niri, NativeInput, Capture, PlatformError, FocusLost, GeometryUnavailable
from .reconnect import Disconnected, Reconnector, SoberLog
from .scheduler import COLLECTIONS, State
from .vision import DetectionError, Vision


class HiveError(DetectionError):
    """The hive could not be confirmed or conversion stalled."""


class ResetFailed(HiveError):
    """All reset attempts failed with the BSS HUD still visible."""


class ConversionFailed(HiveError):
    """Conversion still failed after returning to the hive on a recognized HUD."""


@dataclass
class ConversionProgress:
    active_seen: bool = False
    empty_samples: int = 0
    missing_samples: int = 0

    def observe(self, prompt, pack=None):
        """Confirm completion or allow two transient frames during a prompt change."""
        if prompt == 'empty':
            return True
        if prompt == 'active':
            self.active_seen = True
            empty = pack is not None and pack <= 1
        elif prompt == 'make' and self.active_seen:
            # Make Honey can return on completion. If it never went away,
            # the original key press may have missed.
            empty = True
        else:
            self.empty_samples = 0
            self.missing_samples += 1
            if self.missing_samples >= 3:
                if prompt == 'make':
                    raise HiveError('Игра не начала конвертацию после нажатия E.')
                raise HiveError('Во время конвертации пропала подсказка улья.')
            return False
        self.missing_samples = 0
        self.empty_samples = self.empty_samples + 1 if empty else 0
        return self.empty_samples >= 3


class Engine:
    def __init__(self, config: Config, control=None, emit=None, state=None):
        config.validate()
        unknown = set(config.collections) - COLLECTIONS.keys()
        if unknown:
            raise ValueError(f'Collection controllers not ported: {sorted(unknown)}')
        self.config = config
        self.control = control or Control()
        self.emit = emit or (lambda event: None)
        self.state = state or State()
        self.niri = Niri()
        self.vision = Vision()
        self.input = None
        self.motion = None
        self.capture = None
        self.window_id = None
        self.at_hive = False
        self.camera_down = False
        self.backpack_region = config.backpack_region
        self.hotbar_last = {}
        self.frame_time = -1.
        self.cached_frame = None
        self.shape = None
        self.output = None
        self.buff_sampler = None
        self.session_log = None
        self.rejoined_for_hive = False
        self.beesmas_active: bool | None = None
        self._beesmas_check = None
        # Optional evidence hook, called from the buff sampler thread.
        self.buff_observer = None

    def status(self, action, detail=''):
        self.emit({'time': time.time(), 'action': action, 'detail': detail, 'stats': dict(self.state.data['stats'])})

    def save_diagnostic_frame(self, frame, filename):
        if frame is None:
            return None
        from PySide6.QtGui import QImage
        path = self.state.path.parent / filename
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            image = QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0], QImage.Format.Format_RGBA8888)
            return path if image.save(str(path)) else None
        except Exception:
            # Optional diagnostics must never replace the original failure.
            return None

    def report_failure(self, error):
        if self.input:
            try:
                self.input.release_all()
            except Exception:
                pass
        # Use the last captured game frame, never refocus or send input to obtain it.
        path = self.save_diagnostic_frame(self.cached_frame, 'last-error.png')
        age = max(0, time.monotonic()-self.frame_time) if self.cached_frame is not None else None
        try:
            atomic_json(self.state.path.parent / 'last-error.json', {
                'time': time.time(), 'error': str(error), 'window_id': self.window_id,
                'frame': str(path) if path else None, 'frame_age_seconds': age,
            })
        except Exception:
            pass
        detail = str(error)
        if path:
            detail += f' Последний кадр: {path}, давность {age:.1f} с.'
        self.status('Ошибка', detail)

    def preflight_frame(self):
        # Focusing a scrolling Niri workspace can briefly expose an unfinished
        # game frame. Retry before creating any input device.
        for attempt in range(3):
            frame = self.capture.frame()
            if self.config.reconnect:
                self.check_disconnected(frame)
            offset = self.vision.hud_offset(frame)
            if offset is not None:
                return frame, offset
            if attempt < 2 and self.control.stopped.wait(.3):
                raise Cancelled()
        path = self.save_diagnostic_frame(frame, 'unrecognized-bss.png')
        detail = f' Кадр для диагностики: {path}' if path else ''
        raise DetectionError('Интерфейс Bee Swarm Simulator не распознан. Игровые нажатия не отправлены.'+detail)

    def connect(self):
        self.status('Подключение', 'Sober / Niri')
        window = self.niri.select(self.config.app_id, self.config.window_id)
        self.attach_window(window['id'])
        self.start_session(*self.preflight_frame())

    def attach_window(self, window_id):
        self.window_id = window_id
        self.session_log = SoberLog() if self.config.reconnect else None
        self.niri.focus(self.window_id)
        if self.control.stopped.wait(.4):
            raise Cancelled()
        self.niri.require_focus(self.window_id)
        self.capture = Capture(self.niri, self.window_id, self.config.capture_scale)

    def window_closed(self):
        return (self.window_id is not None
                and all(w['id'] != self.window_id for w in self.niri.windows(self.config.app_id)))

    def close_session(self):
        try:
            if self.input:
                self.input.close()
        finally:
            self.input = self.motion = None
            if self.buff_sampler:
                self.buff_sampler.close()
                self.buff_sampler = None
            self.at_hive = self.camera_down = False
            self.session_log = None
            self.capture = self.cached_frame = self.shape = self.output = None
            self.frame_time = -1.

    def start_session(self, initial_frame, detected_offset):
        if initial_frame.shape[0] < 400 or initial_frame.shape[1] < 600:
            raise DetectionError('Окно игры слишком маленькое для шаблонов Natro')
        self.output = self.capture.output
        self.cached_frame = initial_frame
        self.frame_time = time.monotonic()
        self.shape = initial_frame.shape
        self.config.ui_offset = detected_offset
        self.status('Распознано', f'BSS, смещение UI {detected_offset}, захват {self.capture.backend}')
        self.backpack_region = self.vision.pollen_region(initial_frame, self.config.backpack_region, detected_offset)
        if self.config.backpack_region and self.backpack_region is None:
            self.status('Калибровка', 'Область рюкзака вне полосы Pollen. Использую стандартный счётчик.')
        disconnected = Event()

        def check_focus():
            self.niri.require_focus(self.window_id)
            if disconnected.is_set():
                raise Disconnected('Roblox потерял соединение')

        check_focus()
        self.input = NativeInput(self.output)
        self.motion = Motion(self.input, self.config, self.control, check_focus)
        self.motion.cannon_handler = self.goto_cannon
        if self.config.dynamic_speed or self.config.reconnect:
            self.start_sampler(initial_frame, disconnected)
        if (self.beesmas_active is None and self._beesmas_check is None
                and any(f.uses_drift_compensation for f in self.config.fields)):
            self._beesmas_check = start_beesmas_check()

    def start_sampler(self, initial_frame, disconnected):
        # Reuse the background capture during long walks and timed waits.
        # A late read from an old window can only signal its own session.
        capture = Capture(self.niri, self.window_id, self.config.capture_scale)
        vision = Vision()
        log = self.session_log
        dynamic = self.config.dynamic_speed
        offset, shape, output = self.config.ui_offset, initial_frame.shape, self.output

        def sample():
            if log is not None and log.disconnected():
                disconnected.set()
                raise Disconnected('Roblox потерял соединение')
            pixels = capture.frame()
            if log is not None and vision.disconnected(pixels):
                disconnected.set()
                raise Disconnected('Roblox потерял соединение')
            if not dynamic:
                return None
            if pixels.shape != shape or capture.output != output:
                raise DetectionError('Окно изменилось при чтении баффов. Перезапусти макрос.')
            value = vision.buffs(pixels, offset)
            if self.buff_observer is not None:
                self.buff_observer(pixels, offset, value)
            return value

        initial_buffs = vision.buffs(initial_frame, offset) if dynamic else None
        self.buff_sampler = BuffSampler(sample, initial_buffs, interval=.25 if dynamic else 1.)
        if dynamic:
            self.motion.buffs = initial_buffs
            reported = asdict(initial_buffs)
            def current_buffs():
                nonlocal reported
                value = self.buff_sampler.get()
                values = asdict(value)
                if values != reported:
                    reported = values
                    active = ', '.join(f'{k}={v}' for k, v in values.items() if v) or 'нет'
                    self.status('Скорость', f'Расчётная {value.speed(self.config):g}, баффы: {active}')
                return value
            self.motion.buff_provider = current_buffs
            self.status('Скорость', f'Базовая {self.config.base_speed:g}, с распознанными баффами {initial_buffs.speed(self.config):g}')

    def finish_beesmas_check(self):
        if self._beesmas_check is None:
            return
        # Settle on one set of templates before gathering, without delaying input.
        try:
            self.beesmas_active = self._beesmas_check.result(timeout=0)
        except Exception as exc:
            self.beesmas_active = False
            reason = str(exc) or 'истекло время ожидания'
            self.status('Beesmas', f'Не удалось проверить событие ({reason}). '
                        'Используется только обычный шаблон спринклера.')
        else:
            self.status('Beesmas', 'Событие активно' if self.beesmas_active else 'Событие неактивно')
        finally:
            self._beesmas_check = None

    def frame(self, fresh=False):
        self.motion.checkpoint()
        if fresh or time.monotonic() - self.frame_time > .2:
            frame = self.capture.frame()
            if self.capture.output != self.output:
                raise DetectionError('Окно перемещено на другой монитор. Перезапусти макрос.')
            if self.config.reconnect:
                self.check_disconnected(frame)
            if self.shape is not None and frame.shape != self.shape:
                raise DetectionError('Размер окна изменился. Перезапусти макрос после настройки окна.')
            self.shape = frame.shape
            self.cached_frame = frame
            self.frame_time = time.monotonic()
        return self.cached_frame

    def top(self, frame):
        h, w = frame.shape[:2]
        return (max(0, w//2-200), self.config.ui_offset, min(400, w), min(160, h-self.config.ui_offset))

    def has(self, name, frame=None, tolerance=8, top=False):
        frame = self.frame() if frame is None else frame
        return self.vision.has(frame, name, tolerance, self.top(frame) if top else None)

    def wait_for(self, predicate, timeout, interval=.2):
        """Return the first truthy result, including a match from that frame, or False on timeout."""
        deadline = self.motion.now() + timeout
        while self.motion.now() < deadline:
            if result := predicate(self.frame(fresh=True)):
                return result
            self.motion.wait(interval)
        return False

    def check_disconnected(self, frame=None):
        if self.vision.disconnected(self.frame() if frame is None else frame):
            raise Disconnected('Roblox потерял соединение')

    def locate_window(self, attempts=3):
        # A notification, view animation or other transient overlay on the
        # output breaks one patch vote. Each retry recaptures both images and
        # still needs two agreeing patches, so stale coordinates are never used.
        for attempt in range(attempts):
            try:
                return self.capture.locate()
            except GeometryUnavailable:
                if attempt == attempts - 1:
                    self.save_locate_evidence()
                    raise
            self.motion.wait(.3)

    def save_locate_evidence(self):
        evidence = getattr(self.capture, 'locate_evidence', None)
        if not evidence:
            return
        # Optional diagnostics must never replace the original failure.
        window = self.save_diagnostic_frame(evidence['frame'], 'locate-window.png')
        output = self.save_diagnostic_frame(evidence['output'], 'locate-output.png')
        try:
            atomic_json(self.state.path.parent / 'locate.json', {
                'time': time.time(), 'output_name': self.capture.output,
                'window_png': str(window) if window else None,
                'output_png': str(output) if output else None,
                'tiles': evidence['tiles'],
            })
        except Exception:
            pass

    def move_pointer(self, x, y):
        self.motion.checkpoint()
        geo = self.locate_window()
        # Calibration captures take time. Recheck focus and the output before
        # sending coordinates to the device bound during connect().
        self.niri.require_focus(self.window_id)
        if geo.output != self.output:
            raise DetectionError('Окно перемещено на другой монитор. Перезапусти макрос.')
        if self.capture.latest.shape != self.shape:
            raise DetectionError('Размер окна изменился. Перезапусти макрос после настройки окна.')
        if not (0 <= x < self.shape[1] and 0 <= y < self.shape[0]):
            raise ValueError('Pointer target outside captured window')
        self.motion.checkpoint()
        local_x = geo.x - geo.output_x + x/self.config.capture_scale
        local_y = geo.y - geo.output_y + y/self.config.capture_scale
        self.input.absolute(local_x, local_y, geo.output_width, geo.output_height)

    def click(self, x, y):
        self.move_pointer(x, y)
        self.motion.press('lbutton')

    def drag(self, start, end):
        self.move_pointer(*start)
        self.motion.key('lbutton', True)
        try:
            for step in range(1, 21):
                self.move_pointer(*(start[i]+(end[i]-start[i])*step/20 for i in (0, 1)))
                self.motion.wait(.025)
        finally:
            self.input.key('lbutton', False)

    def dismiss_dialogs(self):
        from .inventory import Inventory
        Inventory(self).open()
        for _ in range(20):
            frame = self.frame(fresh=True)
            m = self.vision.dialog_match(frame, 'dialog')
            if not m:
                break
            self.click(m.x + m.width/2, max(0, m.y-15))
            self.motion.wait(.15)
        frame = self.frame(fresh=True)
        for name in ('no', 'closegui'):
            m = self.vision.dialog_match(frame, name)
            if m:
                self.click(m.x+m.width/2, m.y+m.height/2)
                self.motion.wait(.2)
        frame = self.frame(fresh=True)
        if self.has('general/shiftlock', frame, tolerance=8):
            self.motion.press('lshift')

    def reset(self):
        self.status('Возврат', 'Сброс персонажа и поиск улья')
        self.input.release_all()
        self.at_hive = False
        landmark_seen = False
        for attempt in range(3):
            self.check_disconnected()
            self.dismiss_dialogs()
            old_delay = self.motion.vars['a_keydelay']
            self.motion.set_key_delay(250 + self.config.key_delay_ms)
            try:
                self.motion.send('{esc}{r}{enter}')
            finally:
                self.motion.set_key_delay(old_delay)
            self.motion.wait(2)
            # Give the respawn animation time to finish, bounded to 12 seconds.
            self.wait_for(lambda f: not self.has('reset/emptyhealth', f), 12)
            self.motion.wait(1)
            for rotation in range(4):
                self.motion.wait(.25)
                frame = self.frame(fresh=True)
                self.check_disconnected(frame)
                if self.vision.hive(frame):
                    landmark_seen = True
                    self.status('Улей', 'Ориентир камеры найден, проверка подсказки')
                    self.motion.press('.', 4)
                    if self.camera_down:
                        self.motion.press('pageup')
                        self.camera_down = False
                    self.motion.press('o', 5)
                    self.motion.wait(.5)
                    if self.wait_for(self.hive_prompt, 1, .25):
                        self.at_hive = True
                        self.state.increment('resets')
                        return
                self.motion.press('.', 4)
                if rotation == 1:
                    self.motion.press('pageup' if self.camera_down else 'pagedown')
                    self.camera_down = not self.camera_down
            self.status('Повтор', f'Улей не распознан, попытка {attempt+1}/3')
        reason = 'не распознана подсказка улья' if landmark_seen else 'не найден ориентир камеры у улья'
        error = ResetFailed(f'После трёх сбросов персонажа {reason}.')
        self.check_recovery_hud(error)
        raise error

    def check_recovery_hud(self, error):
        # A disconnect takes precedence over local recovery. Do not reset or
        # restart Sober on an unknown screen or after a HUD layout change.
        frame = self.frame(fresh=True)
        self.check_disconnected(frame)
        if self.vision.hud_offset(frame) != self.config.ui_offset:
            raise HiveError(f'{error} Интерфейс BSS не распознан, восстановление остановлено.') from error

    def confirm_hive(self):
        frame = self.frame(fresh=True)
        return bool(self.hive_prompt(frame))

    def hive_prompt(self, frame):
        return self.vision.conversion_prompt(frame, self.config.ui_offset, require_hive=True)

    def goto_cannon(self):
        self.status('Маршрут', 'Красная пушка')
        for _ in range(3):
            self.motion.send('{space down}{d down}')
            self.motion.sleep_ms(100)
            self.motion.send('{space up}')
            self.motion.move(2, 'd')
            self.motion.move(1.5, 'w', 'd')
            self.motion.key('d', True)
            try:
                found = self.wait_for(lambda f: self.has('general/redcannon', f, 8, True), 10, .05)
            finally:
                self.input.key('d', False)
            if found:
                for _ in range(10):
                    self.motion.wait(.5)
                    if self.has('general/redcannon', self.frame(fresh=True), 8, True):
                        return
                    self.motion.move(1.5, 'a')
            self.reset()
            self.motion.goto_ramp()
        raise DetectionError('Пушка не распознана после трёх попыток')

    def find_hive_slot(self):
        if not self.confirm_hive():
            self.motion.key('a', True)
            try:
                found = self.wait_for(self.hive_prompt, 15, .05)
            finally:
                self.input.key('a', False)
            if not found:
                return False
        for _ in range(10):
            self.motion.wait(.5)
            if self.confirm_hive():
                return True
            self.motion.move(1.5, 'd')
        return False

    def convert(self):
        self.status('Конвертация', 'Рюкзак')
        self.input.release_all()
        for attempt in range(2):
            if attempt:
                self.reset()
            try:
                return self.convert_at_hive()
            except HiveError as exc:
                self.at_hive = False
                self.check_recovery_hud(exc)
                if attempt:
                    raise ConversionFailed(f'Повтор конвертации не удался. {exc}') from exc
                self.status('Конвертация', f'{exc} Возвращаюсь к улью для повторной попытки.')

    def start_conversion(self, frame):
        self.check_disconnected(frame)
        prompt = self.hive_prompt(frame)
        if prompt == 'make':
            self.motion.press('e')
            self.motion.wait(1)
        elif prompt == 'active':
            self.status('Конвертация', 'Пчёлы уже делают мёд, жду опустошения рюкзака')
        return prompt

    def convert_at_hive(self):
        offset = self.config.ui_offset
        for sample in range(3):
            if sample:
                self.motion.wait(.25)
            frame = self.frame(fresh=True)
            started = self.motion.now()
            prompt = self.start_conversion(frame)
            if prompt == 'empty':
                self.status('Конвертация', 'Рюкзак уже пуст')
                return
            if prompt in ('make', 'active'):
                break
        else:
            raise HiveError('Не вижу подсказку конвертации у улья.')
        deadline = started + self.config.convert_timeout
        progress = ConversionProgress(active_seen=prompt == 'active')
        while self.motion.now() < deadline:
            frame = self.frame(fresh=True)
            self.check_disconnected(frame)
            prompt = self.vision.conversion_prompt(frame, offset)
            pack = self.vision.backpack(frame, self.backpack_region, offset) if prompt == 'active' else None
            if progress.observe(prompt, pack):
                break
            self.motion.wait(.5)
        else:
            raise HiveError('Истекло время конвертации.')
        if self.config.balloon_seconds:
            self.status('Конвертация', 'Шар, заданное время')
            self.motion.wait(self.config.balloon_seconds)
        self.state.increment('convert_seconds', round(self.motion.now()-started, 3))

    def sprinklers(self, field):
        if not field.sprinkler_key or not field.sprinkler_count:
            return
        self.status('Спринклеры', field.name)
        # Natro uses roughly 4.5 tiles between silver/gold/diamond placements.
        moves = [('w', 4.5), ('a', 4.5), ('s', 4.5)]
        applied = []
        for index in range(field.sprinkler_count):
            delay = 200
            for _ in range(3):
                self.motion.key('space', True)
                self.motion.sleep_ms(delay)
                self.motion.press(field.sprinkler_key)
                self.motion.key('space', False)
                self.motion.wait(.5)
                frame = self.frame(fresh=True)
                if self.has('sprinkler/standing', frame, 20):
                    delay = max(100, delay-50)
                elif self.has('sprinkler/thisclose', frame, 20):
                    delay = min(500, delay+50)
                else:
                    break
            else:
                raise DetectionError('Не удалось поставить спринклер')
            if index < field.sprinkler_count-1:
                key, distance = moves[index]
                self.motion.move(distance, key)
                applied.append((key, distance))
        opposite = {'w':'s', 'a':'d', 's':'w'}
        for key, distance in reversed(applied):
            self.motion.move(distance, opposite[key])

    def locate_sprinkler(self):
        return self.vision.sprinkler_position(self.frame(fresh=True), self.config.ui_offset, self.beesmas_active)

    def drift(self, field):
        """Recenter on the Supreme Saturator when enabled for the gathering pattern."""
        if not field.uses_drift_compensation:
            return
        h, w = self.shape[:2]
        up, down, left, right = h//2.14, h//1.88, w//2.14, w//1.88
        position = self.locate_sprinkler()
        if position is None:
            return
        x, y = position
        hmove = 'a' if x < left else 'd' if x > right else None
        vmove = 'w' if y < up else 's' if y > down else None
        if not hmove and not vmove:
            return
        deadline = self.motion.now() + 6
        try:
            for key in (hmove, vmove):
                if key:
                    self.motion.key(key, True)
            while hmove or vmove:
                if (hmove == 'a' and x >= left) or (hmove == 'd' and x <= right):
                    self.motion.key(hmove, False)
                    hmove = None
                if (vmove == 'w' and y >= up) or (vmove == 's' and y <= down):
                    self.motion.key(vmove, False)
                    vmove = None
                if not hmove and not vmove or self.motion.now() >= deadline:
                    break
                self.motion.wait(.02)
                position = self.locate_sprinkler()
                if position is None:
                    # Stop, then give the saturator half a second to reappear.
                    for key in ('w', 'a', 's', 'd'):
                        self.motion.key(key, False)
                    reappear = self.motion.now() + .5
                    while position is None and self.motion.now() < reappear:
                        self.motion.wait(.02)
                        position = self.locate_sprinkler()
                    if position is None:
                        break
                    for key in (hmove, vmove):
                        if key:
                            self.motion.key(key, True)
                x, y = position
        finally:
            for key in ('w', 'a', 's', 'd'):
                self.input.key(key, False)

    def use_hotbar(self):
        now = self.motion.now()
        for item in self.config.hotbar:
            key = item['key']
            if now - self.hotbar_last.get(key, -1e12) >= item['seconds']:
                self.motion.press(key)
                self.hotbar_last[key] = self.motion.now()

    def gather(self, field):
        self.status('Маршрут', field.name)
        self.at_hive = False
        self.motion.run('gtf-' + field.name)
        self.motion.wait(.5)
        self.sprinklers(field)
        if field.rotate:
            self.motion.press('.' if field.rotate > 0 else ',', abs(field.rotate))
        self.finish_beesmas_check()
        self.status('Сбор', field.name)
        start = self.motion.now()
        packs = deque(maxlen=6)
        self.motion.key('lbutton', True)
        try:
            while self.motion.now()-start < field.minutes*60:
                frame = self.frame(fresh=True)
                self.check_disconnected(frame)
                pack = self.vision.backpack(frame, self.backpack_region, self.config.ui_offset)
                if pack is not None:
                    packs.append(pack)
                    if len(packs) >= 3 and sum(packs)/len(packs) >= field.backpack_limit:
                        break
                self.use_hotbar()
                self.motion.run(field.pattern, 'patterns', field)
                self.drift(field)
        finally:
            self.input.release_all()
            self.state.increment('gather_seconds', round(self.motion.now()-start, 3))
        if field.rotate:
            self.motion.press(',' if field.rotate > 0 else '.', abs(field.rotate))
        if field.return_method == 'walk':
            self.status('Возврат', field.name)
            self.motion.run('wf-' + field.name)
            if not self.find_hive_slot():
                self.reset()
            else:
                self.at_hive = True
        else:
            self.reset()
        self.convert()
        self.state.increment('cycles')
        self.rejoined_for_hive = False

    def collect(self, collection):
        if collection.cannon_only and self.config.move_method != 'Cannon':
            return
        for attempt in range(2):
            self.reset()
            self.convert()
            self.status('Предметы', collection.title)
            self.motion.run(collection.route)
            self.motion.wait(.5)
            self.check_disconnected()
            if not self.vision.interaction_key(self.frame(), self.config.ui_offset):
                continue
            self.motion.press('e')
            self.motion.wait(collection.settle)
            self.state.success(collection.name)
            self.status('Собрано', collection.title)
            return
        self.state.failed(collection.name)
        self.status('Не удалось собрать', collection.title + ', повтор через 5 минут')

    def reconnect(self, *, hive_error=None):
        if hive_error is not None:
            # Keep the limit across window changes, pauses and pre-field
            # conversions. Only a completed gathering cycle clears it.
            if not self.config.reconnect or self.rejoined_for_hive:
                raise hive_error
            self.rejoined_for_hive = True
            self.status('Автоперезаход', str(hive_error))
        Reconnector(self).run()

    def run_memory_matches(self):
        for game in self.config.memory_matches:
            task = 'memorymatch-'+game
            if not self.state.due(task, GAMES[game][1]):
                continue
            try:
                MemoryMatch(self, game, self.config.memory_match_ignore).run()
            except (Cancelled, RestartCycle, Disconnected, HiveError, FocusLost):
                raise
            except DetectionError as exc:
                self.state.failed(task)
                raise DetectionError(f'{game} Memory Match: {exc}. Выполнение остановлено, проверь открытую мини-игру.') from exc

    def run(self):
        try:
            from .planters import Planters
            planters = None
            index = 0
            while not self.control.stopped.is_set():
                try:
                    if self.motion is None:
                        self.connect()
                    if planters is None:
                        planters = Planters(self)
                    for name in self.config.collections:
                        task = COLLECTIONS[name]
                        if self.state.due(name, task.seconds):
                            self.collect(task)
                    self.run_memory_matches()
                    planters.tick()
                    self.reset()
                    self.convert()
                    self.gather(self.config.fields[index % len(self.config.fields)])
                    index += 1
                except RestartCycle:
                    self.status('Возобновление', 'Повтор цикла от улья')
                except (ResetFailed, ConversionFailed) as exc:
                    self.reconnect(hive_error=exc)
                except Disconnected as exc:
                    self.status('Отключение', str(exc))
                    self.reconnect()
                except PlatformError:
                    # Losing focus to another application must still stop input.
                    if not self.config.reconnect or not self.window_closed():
                        raise
                    self.status('Отключение', 'Окно Sober закрылось')
                    self.reconnect()
        except Cancelled:
            self.status('Остановлено')
        except Exception as exc:
            self.report_failure(exc)
            raise
        finally:
            try:
                self.close_session()
            finally:
                self.state.save()
