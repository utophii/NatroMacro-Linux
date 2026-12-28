"""Reopen Sober after a disconnect and claim a hive before resuming routes."""
from os import fstat
from pathlib import Path
from subprocess import DEVNULL, Popen
from threading import Thread
from time import monotonic

from .config import PUBLIC_SERVER, SERVER_ATTEMPTS, SOBER_APP_ID, validate_server_url
from .motion import Cancelled, RestartCycle
from .platform import FocusLost, PlatformError
from .vision import DetectionError


class Disconnected(DetectionError):
    pass


class JoinFailed(DetectionError):
    pass


class SoberLog:
    """Follow new network events from this session only, when the log is available."""
    DISCONNECT = b'[FLog::Network] Client has been disconnected with reason:'
    IDLE = b'[DFLog::NetworkClient] Client:Disconnect setting replicator disconnect reason to 278'
    JOIN = b'[FLog::Output] ! Joining game '

    def __init__(self, path=None):
        self.path = path or Path.home() / '.var/app' / SOBER_APP_ID / 'data/sober/sober_logs/latest.log'
        try:
            info = self.path.stat()
            self.identity = info.st_dev, info.st_ino
            self.position = info.st_size
        except OSError:
            self.identity = None

    def disconnected(self):
        if self.identity is None:
            return False
        try:
            with self.path.open('rb') as stream:
                info = fstat(stream.fileno())
                if self.identity != (info.st_dev, info.st_ino) or info.st_size < self.position:
                    self.identity = None
                    return False
                if info.st_size == self.position:
                    return False
                stream.seek(max(self.position, info.st_size-65536))
                data = stream.read(65536)
                # Retain an incomplete last line for the next poll.
                end = data.rfind(b'\n') + 1
                self.position = stream.tell() - len(data) + end
                data = data[:end]
        except OSError:
            return False
        current = data.rpartition(self.JOIN)[2]
        return self.DISCONNECT in current or any(line.endswith(self.IDLE) for line in current.splitlines())


def server_attempts(url):
    target = validate_server_url(url)
    servers = [PUBLIC_SERVER] if target == PUBLIC_SERVER else [target, PUBLIC_SERVER]
    for server in servers:
        for attempt in range(1, SERVER_ATTEMPTS+1):
            yield server, attempt


class GameLoad:
    """Wait for a stable, unobstructed BSS HUD before enabling input."""
    def __init__(self, vision):
        self.vision = vision
        self.ready_since = None
        self.layout = None

    def observe(self, frame, now):
        if self.vision.disconnected(frame):
            raise Disconnected('Roblox потерял соединение')
        offset = self.vision.hud_offset(frame)
        if offset is None or self.vision.has(frame, 'reconnect/loading'):
            self.ready_since = None
            return None
        layout = (frame.shape, offset)
        if self.ready_since is None or self.layout != layout:
            self.ready_since, self.layout = now, layout
        return offset if now-self.ready_since >= 2 else None


# slotMove and the 9.2 tile spacing from NatroMacro's nm_claimHiveSlot.
SPAWN_ROUTES = {
    1: ((4, 'd'), (20, 'dw')),
    2: ((13, 'wd'), (6, 'w')),
    3: ((20, 'w'), (4, 's')),
    4: ((13, 'aw'), (6, 'w')),
    5: ((4, 'a'), (20, 'aw')),
    6: ((12, 'aw'), (13, 'a'), (10, 'aw')),
}


def hive_order(preferred):
    # Check the preferred slot first, then the nearer end of the row.
    left = list(range(preferred+1, 7))
    right = list(range(preferred-1, 0, -1))
    return [preferred] + (right + left if preferred <= 3 else left + right)


def visit_hives(motion, preferred):
    current = preferred
    for distance, keys in SPAWN_ROUTES[preferred]:
        motion.move(distance, *keys)
    for slot in hive_order(preferred):
        if slot != current:
            motion.move(9.2*abs(slot-current), 'a' if slot > current else 'd')
            current = slot
        motion.wait(.5)
        yield slot


def claim_hive(engine):
    motion = engine.motion
    preferred = engine.config.hive_slot
    offset = engine.config.ui_offset
    engine.status('Улей', f'Поиск свободного улья, сначала №{preferred}')

    def available(frame):
        return engine.vision.claim_hive(frame, offset)

    def owned(frame):
        return not available(frame) and engine.hive_prompt(frame)

    for slot in visit_hives(motion, preferred):
        if not engine.wait_for(available, 1, .2):
            continue
        motion.press('e')
        if not engine.wait_for(owned, 10, .25):
            raise JoinFailed('Не удалось подтвердить занятие улья')
        # Only the current Motion instance uses the actual slot. The next
        # connection starts with the user's original preference again.
        motion.vars['hiveslot'] = slot
        engine.at_hive = True
        engine.status('Улей', f'Занят улей №{slot} до конца сеанса')
        return
    raise JoinFailed('Не найден свободный улей')


