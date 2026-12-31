"""Find simple closed frames around runs of ordinary text in the library Word export."""
from __future__ import annotations

from itertools import groupby


def marked_rows(lines):
    """Consecutive rows only. Separate marks can sit next to one another."""
    return [[i for i, _ in group] for frame, group in groupby(enumerate(lines), lambda item: item[1].frame) if frame]


def covers_marked_text(figure, lines):
    return any(line.frame and line.box and figure.x[0] <= (line.box[0] + line.box[2]) / 2 <= figure.x[1]
               and figure.y <= (line.box[1] + line.box[3]) / 2 <= figure.end for line in lines)



def _alignment(boxes, left, right):
    """Measure line ends relative to the frame. A single full-width line is ambiguous."""
    width = right - left
    margins = [((a - left) / width, (right - b) / width) for a, _, b, _ in boxes]
    if all(abs(a - b) <= .07 for a, b in margins) and any(min(a, b) > .12 for a, b in margins):
        return 'center'
    if max(b for _, b in margins) > .12 or max(b for _, b in margins) - min(b for _, b in margins) > .04:
        return ''
    if len(margins) >= 2 and all(a <= .12 for a, _ in margins[:-1]):
        return 'both'
    # Word's start edge of a bidi paragraph is the physical right. 'right' is reversed by RTL importers.
    return 'start' if any(a > .2 for a, _ in margins) else ''


def _rules_alone(gray, frame, lines) -> set[int]:
    """The rows that were read from the frame's upper or lower rule: they lie on it, and the scan shows nothing else there. What the
    proofreader wrote or confirmed is text, and so is a row that any other ink touches."""
    import numpy as np

    h, w = gray.shape
    x, y, r, b = frame
    dark = gray < np.median(gray[y:b + 1, x:r + 1]) - 30
    rest = dark.copy()

    def clear(at, along, marks):
        """Take away the rule in the three rows ``at``, with the row of soft ink at each side of it."""
        first = last = max(at, key=along)
        while first > 0 and along(first - 1) > .5:
            first -= 1
        while last + 1 < len(marks) and along(last + 1) > .5:
            last += 1
        marks[max(0, first - 1):last + 2] = False

    for edge in (range(y, y + 3), range(b - 2, b + 1)):
        clear(edge, lambda i: dark[i, x:r + 1].mean(), rest)
    for edge in (range(x, x + 3), range(r - 2, r + 1)):
        clear(edge, lambda i: dark[y:b + 1, i].mean(), rest.T)
    found = set()
    for i, line in enumerate(lines):
        if not line.box or any(token.by == 'user' for token in line.tokens):
            continue
        left, top, right, bottom = line.box[0] * w, line.box[1] * h, line.box[2] * w, line.box[3] * h
        if left < x - 3 or right > r + 3 or not any(top - 2 <= edge <= bottom + 2 for edge in (y, b)):
            continue
        if not rest[max(0, int(top) - 2):int(bottom) + 3, max(0, int(left) - 1):int(right) + 2].any():
            found.add(i)
    return found


def find(scan, lines, figures, tables):
    """Only a continuous rectangle with no inner rule, crossed line, picture, table or interleaved column. Of each: its rows of text,
    their alignment, and the rows that are its own rules read as letters."""
    import numpy as np
    from PIL import Image

    from ._figures import _areas

    if not scan or not any(line.kind in ('text', 'verse') and line.box for line in lines):
        return []
    try:
        with Image.open(scan) as image:
            gray = image.convert('L')
            gray.thumbnail((800, 1200))
    except (OSError, ValueError, Image.DecompressionBombError):
        return []
    gray = np.asarray(gray)
    ink = gray < 165
    h, w = gray.shape
    obstacles = [table.box for table in tables] + [(b.x[0], b.y, b.x[1], b.end) for b in figures]
    found = []
    for x, y, r, b in _areas(ink):
        if not (max(20, .2 * w) < r - x < .95 * w and max(20, .03 * h) < b - y < .5 * h):
            continue
        area = ink[y:b + 1, x:r + 1]
        if any(side[:3].mean(axis=1).max() < .97 for side in (area, area[::-1], area.T, area.T[::-1])):
            continue
        inner = area[5:-5, 5:-5]
        if any(inner.mean(axis=axis).max() > .7 for axis in (0, 1)):
            continue
        left, top, right, bottom = x / w, y / h, (r + 1) / w, (b + 1) / h

        def overlaps(box):
            return box and box[0] < right and box[2] > left and box[1] < bottom and box[3] > top

        if any(map(overlaps, obstacles)):
            continue
        rules = _rules_alone(gray, (x, y, r, b), lines)
        rows = [i for i, line in enumerate(lines) if overlaps(line.box) and i not in rules]
        if not rows or set(range(rows[0], rows[-1] + 1)) - rules != set(rows):
            continue
        kinds = {lines[i].kind for i in rows}
        if not kinds <= {'text', 'verse'}:
            continue
        boxes = [lines[i].box for i in rows]
        if not all(left < a < c < right and top < t < d < bottom for a, t, c, d in boxes):
            continue
        if any(a[3] > b[1] for a, b in zip(boxes, boxes[1:])):
            continue
        if alignment := _alignment(boxes, left, right):
            # A short centred notice can be read as verse. Never reflow verse into a paragraph.
            if alignment == 'center' or 'verse' not in kinds:
                found.append((rows, alignment, sorted(rules)))
    return found
