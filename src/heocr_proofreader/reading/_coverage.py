"""Recover printed rows that page OCR left uncovered."""

from contextlib import ExitStack
from math import ceil, floor
from statistics import median
from unicodedata import normalize

from PIL import ImageFilter, ImageOps

from heocr_proofreader.model import Line, Word


def _components(image):
    """Bounds of connected ink, using horizontal runs rather than individual pixels."""
    import numpy as np

    gray = np.asarray(image, dtype=np.int16)
    paper = np.asarray(image.filter(ImageFilter.BoxBlur(12)), dtype=np.int16)
    mask = (gray < 210) & (paper - gray > 30)
    edges = np.diff(mask, axis=1, prepend=False, append=False)
    rows, columns = np.nonzero(edges)
    parents, bounds = [], []

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    previous, current = [], []
    row, start = -2, 0
    for y, left, right in zip(rows[::2].tolist(), columns[::2].tolist(), columns[1::2].tolist()):
        if y != row:
            previous, current = (current if y == row + 1 else []), []
            row, start = y, 0
        index = len(parents)
        parents.append(index)
        bounds.append((left, y, right, y + 1))
        current.append((left, right, index))
        while start < len(previous) and previous[start][1] < left:
            start += 1
        for at in range(start, len(previous)):
            a, _, other = previous[at]
            if a > right:
                break
            parents[root(other)] = index
    boxes = {}
    for index, box in enumerate(bounds):
        key = root(index)
        boxes[key] = _union(boxes[key], box) if key in boxes else box
    return list(boxes.values())


def _union(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _centre(box):
    return (box[1] + box[3]) / 2


def _scaled(box, width, height):
    return box[0] * width, box[1] * height, box[2] * width, box[3] * height


def _regions(image, lines):
    width, height = image.size
    known = [(line, _scaled(line.box, width, height)) for line in lines if line.box and line.words]
    typical = median([b[3] - b[1] for _, b in known]) if known else .019 * height
    typical = max(6, min(typical, .045 * height))
    parts = []
    for b in _components(image):
        w, h = b[2] - b[0], b[3] - b[1]
        if not (max(2, .21 * typical) <= h <= 1.7 * typical and 1 <= w <= 2.6 * typical and w <= 4 * h):
            continue
        x, y = (b[0] + b[2]) / 2, _centre(b)
        if not any(a - 1 <= x <= c + 1 and d - 1 <= y <= e + 1 for _, (a, d, c, e) in known):
            parts.append(b)
    parts.sort(key=_centre)
    rows = []
    for part in parts:
        if not rows or _centre(part) - _centre(rows[-1][0]) > .58 * typical:
            rows.append([])
        rows[-1].append(part)

    def groups(row):
        row = sorted(row)
        group = [row[0]]
        for part in row[1:]:
            if part[0] - max(b[2] for b in group) > 2.6 * typical:
                yield group
                group = []
            group.append(part)
        yield group

    for row in rows:
        for group in groups(row):
            box = group[0]
            for part in group[1:]:
                box = _union(box, part)
            a, b, c, d = box
            if c - a < .42 * typical or d - b > 1.85 * typical:
                continue
            neighbour = next((line for line, (x0, y0, x1, y1) in known
                              if min(y1, d) - max(y0, b) >= .4 * min(y1-y0, d-b)
                              and ((0 <= x0 - c < 0.72 * typical) or (0 <= a - x1 < 0.72 * typical))), None)
            if len(group) >= (2 if neighbour else 3):
                yield neighbour, (a / width, b / height, c / width, d / height)


def _extend(line, words, gaps):
    """Keep the first reading verbatim and attach only newly read text."""
    def letters(text):
        return ''.join(char for char in normalize('NFD', text) if char.isalpha() or char.isdigit())

    old = [letters(word.text) for word in line.words]
    new = [letters(word) for word in words]
    position = next((i for i in range(len(new) - len(old) + 1) if new[i:i+len(old)] == old), None)
    if position is None:
        return gaps
    before = words[:position]
    after = words[position+len(old):]
    right = [b for b in gaps if b[0] >= line.box[2]]
    left = [b for b in gaps if b[2] <= line.box[0]]
    accounted = (right if before else []) + (left if after else [])
    line.words = ([Word(w) for w in before] if right else []) + line.words + ([Word(w) for w in after] if left else [])
    for box in accounted:
        line.box = _union(line.box, box)
    return [box for box in gaps if box not in accounted]


def recover(image, lines, recognize, cancel):
    """Retry uncovered print with line OCR; leave a boxed empty line on failure."""
    with image.convert('L') as preview:
        preview.thumbnail((1500, 1500))
        regions = list(_regions(preview, lines))
    if not regions or cancel.is_set():
        return
    jobs, extensions = [], {}
    for neighbour, box in regions:
        if neighbour is None:
            jobs.append((None, box, [box]))
        else:
            key = id(neighbour)
            if key not in extensions:
                extensions[key] = (neighbour, neighbour.box, [])
            line, full, gaps = extensions[key]
            gaps.append(box)
            extensions[key] = (line, _union(full, box), gaps)
    jobs.extend(extensions.values())

    width, height = image.size
    additions = []
    for offset in range(0, len(jobs), 16):
        if cancel.is_set():
            return
        chunk = jobs[offset:offset+16]
        with ExitStack() as stack:
            crops = []
            for _, box, _ in chunk:
                x0, y0, x1, y1 = _scaled(box, width, height)
                # Include detached vowel points and leave a light margin for line OCR.
                px, py = max(3, (y1-y0)*.26), max(2, (y1-y0)*.2)
                crop = image.crop((max(0, floor(x0-px)), max(0, floor(y0-py)),
                                   min(width, ceil(x1+px)), min(height, ceil(y1+py))))
                crop = stack.enter_context(crop)
                if crop.height < 44:
                    enlarged = crop.resize((round(crop.width * 44 / crop.height), 44))
                    crop = stack.enter_context(enlarged)
                crops.append(stack.enter_context(ImageOps.expand(crop, border=8, fill='white')))
            try:
                answers = recognize(crops)
            except Exception:
                # A failed crop read still has a place to review.
                answers = []
        for i, (line, box, gaps) in enumerate(chunk):
            words = (answers[i] or '').split() if i < len(answers) else []
            if line is None and words:
                additions.append(Line([Word(word) for word in words], box=box))
            elif line is not None and words:
                additions.extend(Line(box=gap) for gap in _extend(line, words, gaps))
            else:
                additions.extend(Line(box=gap) for gap in gaps)

    # Keep the original reading order. On a shared row the right half comes first.
    for line in sorted(additions, key=lambda l: (_centre(l.box), -l.box[2])):
        box = line.box
        row = [(i, old.box) for i, old in enumerate(lines) if old.box
               and min(old.box[3], box[3]) - max(old.box[1], box[1]) > .5 * (box[3] - box[1])]
        if row:
            left = next((i for i, old in row if old[2] < box[2]), None)
            index = left if left is not None else row[-1][0] + 1
        else:
            index = next((i for i, old in enumerate(lines) if old.box and _centre(old.box) > _centre(box)), len(lines))
        lines.insert(index, line)