class Reconnector:
    def __init__(self, engine):
        self.engine = engine
        self.control = engine.control
        self.niri = engine.niri

    def wait(self, seconds=0):
        if self.control.stopped.wait(seconds):
            raise Cancelled()
        paused = self.control.paused.is_set()
        while self.control.paused.is_set():
            if self.control.stopped.wait(.1):
                raise Cancelled()
        return paused

    def window(self):
        windows = self.niri.windows(self.engine.config.app_id)
        if len(windows) > 1:
            raise PlatformError('Автоперезаход требует одного окна Sober.')
        return windows[0]['id'] if windows else None

    def close_previous(self):
        self.wait()
        previous = self.window()
        if previous is None:
            return
        if previous != self.engine.window_id:
            raise PlatformError('Окно Sober сменилось. Автоперезаход остановлен.')
        try:
            self.niri.require_focus(previous)
            if self.control.stopped.is_set():
                raise Cancelled()
            self.niri.action('close-window', '--id', previous)
        except PlatformError:
            # Sober can finish exiting between the window query and close.
            if self.window() is not None:
                raise
            return
        deadline = monotonic()+15
        while self.window() == previous:
            if monotonic() >= deadline:
                raise PlatformError('Sober не закрыл окно. Проверь диалог выхода.')
            self.wait(.25)

    def load(self, uri):
        e = self.engine
        e.window_id = None
        if self.window() is not None:
            raise PlatformError('Появилось другое окно Sober. Автоперезаход остановлен.')
        self.wait()
        # Mirrors the Flatpak desktop entry. Never include a private link in
        # status messages, exceptions or the diagnostic report.
        try:
            process = Popen(['flatpak', 'run', SOBER_APP_ID, '--', uri],
                            stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, start_new_session=True)
        except OSError as exc:
            raise PlatformError('Не удалось запустить Sober через Flatpak.') from exc
        # Flatpak may stay attached until Sober exits, well past this attempt.
        Thread(target=process.wait, name='natro-sober', daemon=True).start()
        deadline = monotonic()+120
        loading = GameLoad(e.vision)
        while monotonic() < deadline:
            if self.wait(.5):
                deadline = monotonic()+120
                loading = GameLoad(e.vision)
            window_id = self.window()
            if window_id is None:
                if e.window_id is not None or process.poll() not in (0, None):
                    raise Disconnected('Sober закрылся при запуске')
                continue
            if e.window_id is None:
                e.attach_window(window_id)
            elif window_id != e.window_id:
                raise PlatformError('Во время загрузки сменилось окно Sober.')
            if e.session_log is not None and e.session_log.disconnected():
                raise Disconnected('Roblox потерял соединение при загрузке')
            try:
                frame = e.capture.frame()
            except FocusLost:
                raise
            except PlatformError:
                # Niri may not yet have geometry for a newly mapped window.
                loading = GameLoad(e.vision)
                continue
            e.cached_frame, e.frame_time = frame, monotonic()
            offset = loading.observe(frame, e.frame_time)
            if offset is not None:
                if self.control.paused.is_set():
                    continue
                if self.control.stopped.is_set():
                    raise Cancelled()
                e.start_session(frame, offset)
                return
        raise JoinFailed('За 120 секунд не дождался загрузки Bee Swarm Simulator')

    def run(self):
        e = self.engine
        if not e.config.reconnect:
            raise Disconnected('Автоперезаход выключен')
        for uri, attempt in server_attempts(e.config.server_url):
            e.close_session()
            self.wait()
            target = 'Публичный сервер' if uri == PUBLIC_SERVER else 'VIP-сервер'
            e.status('Автоперезаход', f'{target}, попытка {attempt}/{SERVER_ATTEMPTS}')
            self.close_previous()
            # Give Sober time to finish shutting down before invoking its URI handler.
            self.wait(5)
            try:
                self.load(uri)
                claim_hive(e)
            except (Disconnected, JoinFailed) as exc:
                e.status('Автоперезаход', str(exc))
            except RestartCycle:
                e.status('Автоперезаход', 'Пауза прервала поиск улья, повторяю вход')
            except PlatformError:
                if not e.window_closed():
                    raise
                e.status('Автоперезаход', 'Sober закрылся во время входа')
            else:
                e.status('Возобновление', 'Вход подтверждён, повтор цикла от улья')
                return
        raise Disconnected('Не удалось вернуться в игру. Проверь Sober и журнал автоперезахода.')
