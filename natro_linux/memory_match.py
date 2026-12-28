"""Memory Match strategy and native game controller derived from Natro."""
from __future__ import annotations
import numpy as np
from .vision import DetectionError, find_text


GAMES = {
    'Normal': ('gtc-normalmm', 7200, 16),
    'Mega': ('gtc-megamm', 14400, 16),
    'Night': ('gtc-nightmm', 28800, 16),
    'Extreme': ('gtc-extrememm', 28800, 20),
    'Winter': ('gtc-wintermm', 14400, 20),
}


def identical(left, right, tolerance=10):
    return left.shape == right.shape and bool(np.all(np.abs(left[:, :, :3].astype(np.int16)-right[:, :, :3].astype(np.int16)) <= tolerance))


def card_content(patch):
    if patch.shape != (50, 50, 4):
        return False
    rgb = patch[:, :, :3].astype(np.int16)
    background = np.median(rgb, axis=(0, 1))
    # Closed cards and empty matched slots are flat fills. A hover tint alone
    # must not be recorded as an item, nor should an animation mid-flip.
    return np.mean(np.max(np.abs(rgb-background), axis=2) > 25) >= .04


def cleared_card(patch):
    if patch.shape != (50, 50, 4) or card_content(patch):
        return False
    r, g, b = np.median(patch[:, :, :3], axis=(0, 1))
    return r > 200 and g > 165 and b < 140 and g-b > 60


def grid_card_count(frame, columns):
    """Count closed cards with yellow gaps on both axes of the click grid."""
    h, w = frame.shape[:2]
    left, top = w//2 - columns*40, h//2 - 160
    if left < 0 or top < 0:
        return 0
    grid = frame[top:top+320, left:left+columns*80, :3].reshape(4, 80, columns, 80, 3)

    def filled(samples, rgb):
        close = np.abs(samples.astype(np.int16) - rgb) <= 22
        return close.all(axis=-1).mean(axis=(1, 3)) >= .8

    # A closed card is 64 pixels across in an 80-pixel cell. Sample
    # inside it and along the seams to reject solid fills and other widths.
    backs = filled(grid[:, 20:61:10, :, 20:61:10], (177, 128, 62))
    above = filled(grid[:, :4, :, 20:61:10], (235, 200, 76))
    beside = filled(grid[:, 20:61:10, :, :4], (235, 200, 76))
    return np.count_nonzero(backs & above & beside)


class Memory:
    def __init__(self, size, ignored=None):
        self.size = size
        self.images = {}
        self.matched = set()
        self.ignored = set(ignored or ())

    def known_pair(self, include_ignored=False, exclude=()):
        for i in sorted(self.images):
            if i in exclude or i in self.matched or (i in self.ignored and not include_ignored):
                continue
            for j in sorted(self.images):
                if j in exclude or j <= i or j in self.matched or (j in self.ignored and not include_ignored):
                    continue
                if identical(self.images[i], self.images[j]):
                    return (i, j)
        return None

    def partner(self, index, include_ignored=False):
        if index not in self.images:
            return None
        for other, image in self.images.items():
            if other != index and other not in self.matched and (include_ignored or other not in self.ignored) and identical(self.images[index], image):
                return other
        return None

    def unknown(self, exclude=()):
        return next((i for i in range(self.size) if i not in self.images and i not in self.matched and i not in exclude), None)


