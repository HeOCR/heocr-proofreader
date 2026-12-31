"""Find simple closed frames around runs of ordinary text in the library Word export."""
from __future__ import annotations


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


def find(scan, lines, figures, tables):
    """Only a continuous rectangle with no inner rule, crossed line, picture, table or interleaved column."""
    import numpy as np
    from PIL import Image

    from ._figures import _areas

    if not scan or not any(line.kind == 'text' and line.box for line in lines):
        return []
    try:
        with Image.open(scan) as image:
            gray = image.convert('L')
            gray.thumbnail((800, 1200))
    except (OSError, ValueError, Image.DecompressionBombError):
        return []
    ink = np.asarray(gray) < 165
    w, h = gray.size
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
        rows = [i for i, line in enumerate(lines) if overlaps(line.box)]
        if not rows or rows[-1] - rows[0] + 1 != len(rows) or any(lines[i].kind != 'text' for i in rows):
            continue
        boxes = [lines[i].box for i in rows]
        if not all(left < a < c < right and top < t < d < bottom for a, t, c, d in boxes):
            continue
        if any(a[3] > b[1] for a, b in zip(boxes, boxes[1:])):
            continue
        if alignment := _alignment(boxes, left, right):
            found.append((rows, alignment))
    return found
