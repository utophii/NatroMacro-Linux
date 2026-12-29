from __future__ import annotations
from dataclasses import dataclass
from functools import lru_cache
import json
import ctypes
from pathlib import Path
import numpy as np
from PySide6.QtGui import QImage
from .config import DATA
from .motion import Buffs


class DetectionError(RuntimeError):
    pass


def rgba(image: QImage):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()*4].reshape(image.height(), image.width(), 4).copy()


@dataclass(frozen=True)
class Match:
    x: int
    y: int
    width: int
    height: int


class Templates:
    def __init__(self):
        self.index = json.loads((DATA / 'images.json').read_text())

    @lru_cache(maxsize=1024)
    def get(self, name):
        item = self.index[name.lower()]
        if 'color' in item:
            color = item['color']
            return np.full((item['height'], item['width'], 4), [(color >> 16) & 255, (color >> 8) & 255, color & 255, (color >> 24) & 255], dtype=np.uint8)
        image = QImage(str(DATA / item['file']))
        if image.isNull():
            raise ValueError(f'Cannot load template {name}')
        return rgba(image)

    def group(self, prefix):
        return [k for k in self.index if k.startswith(prefix)]


@lru_cache(maxsize=1)
def native_matcher():
    path = Path(__file__).parent / 'bin/libnatrovision.so'
    if not path.exists():
        return None
    lib = ctypes.CDLL(str(path))
    u8 = ctypes.POINTER(ctypes.c_uint8)
    lib.natro_find.argtypes = [u8, ctypes.c_int, ctypes.c_int, u8, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    lib.natro_find.restype = ctypes.c_int
    return lib


def find_all(frame, template, tolerance=0, limit=1):
    """Masked per-channel matching including the last valid row and column.

    Transparent template pixels are ignored. Constant images use a summed
    area table. General images use anchor rejection before full comparison.
    """
    if frame.ndim != 3 or template.ndim != 3 or frame.shape[2] != 4 or template.shape[2] != 4:
        raise ValueError('Expected RGBA images')
    if not 0 <= tolerance <= 255 or not 1 <= limit <= 100000:
        raise ValueError('Invalid matching parameters')
    h, w = template.shape[:2]
    height, width = frame.shape[:2]
    if not h or not w or h > height or w > width:
        return []
    library = native_matcher()
    if library is not None:
        src = np.ascontiguousarray(frame, dtype=np.uint8)
        tmpl = np.ascontiguousarray(template, dtype=np.uint8)
        positions = np.empty((limit, 2), dtype=np.int32)
        u8 = ctypes.POINTER(ctypes.c_uint8)
        count = library.natro_find(src.ctypes.data_as(u8), width, height, tmpl.ctypes.data_as(u8), w, h, tolerance, limit, positions.ctypes.data_as(ctypes.POINTER(ctypes.c_int)))
        if count < 0:
            raise MemoryError('Native template matcher allocation failed')
        return [Match(int(x), int(y), w, h) for x, y in positions[:count]]
    mask = template[:, :, 3] > 0
    yy, xx = np.nonzero(mask)
    if not len(yy):
        return []
    values = template[yy, xx, :3].astype(np.int16)
    src = frame[:, :, :3]
    oh, ow = height - h + 1, width - w + 1
    if np.all(mask) and np.all(values == values[0]):
        good = np.all(np.abs(src.astype(np.int16) - values[0]) <= tolerance, axis=2)
        integral = np.pad(good.astype(np.int32), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        counts = integral[h:, w:] - integral[:-h, w:] - integral[h:, :-w] + integral[:-h, :-w]
        ys, xs = np.nonzero(counts == h * w)
        return [Match(int(x), int(y), w, h) for y, x in zip(ys[:limit], xs[:limit])]
    candidates = np.ones((oh, ow), dtype=bool)
    for index in np.unique(np.linspace(0, len(yy) - 1, min(12, len(yy)), dtype=int)):
        y, x = yy[index], xx[index]
        candidates &= np.all(np.abs(src[y:y+oh, x:x+ow].astype(np.int16) - values[index]) <= tolerance, axis=2)
        if not candidates.any():
            return []
    ys, xs = np.nonzero(candidates)
    result = []
    for offset in range(0, len(ys), 64):
        cy, cx = ys[offset:offset+64], xs[offset:offset+64]
        sample = src[cy[:, None] + yy, cx[:, None] + xx].astype(np.int16)
        ok = np.all(np.abs(sample - values) <= tolerance, axis=(1, 2))
        for y, x in zip(cy[ok], cx[ok]):
            result.append(Match(int(x), int(y), w, h))
            if len(result) >= limit:
                return result
    return result


def find_text(frame, template, threshold=.94):
    matches = find_text_candidates(frame, template, threshold)
    return matches[0] if matches else None


def find_text_candidates(frame, template, threshold=.94, limit=1):
    """Match dark glyphs with one-pixel edge tolerance for Sober font rendering.

    Both glyph coverage and background separation are required, so a solid
    dark rectangle cannot satisfy the transparent parts of a text template.
    Call on a bounded text region, not an entire game frame.
    """
    src = frame[:, :, :3].max(axis=2) < 100
    mask = (template[:, :, 3] > 0) & (template[:, :, :3].max(axis=2) < 100)
    h, w = mask.shape
    oh, ow = src.shape[0]-h+1, src.shape[1]-w+1
    ink = int(mask.sum())
    if oh <= 0 or ow <= 0 or not ink:
        return []

    def dilate(a):
        padded = np.pad(a, 1)
        return np.logical_or.reduce([padded[y:y+a.shape[0], x:x+a.shape[1]]
                                     for y in range(3) for x in range(3)])

    def overlaps(stencil, pixels):
        result = np.zeros((oh, ow), dtype=np.int32)
        for y, x in zip(*np.nonzero(stencil)):
            result += pixels[y:y+oh, x:x+ow]
        return result

    coverage = overlaps(mask, dilate(src)) / ink
    integral = np.pad(src.astype(np.int32), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    counts = integral[h:, w:]-integral[:-h, w:]-integral[h:, :-w]+integral[:-h, :-w]
    precision = overlaps(dilate(mask), src) / np.maximum(1, counts)
    scores = 2*coverage*precision / np.maximum(1e-9, coverage+precision)
    scores[(counts < ink*.6) | (counts > ink*1.8)] = 0
    results = []
    for _ in range(limit):
        y, x = np.unravel_index(scores.argmax(), scores.shape)
        score = float(scores[y, x])
        if score < threshold:
            break
        results.append((Match(int(x), int(y), w, h), score))
        # Collapse nearby alignments of the same word, retaining other rows.
        rx, ry = max(1, w//2), max(1, h//2)
        scores[max(0, y-ry):y+ry+1, max(0, x-rx):x+rx+1] = -1
    return results


# Gdip_ImageSearch SearchDirection, see upstream lib/Gdip_ImageSearch.ahk.
DIRECTION_ORDER = {
    1: lambda m: (m.y, m.x),    # top, left to right, then down
    2: lambda m: (-m.y, m.x),   # bottom, left to right, then up
    3: lambda m: (-m.y, -m.x),  # bottom, right to left, then up
    4: lambda m: (m.y, -m.x),   # top, right to left, then down
    5: lambda m: (m.x, m.y),    # left, top to bottom, then right
    6: lambda m: (m.x, -m.y),   # left, bottom to top, then right
    7: lambda m: (-m.x, -m.y),  # right, bottom to top, then left
    8: lambda m: (-m.x, m.y),   # right, top to bottom, then left
}


# Sober at 2560x1440 renders wider stack labels than the upstream digit
# templates. Each key counts the exact RGB(243, 243, 243) strokes per row
# of a complete multiplier, including the x. These come from live buff labels.
SOBER_HASTE_ROWS = {
    (0, 2, 1, 2, 2, 3, 2, 2, 3, 2, 3, 9): 2,
    (0, 4, 0, 2, 2, 4, 2, 2, 3, 3, 5, 2): 3,
    (1, 1, 2, 3, 3, 4, 2, 3, 10, 2, 2, 3): 4,
    (6, 1, 1, 2, 6, 3, 2, 2, 3, 2, 4, 2): 5,
    (0, 1, 1, 1, 2, 4, 5, 3, 4, 3, 5, 2): 6,
    (7, 1, 1, 2, 1, 3, 2, 2, 3, 2, 2, 3): 7,
    (0, 4, 0, 1, 5, 7, 3, 3, 4, 3, 5, 2): 8,
    (0, 4, 2, 3, 3, 5, 3, 2, 3, 2, 2, 2): 9,
    (0, 6, 2, 4, 4, 5, 4, 4, 5, 3, 7, 3): 10,
}


# The Pollen bar has no coloured fill at zero. These are white pixel counts
# per column of the leading "0/" at the three text sizes seen in Sober.
SOBER_ZERO_POLLEN_COLUMNS = {
    (0, 0, 0, 7, 11, 6, 4, 4, 6, 11, 9, 1, 0, 2, 7, 6, 7, 4, 0, 0),
    (0, 0, 0, 7, 9, 8, 4, 4, 4, 6, 11, 7, 0, 0, 4, 6, 7, 7, 3, 0),
    (0, 0, 0, 6, 10, 12, 6, 4, 4, 4, 12, 10, 4, 0, 1, 5, 7, 7, 7, 4),
}


class Vision:
    def __init__(self, templates=None):
        self.templates = templates or Templates()

    def find(self, frame, name, tolerance=8, region=None, limit=1, direction=1):
        """Find template matches in the order of Gdip_ImageSearch's SearchDirection.

        1 is the native row-major scan. Other directions collect every match
        and order them, because callers such as buff detection derive icon size
        from which of several overlapping matches comes first.
        """
        if direction not in DIRECTION_ORDER:
            raise ValueError('Invalid search direction')
        x = y = 0
        if region:
            x, y, w, h = map(int, region)
            if x < 0 or y < 0 or w <= 0 or h <= 0 or x+w > frame.shape[1] or y+h > frame.shape[0]:
                return []
            frame = frame[y:y+h, x:x+w]
        template = self.templates.get(name)
        if direction == 1:
            matches = find_all(frame, template, tolerance, limit)
        else:
            positions = (frame.shape[0]-template.shape[0]+1) * (frame.shape[1]-template.shape[1]+1)
            matches = find_all(frame, template, tolerance, max(1, min(100000, positions)))
            matches = sorted(matches, key=DIRECTION_ORDER[direction])[:limit]
        return [Match(m.x+x, m.y+y, m.width, m.height) for m in matches]

    def has(self, frame, name, tolerance=8, region=None):
        return bool(self.find(frame, name, tolerance, region))

    def disconnected(self, frame):
        # The upstream bitmap is a two-tone button edge. Only the centre
        # dialog may trigger a restart, never a similar edge in a sidebar.
        height, width = frame.shape[:2]
        x, y = max(0, width//2-200), max(0, height//2-140)
        if self.has(frame, 'general/disconnected', 15, (x, y, min(width, 400), min(height, 280))):
            return True
        # A pointer can split the top edge of the 36px-high Reconnect button.
        # Require its full inverted lower edge and a surviving half of the top
        # edge in the lower right of the dialog.
        button = frame[height//2+50:height//2+125, width//2:width//2+190]
        edge = self.templates.get('general/disconnected')
        return bool(find_all(button[36:], edge[::-1], 15)
                    and find_all(button[:-36], edge[:, :edge.shape[1]//2], 15))

    def confirm_night(self, frame):
        # nm_confirmNight looks for the exact ground colour below the centre.
        # A tolerance of even one admits shaded snow in daytime hive frames.
        h, w = frame.shape[:2]
        margin = min(300, w//4)
        top = h//2 + 50
        region = (margin, top, w-2*margin, h-top)
        return any(self.has(frame, name, 0, region)
                   for name in self.templates.group('night/confirm_night/'))

    def interaction_key(self, frame, offset):
        # The pale 50x4 fill also matches the Honey and Pollen counters. Look
        # below them and require the lower left corner of the key as well.
        region = (frame.shape[1]//2-200, offset+36, 150, 70)
        return (self.has(frame, 'legacy/e_button', 15, region)
                and self.has(frame, 'general/e_button', 15, region))

    def _prompt_text(self, frame, offset, lettering):
        middle = frame.shape[1]//2
        region = (middle-110, offset+36, 280, 70)
        for m in self.find(frame, lettering, 8, region, limit=8):
            # The transparent spaces between strokes also match solid white.
            area = frame[m.y:m.y+m.height, m.x:m.x+m.width, :3]
            if (area.min(2) >= 235).mean() < .75:
                return True
        return False

    def claim_hive(self, frame, offset):
        return (self.interaction_key(frame, offset)
                and self._prompt_text(frame, offset, 'reconnect/claimhive'))

    def conversion_prompt(self, frame, offset, *, require_hive=False):
        if self.empty_hive(frame, offset):
            return 'empty'
        if not self.interaction_key(frame, offset):
            return None
        if self._prompt_text(frame, offset, 'convert/makehoney'):
            return 'make'
        # A red E prompt suffices to track an ongoing conversion. To establish
        # ownership before pressing E, also verify the Stop Making Honey text.
        middle = frame.shape[1]//2
        panel = frame[offset+36:offset+102, middle-110:middle+170, :3].astype(np.int16)
        red = panel[:, :, 0] - panel[:, :, 1:].max(2) > 60
        if red.mean() > .5 and (not require_hive or self._stop_making_honey(panel)):
            return 'active'
        return None

    @staticmethod
    def _stop_making_honey(panel):
        # Sober leaves 12 pixels between these words and at most 6 between
        # letters. Check the widths and letter counts of all three words.
        columns = np.flatnonzero((panel.min(2) >= 235).sum(0) >= 2)
        words = np.split(columns, np.flatnonzero(np.diff(columns) > 8) + 1)
        expected = ((57, 4), (91, 6), (80, 5))
        return len(words) == 3 and all(
            abs(word[-1] - word[0] + 1 - width) <= 3
            and np.count_nonzero(np.diff(word) > 1) + 1 == letters
            for word, (width, letters) in zip(words, expected))

    def sprinkler_position(self, frame, offset, beesmas_active):
        """Port of nm_LocateSprinkler. Returns the saturator's top-left corner or None."""
        h, w = frame.shape[:2]
        # Buff icons above this line can match the saturator.
        top = offset + 75
        if top >= h:
            return None
        region = (0, top, w, h-top)
        matches = self.find(frame, 'fdc/saturator', 50, region, limit=100000)
        if beesmas_active:
            matches.extend(self.find(frame, 'fdc/saturatorws', 50, region, limit=100000))
        if not matches:
            return None
        # Approximate upstream's centre-out pinwheel across all active templates.
        cx, cy = w/2, top + (h-top)/2
        match = min(matches, key=lambda m: (m.x-cx)**2 + (m.y-cy)**2)
        return match.x, match.y

    def dialog_match(self, frame, name):
        """Select the same dialog or button as upstream when several match."""
        h, w = frame.shape[:2]
        if name == 'dialog':
            region = (w//2-50, 2*h//3, 100, h//3)
            matches = self.find(frame, 'general/dialog', 10, region, direction=3)
        elif name == 'closegui':
            matches = self.find(frame, 'general/closegui', 5)
        else:
            # Scan the bottom row first, from the left for Yes and the right for No.
            region = (w//2-250, h//2-52, 500, 150)
            direction = {'yes': 2, 'no': 3}[name]
            matches = self.find(frame, 'general/'+name, 5, region, direction=direction)
        return matches[0] if matches else None

    def hud_offset(self, frame):
        # Port of GetYOffset in lib/Roblox.ahk, including the fill rejection.
        h, w = frame.shape[:2]
        region = (w//2, 0, min(60, w-w//2), min(200, h))
        for match in self.find(frame, 'offset/toppollen', 20, region, limit=20):
            patch = frame[match.y:match.y+match.height, match.x:match.x+match.width]
            if not self.has(patch, 'offset/toppollenfill', 20) and self.hud_panels(frame, match.y-14):
                return match.y-14
        # Sober can rasterize the same font at a fractional pixel position.
        x, y, width, height = region
        candidates = find_text_candidates(frame[y:y+height, x:x+width],
                                          self.templates.get('offset/toppollen'), .96, limit=8)
        for match, _ in candidates:
            offset = match.y+y-14
            if self.hud_panels(frame, offset):
                return offset
        return None

    @staticmethod
    def hud_panels(frame, offset):
        """Verify the paired Honey/Pollen panels independently of open menus.

        General menu templates identify the selected tab and are absent when
        every menu is closed. The HUD instead has two light label backgrounds
        beside contrasting counters, each in a 300-pixel-wide panel.
        """
        h, w = frame.shape[:2]
        if w < 600 or offset < 0 or offset+32 > h:
            return False
        for x in (w//2-300, w//2):
            for top, bottom in ((3, 9), (27, 32)):
                border = frame[offset+top:offset+bottom, x+5:x+53, :3].astype(np.int16)
                light = (border.min(2) > 160) & (border.max(2)-border.min(2) < 70)
                if np.mean(light) < .9:
                    return False
            counter = frame[offset+4:offset+30, x+65:x+280, :3]
            if np.mean(counter.min(2) < 160) < .5:
                return False
        return True

    def hive(self, frame):
        h, w = frame.shape[:2]
        area = frame[3*h//4:]
        needed = max(1, w*w//3200)
        return any(len(find_all(area, self.templates.get(name), 4, needed)) >= needed for name in self.templates.group('reset/hive/'))

    def empty_hive(self, frame, offset=0):
        """Recognize both lines of the empty-backpack hive instruction.

        These upstream templates contain sparse white strokes, not complete
        glyphs. Transparent pixels cannot be treated as text background.
        """
        height, width = frame.shape[:2]
        x, y = width//2-200, offset+36
        if x < 0 or y < 0 or y+80 > height:
            return False
        area = frame[y:y+80, x:x+400, :3].astype(np.int16)
        # Roblox's translucent performance overlay dims white lettering to
        # neutral grey. Keep the glyph shape, blue banner and two-line checks
        # instead of requiring an absolute white brightness through the overlay.
        white = (area.min(2) > 90) & (area.max(2)-area.min(2) < 30)
        padded = np.pad(white, 1)
        nearby = np.logical_or.reduce([padded[dy:dy+80, dx:dx+400]
                                       for dy in range(3) for dx in range(3)])
        blue = (area[:, :, 2]-area[:, :, 0] > 35) & (area[:, :, 1] > area[:, :, 0])
        def matches(name):
            template = self.templates.get(name)
            h, w = template.shape[:2]
            oh, ow = 81-h, 401-w
            mask_y, mask_x = np.nonzero(template[:, :, 3])
            hits = np.zeros((oh, ow), dtype=np.int32)
            for ty, tx in zip(mask_y, mask_x):
                hits += nearby[ty:ty+oh, tx:tx+ow]
            yy, xx = np.nonzero(hits >= len(mask_y)*.98)
            return [(int(cx), int(cy)) for cy, cx in zip(yy, xx)
                    if blue[cy:cy+h, cx:cx+w].mean() > .5
                    and .08 < white[cy:cy+h, cx:cx+w].mean() < .5]
        first = matches('general/colhey')
        if not first:
            return False
        second = matches('convert/collectpollen')
        return any(abs(ax-bx) <= 8 and 18 <= by-ay <= 35
                   for ax, ay in first for bx, by in second)

    def haste_stacks(self, area, match):
        x, y = match.x + 2*match.y - 44, max(0, match.y - 18)
        for digit in range(9, 0, -1):
            if self.has(area, f'movement/buffdigit{digit}', 0, (x, y, 30, match.y-1-y)):
                return 10 if digit == 1 else digit
        # A fading neighbouring icon can shift the strip two pixels left.
        # During animation its bottom row may also be clipped by the capture.
        label = area[match.y-14:match.y-1, x:x+32, :3]
        if label.shape != (13, 32, 3):
            return 1
        rows = tuple(np.all(label == 243, axis=2).sum(axis=1))
        if match.y == area.shape[0] - 1 and rows[1:] in SOBER_HASTE_ROWS:
            return SOBER_HASTE_ROWS[rows[1:]]
        return SOBER_HASTE_ROWS.get(rows[:12], 1)

    def buffs(self, frame, offset=0):
        area = frame[offset+48:offset+78]
        if area.shape[0] != 30:
            raise ValueError('Buff region outside frame')
        result = Buffs()
        x = 0
        hastes = []
        for _ in range(3):
            # Upstream uses SearchDirection 6. The strip matches several rows of
            # one icon, and the bottom row gives the icon size used below.
            found = self.find(area, 'movement/pbmhaste', 0, (x, 14, area.shape[1]-x, 16), direction=6)
            if not found:
                break
            match = found[0]
            melody = self.has(area, 'movement/pbmmelody', 12, (match.x+2, 0, max(16, 2*match.y-24)-2, match.y))
            if not melody:
                hastes.append(match)
            x = match.x + max(1, 2*match.y-14)
            if x >= area.shape[1]:
                break
        if hastes:
            result.haste = self.haste_stacks(area, hastes[0])
            result.coconut_haste = len(hastes) >= 2
        for attribute, name, tolerance in [('haste_plus', 'pbmhasteplus', 0), ('oil', 'pbmoil', 4), ('smoothie', 'pbmsmoothie', 4)]:
            setattr(result, attribute, self.has(area, 'movement/' + name, tolerance, (0, 25, area.shape[1], 2)))
        result.bear = any(self.has(area, 'movement/pbmbear' + name, 8, (0, 25, area.shape[1], 2)) for name in ('brown','black','panda','polar','gummy','science','mother'))
        return result

    @staticmethod
    def pollen_region(frame, region, offset):
        """Use a saved selection only inside the detected Pollen counter."""
        if region is not None:
            x, y, w, h = region
            middle = frame.shape[1]//2
            if middle+59 <= x and x+w <= middle+280 and offset+3 <= y and y+h <= offset+32:
                return region
        return None

    @staticmethod
    def backpack(frame, region, offset=0):
        if region is None:
            x, y = frame.shape[1]//2+62, offset+6
            if y >= frame.shape[0] or x >= frame.shape[1]:
                return None
            value = backpack_color(frame[y, x, :3])
            if value is None:
                # Unknown colours alone are not evidence of an empty pack.
                prefix = frame[y:y+26, x:x+20, :3]
                if tuple((prefix.min(2) > 200).sum(0)) in SOBER_ZERO_POLLEN_COLUMNS:
                    return 0.
            return value
        x, y, w, h = region
        if x+w > frame.shape[1] or y+h > frame.shape[0]:
            raise ValueError('Backpack calibration does not fit the captured window')
        pixels = frame[y:y+h, x:x+w, :3].astype(np.int16)
        # User selects the interior of the progress bar, excluding text and border.
        colored = (pixels.max(2) - pixels.min(2) > 45) & (pixels.max(2) > 100)
        columns = np.mean(colored, axis=0) >= .5
        return float(np.mean(columns) * 100)


def backpack_color(rgb):
    """Port of background.ahk color thresholds, unknown colors stay unknown."""
    r,g,b = map(int,rgb)
    gb = g*256+b
    if (r,g,b) == (247,0,23) or (r>=224 and 0x1000 < gb <= 0x2427):
        return 100.
    bounds = [
        (65,66,0xFC85,0xFF80,5), (66,68,0xF984,0xFE85,10),
        (68,71,0xF582,0xFB84,15), (71,75,0xF080,0xF782,20),
        (75,79,0xEA7D,0xF280,25), (79,85,0xE37A,0xEC7D,30),
        (85,91,0xDA76,0xE57A,35), (91,98,0xD072,0xDC76,40),
        (98,105,0xC66D,0xD272,45), (105,114,0xBA68,0xC86D,50),
        (114,123,0xAD62,0xBC68,55), (123,133,0x9E5C,0xAF62,60),
        (133,144,0x8F55,0xA05C,65), (144,156,0x7E4E,0x9155,70),
        (156,169,0x6C46,0x804E,75), (169,182,0x5A3F,0x6E46,80),
        (182,196,0x4637,0x5D3F,85), (196,211,0x322E,0x4A37,90)]
    for low, high, gb_low, gb_high, value in bounds:
        if low < r <= high and gb_low < gb <= gb_high:
            return float(value)
    if 211 < r <= 247 and 0x0010 <= gb <= 0x342E:
        return 95.
    if 60 <= r <= 66 and 0xFC80 <= gb <= 0xFF90:
        return 0.
    return None