class MemoryMatch:
    def __init__(self, engine, game, ignored_items=()):
        if game not in GAMES:
            raise ValueError('Unknown Memory Match game')
        self.engine, self.game = engine, game
        self.task = 'memorymatch-' + game
        self.ignored_items = ignored_items
        self.tiles = GAMES[game][2]
        self.offset = 40 if self.tiles == 20 else 0
        self.memory = Memory(self.tiles)

    def title(self, frame):
        """Recognize the expected board even if the title is clipped or restyled."""
        h, w = frame.shape[:2]
        if h < 400 or w < 500 + 2*self.offset:
            return False
        # Sober can render a different font. The two title templates also
        # share the same lettering, so prefer a clear grid over either title.
        columns = self.tiles // 4
        # Expect at least half the unpaired cards to have visible backs.
        remaining = self.tiles - len(self.memory.matched)
        if grid_card_count(frame, columns) >= max(1, remaining // 2):
            return True
        other_columns = 4 if columns == 5 else 5
        if grid_card_count(frame, other_columns) >= 2 * other_columns:
            return False
        e = self.engine
        name = 'memorymatch/mmtitlewide' if self.tiles == 20 else 'memorymatch/mmtitle'
        x, y = w//2-250-self.offset, max(0, h//2-210)
        width = 500+2*self.offset
        region = (x, y, width, 50)
        if e.vision.has(frame, name, 8, region):
            return True
        if find_text(frame[y:y+50, x:x+width], e.vision.templates.get(name), .97) is None:
            return False
        # Validate the yellow board below the glyphs, including its width.
        for px in (w//2-150-self.offset, w//2+150+self.offset):
            patch = frame[h//2+185:h//2+195, px-5:px+5, :3].astype(np.int16)
            if patch.shape != (10, 10, 3):
                return False
            r, g, b = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
            if np.mean((r > 170) & (g > 130) & (b < 150) & (r > g) & (g-b > 50)) < .9:
                return False
        return True

    def coordinates(self, index, frame):
        h, w = frame.shape[:2]
        return w//2-120+80*(index//4)-self.offset, h//2-120+80*(index%4)

    def last_chance(self, frame):
        h, w = frame.shape[:2]
        return self.engine.vision.has(frame, 'memorymatch/chances1', 10, (w//2-275-self.offset, h//2-146, 100, 100))

    def reveal(self, index, partner=None):
        """Return True for a read item, None for unread, False for closed board."""
        e = self.engine
        frame = e.frame(fresh=True)
        if not self.title(frame):
            e.motion.wait(.2)
            frame = e.frame(fresh=True)
            if not self.title(frame):
                return False
        x, y = self.coordinates(index, frame)
        before = frame[y-25:y+25, x-25:x+25].copy()
        e.status('Memory Match', f'{self.game}: карточка {index+1}/{self.tiles}')
        e.move_pointer(x, y)
        e.motion.wait(.4)
        e.motion.key('lbutton', True)
        try:
            e.motion.wait(.1)
        finally:
            e.input.key('lbutton', False)
        e.move_pointer(frame.shape[1]//2, frame.shape[0]//2-190)
        e.motion.wait(.5)
        deadline = e.motion.now()+3
        previous = None
        while e.motion.now() < deadline:
            frame = e.frame(fresh=True)
            if not self.title(frame):
                e.motion.wait(.2)
                if not self.title(e.frame(fresh=True)):
                    return False
                continue
            patch = frame[y-25:y+25, x-25:x+25].copy()
            if card_content(patch) and not identical(patch, before):
                if previous is None or not identical(patch, previous):
                    previous = patch
                    e.motion.wait(.15)
                    continue
                self.memory.images[index] = patch
                for item in self.ignored_items:
                    for variant in (1, 2):
                        name = f'memorymatch/mm{item.lower()}{variant}'
                        if name in e.vision.templates.index and e.vision.has(self.memory.images[index], name, 10):
                            self.memory.ignored.add(index)
                return True
            # Matching items may disappear before the next screenshot. Require
            # both selected cards to become empty slots while the board remains.
            if partner in self.memory.images and cleared_card(patch) and not cleared_card(before):
                px, py = self.coordinates(partner, frame)
                if cleared_card(frame[py-25:py+25, px-25:px+25]):
                    self.memory.images[index] = self.memory.images[partner].copy()
                    return True
            previous = None
            e.motion.wait(.05)
        e.status('Memory Match', f'{self.game}: карточка {index+1} не прочитана, продолжаю')
        return None

    def play_board(self):
        e = self.engine
        unread = set()
        attempts = [0]*self.tiles
        # Unread cards do not necessarily consume a game chance. Allow extra
        # selections, while retaining a bound for a completely unresponsive UI.
        for _ in range(self.tiles*2):
            frame = e.frame(fresh=True)
            if not self.title(frame):
                return
            last = self.last_chance(frame)
            pair = self.memory.known_pair(last, exclude=unread)
            first = pair[0] if pair else self.memory.unknown(exclude=unread)
            if first is None:
                # Only ignored or unmatched known cards remain.
                pair = self.memory.known_pair(True, exclude=unread)
                if pair is None:
                    remaining = set(range(self.tiles))-self.memory.matched
                    if not remaining:
                        break
                    first = min(remaining, key=lambda i: (attempts[i], i))
                    unread.discard(first)
                else:
                    first = pair[0]
            attempts[first] += 1
            first_read = self.reveal(first)
            if first_read is False:
                return
            if first_read is None:
                unread.add(first)
            else:
                unread.discard(first)
            second = (pair[1] if pair else self.memory.partner(first, last)) if first_read else None
            if second is None:
                second = self.memory.unknown(unread | {first})
            if second is None:
                remaining = set(range(self.tiles))-self.memory.matched-{first}
                second = min(remaining, key=lambda i: (attempts[i], i)) if remaining else None
            if second is None:
                break
            attempts[second] += 1
            second_read = self.reveal(second, partner=first if first_read else None)
            if second_read is False:
                return
            if second_read is None:
                unread.add(second)
            else:
                unread.discard(second)
            if first_read and second_read and identical(self.memory.images[first], self.memory.images[second]):
                self.memory.matched.update((first, second))
            e.motion.wait(1)
            if (last and first_read and second_read) or len(self.memory.matched) == self.tiles:
                break
        if not e.wait_for(lambda f: not self.title(f), 15, .25):
            raise DetectionError('Memory Match не завершился после повторных попыток. Проверь, реагирует ли игра на нажатия.')

    def board_open(self, frame):
        self.engine.check_disconnected(frame)
        return self.title(frame)

    def machine_prompt(self, frame):
        e = self.engine
        if self.board_open(frame):
            return 'board'
        # The 50x4 fill alone also matches the Honey and Pollen bars. Check
        # the key's lower left corner, as upstream does, below those bars.
        region = (frame.shape[1]//2-200, e.config.ui_offset+36, 150, 70)
        if (e.vision.has(frame, 'legacy/e_button', 15, region)
                and e.vision.has(frame, 'general/e_button', 15, region)):
            return 'button'
        return False

    def defer(self, reason):
        self.engine.state.failed(self.task)
        self.engine.status('Memory Match', f'Пропускаю {self.game}. {reason}. Повтор через 5 минут.')
        return False

    def activate(self, prompt):
        e = self.engine
        if not prompt:
            return self.defer('Кнопка E не появилась')
        if prompt == 'button':
            e.motion.press('e')
            e.motion.wait(1.5)
        return True

    def board_timeout(self, frame):
        # E can belong to a different interaction. Only resume on a
        # recognizable game screen with no visible cards of either size.
        e = self.engine
        if (e.vision.hud_offset(frame) != e.config.ui_offset
                or grid_card_count(frame, 4) or grid_card_count(frame, 5)):
            raise DetectionError('Окно Memory Match не распознано')
        return self.defer('Окно Memory Match не открылось')

    def solve(self):
        e = self.engine
        if not e.wait_for(self.board_open, 5):
            return self.board_timeout(e.cached_frame)
        self.play_board()
        return True

    def can_travel(self):
        e = self.engine
        return self.game != 'Night' or e.vision.confirm_night(e.frame(fresh=True))

    def run(self):
        e = self.engine
        route, _, _ = GAMES[self.game]
        if not self.can_travel():
            return
        e.reset()
        e.convert()
        # Night can end during respawn or conversion, before the moon jumps.
        if not self.can_travel():
            e.status('Memory Match', 'Ночь у улья не подтверждена. Пропускаю Night.')
            return
        e.status('Memory Match', self.game)
        e.at_hive = False
        e.motion.run(route)
        prompt = e.wait_for(self.machine_prompt, 5)
        if not self.activate(prompt) or not self.solve():
            return
        e.state.success(self.task)
        e.state.increment('memory_matches')
