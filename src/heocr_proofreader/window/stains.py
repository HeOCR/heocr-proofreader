"""A temporary list of small, faint, isolated OCR lines for a person to inspect."""

import base64
import re
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from math import floor
from statistics import median

from PIL import Image, ImageDraw

from heocr_proofreader import pictures
from heocr_proofreader.parts import PartError
from heocr_proofreader.reading._coverage import components

MIN_SIDE = 12


@dataclass
class Sample:
    height: float
    contrast: float
    across: set
    down: set
    candidates: list


def _ink(gray):
    """Otsu's threshold, separating ink and paper without assuming white paper."""
    import numpy as np

    counts = np.bincount(gray.ravel(), minlength=256).astype(float)
    mass = counts.cumsum()
    moment = (counts * np.arange(256)).cumsum()
    score = (moment[-1] * mass - moment * mass[-1]) ** 2 / np.maximum(1, mass * (mass[-1] - mass))
    return gray <= score.argmax()


def _slope(mask):
    """Which slight rotation puts most of the central ink in the same rows?"""
    import numpy as np

    h, w = mask.shape
    y, x = np.nonzero(mask[h // 8:7 * h // 8, w // 7:6 * w // 7])
    if len(x) < 900:
        return 0
    step = max(1, len(x) // 12000)
    x, y = x[::step] - w * .35, y[::step] + 60

    def score(slope):
        return (np.bincount((y + slope * x).astype(int)) ** 2).sum()

    return max((i * .004 for i in range(-10, 11)), key=score)


def measure(image, lines):
    """Keep only measurements, never scans. Use the long lines to locate and size ordinary print."""
    import numpy as np

    image.thumbnail((1150, 2110))
    w, h = image.size
    gray = np.asarray(image.convert('L'))
    ink = _ink(gray)
    if not 0 < ink.mean() < .37:
        return None
    slope = _slope(ink)

    def level(l, t, r, b):
        dx, dy = -slope * (t + b - h) / 2, slope * (l + r - w) / 2
        return l + dx, t + dy, r + dx, b + dy

    boxes, long = [], []
    print_ink = np.zeros_like(ink)
    for line in lines:
        if not line.box or not line.text.strip():
            continue
        l, t, r, b = [round(x * size) for x, size in zip(line.box, (w, h, w, h))]
        if not (0 <= l < r <= w and 0 <= t < b <= h):
            continue
        word = re.sub('[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4-\u05c7\u200e\u200f]', '', line.text.strip())
        boxes.append((line, word, (l, t, r, b)))
        if len(word) >= 10 and r - l >= w / 6:
            print_ink[t:b, l:r] = ink[t:b, l:r]
            if 6 < b - t < .06 * h:
                long.append(level(l, t, r, b))
    if len(long) < 6:
        return None
    left, top, right, bottom = np.array(long).T
    x0, x1 = np.quantile(left, .1), np.quantile(right, .9)
    y0, y1 = min(top), max(bottom)
    if x1 - x0 < .39 * w or y1 - y0 < .37 * h:
        return None
    size = median(bottom - top)
    heights = [b - t for (l, t, r, b), area in components(print_ink)
               if .37 * size < b - t < 1.25 * size and .12 * size < r - l < 1.3 * size and area > 7]
    if len(heights) < 25:
        return None
    letter = median(heights)
    paper = float(np.percentile(gray[::8, ::8], 80))
    contrast = paper - float(np.percentile(gray[print_ink], 20))
    if contrast < 20:
        return None

    def strip(x, y):
        return floor(32 * (x - x0) / (x1 - x0)), floor(48 * (y - y0) / (y1 - y0))

    sample = Sample(letter, contrast, set(), set(), [])
    for line, word, box in boxes:
        l, t, r, b = box
        left, top, right, bottom = level(*box)
        if b - t > .53 * letter and r - l > .23 * letter:
            i, j = strip(left, top)
            u, v = strip(right, bottom)
            sample.across.update(range(i, u + 1))
            sample.down.update(range(j, v + 1))
        if (len(line.tokens) != 1 or not 1 <= len(word) <= 3 or len(word.split()) != 1
                or r - l > 4 * size or b - t > 2 * size or line.by == 'user' or line.tokens[0].by == 'user'):
            continue
        others = [other for row, _, other in boxes if line is not row]
        gap = min((max(l - x2, x - r, t - y2, y - b) for x, y, x2, y2 in others), default=0)
        outside = max(x0 - right, left - x1, y0 - bottom, top - y1) / letter
        between = (outside < 0 and any(y2 <= t and x < r and x2 > l for x, y, x2, y2 in others)
                   and any(y >= b and x < r and x2 > l for x, y, x2, y2 in others))
        if not between and outside <= .4:
            continue
        dark = max(0, paper - float(np.percentile(gray[t:b, l:r], 10)))
        position = None if between else strip((left + right) / 2, (top + bottom) / 2)
        sample.candidates.append((line.tokens[0].id, position, gap, r - l, b - t, dark))
    return sample


def prompts(pages):
    """Compare like sides of the book. Margin frequency excludes the page under inspection."""
    for parity, side in enumerate((pages[::2], pages[1::2])):
        aligned = [s for s in side if s]
        if len(aligned) < MIN_SIDE:
            continue
        height = median(s.height for s in aligned)
        contrast = median(s.contrast for s in aligned)
        across = Counter(i for s in aligned for i in s.across)
        down = Counter(i for s in aligned for i in s.down)
        for index, s in enumerate(side):
            if s is None:
                continue
            for token, position, gap, width, tall, dark in s.candidates:
                if position:
                    x, y = position
                    count = min(across[x] - (x in s.across), down[y] - (y in s.down))
                    if count >= .05 * (len(aligned) - 1):
                        continue
                if gap > .3 * height and tall < 1.2 * height and width < 1.5 * height and dark < .55 * contrast:
                    yield 2 * index + parity, token


def _crop(data, box):
    """Keep nearby ink visible and draw the frame outside the printed mark."""
    with Image.open(BytesIO(data)) as image:
        w, h = image.size
        l, t, r, b = [round(x * size) for x, size in zip(box, (w, h, w, h))]
        scale = max(b - t, r - l, w / 85)
        width, height = min(w, round(13 * scale)), min(h, round(6 * scale))
        x = max(0, min(w - width, (l + r - width) // 2))
        y = max(0, min(h - height, (t + b - height) // 2))
        with image.crop((x, y, x + width, y + height)) as area:
            ratio = 720 / width
            crop = area.convert('RGB').resize((720, round(ratio * height)), Image.Resampling.LANCZOS)
        ImageDraw.Draw(crop).rectangle(((l - x) * ratio - 7, (t - y) * ratio - 7, (r - x) * ratio + 7, (b - y) * ratio + 7),
                                       outline='#ad4419', width=3)
        buffer = BytesIO()
        crop.save(buffer, 'PNG')
        return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')


class Review:
    """One opt-in pass. The window only receives the current scan detail."""

    def __init__(self, pages):
        self.pages = pages
        self.ticket = ""
        self.samples = []
        self.versions = {}
        self.items = []
        self.index = 0
        self.removed = []

    def batch(self, session):
        for page in self.pages[len(self.samples):len(self.samples) + 4]:
            sample = None
            text = session.store.text(page)
            if text and text.lines:
                try:
                    data = session.cached_scan(page)
                    if data:
                        with Image.open(BytesIO(data)) as image:
                            sample = measure(image, pictures.shown(text).lines)
                except (OSError, ValueError):
                    pass  # A missing scan is never grounds to suggest removing text.
                if session.store.page(page).state != 'done' and session.store.transcription(page) is None:
                    self.versions[page] = text.revision
            self.samples.append(sample)
        if len(self.samples) < len(self.pages):
            return {'checked': len(self.samples)}
        if not self.versions:
            return {'empty': 'noStainDraft'}
        if max(sum(s is not None for s in side) for side in (self.samples[::2], self.samples[1::2])) < MIN_SIDE:
            return {'empty': 'notEnoughPrint'}
        self.items = sorted(((i, token) for i, token in prompts(self.samples) if self.pages[i] in self.versions),
                            key=lambda item: item[0])
        return self.current(session)

    def current(self, session):
        result = {'index': self.index, 'undo': bool(self.removed)}
        # A reader can finish the next page while the previous crop is on screen.
        # Drop stale previews without losing Undo for a completed deletion.
        while self.index < len(self.items):
            i, token = self.items[self.index]
            page = self.pages[i]
            try:
                text = session.store.text(page)
                if text and text.revision == self.versions[page] and session.store.page(page).state != 'done':
                    line = next((row for row in text.lines if len(row.tokens) == 1 and row.tokens[0].id == token), None)
                    data = session.cached_scan(page)
                    if line and line.box and data:
                        result.update(page=page, number=i + 1, word=line.text, crop=_crop(data, line.box))
                        break
            except (OSError, ValueError):
                pass
            self.items.pop(self.index)
        return {**result, 'count': len(self.items)}

    def decide(self, action, edit):
        if action == 'undo' and self.removed:
            index = self.removed[-1]
        elif action in ('keep', 'delete') and self.index < len(self.items):
            index = self.index
        else:
            raise PartError('bad_change')
        i, token = self.items[index]
        page = self.pages[i]
        if action != 'keep':
            view = edit(page, {'do': action, 'token': token, 'stain_revision': self.versions[page]})
            self.versions[page] = view['text']['revision']
            if action == 'delete':
                self.removed.append(index)
            else:
                self.removed.pop()
        self.index = index if action == 'undo' else index + 1
        return page
