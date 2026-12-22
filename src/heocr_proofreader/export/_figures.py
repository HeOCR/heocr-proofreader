"""Pictures of a page for the Ben-Yehuda export: where they are on the scan, and the pictures cut out of it.

The reader gives lines of text only, so a picture is found as what is left on the page once the text lines are taken away:
a large, connected area of ink (a photograph, a drawing, a map). A caption (a line of kind ``caption``) next to it goes
with it. Nothing here reads the picture; it is only cut out and placed.
"""
from __future__ import annotations

import io
from pathlib import Path

MAX_SIDE = 1600  # the longest side of a picture in the file, in pixels
_WIDTH = 400  # the page is looked at at this width


def find(scan: Path, lines) -> list[tuple[float, float, float, float]]:
    """The boxes (0 to 1 of the page) of the pictures on the scan, top to bottom."""
    import numpy as np
    from PIL import Image, ImageFilter

    with Image.open(scan) as opened:
        gray = opened.convert('L')
    scale = min(1.0, _WIDTH / gray.width)
    if scale < 1:
        gray = gray.resize((_WIDTH, max(1, round(gray.height * scale))), Image.BILINEAR)
    width, height = gray.size
    with gray.filter(ImageFilter.BoxBlur(8)) as background:
        paper = np.asarray(background, dtype=np.int16)
    pixels = np.asarray(gray, dtype=np.int16)
    ink = (pixels < 215) & (paper - pixels > 25)
    for line in lines:
        if line.box:
            x0, y0, x1, y1 = line.box
            ink[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
    joined = _grown(ink)
    boxes = []
    for left, top, right, bottom in _areas(joined):
        w, h = right - left + 1 - 8, bottom - top + 1 - 8  # the growing gave 4 pixels on each side
        if w < .15 * width or h < .08 * height or (w > .95 * width and h > .95 * height):
            continue
        area = ink[top + 4:bottom - 3, left + 4:right - 3] if w > 0 and h > 0 else ink[:0, :0]
        if not area.size:
            continue
        # text the reader missed has rows of ink with white between them; a picture is ink nearly throughout
        gaps = (area.mean(axis=1) < .02).mean()
        if area.mean() >= .15 and gaps <= .15:
            boxes.append(((left + 4) / width, (top + 4) / height, (right - 3) / width, (bottom - 3) / height))
    return sorted(boxes, key=lambda box: box[1])


def _grown(ink):
    """The ink with 4 pixels more on every side (what ``MaxFilter(9)`` gives, which took half of the export's time)."""
    grown = ink.copy()
    for by in (1, 2, 1):  # 1, then 3, then 4 pixels
        before = grown.copy()
        grown[by:] |= before[:-by]
        grown[:-by] |= before[by:]
        before = grown.copy()
        grown[:, by:] |= before[:, :-by]
        grown[:, :-by] |= before[:, by:]
    return grown


def _areas(marked) -> list[tuple[int, int, int, int]]:
    """The box (left, top, right, bottom, all inside it) of each connected area of a page, in the order their first pixels come.
    Pixels touch along a side. Goes by the runs of marked pixels in each row: there are few, and a page has 200,000 pixels."""
    import numpy as np

    edges = np.diff(marked.astype(np.int8), axis=1, prepend=0, append=0)
    rows, starts = np.nonzero(edges == 1)
    ends = np.nonzero(edges == -1)[1] - 1
    first: list[int] = []  # of each run: the earliest run of its area found so far
    boxes: dict[int, list[int]] = {}

    def root(run: int) -> int:
        while first[run] != run:
            first[run] = run = first[first[run]]
        return run

    above: list[tuple[int, int, int]] = []
    here: list[tuple[int, int, int]] = []
    row = -1
    for run, (y, start, end) in enumerate(zip(rows.tolist(), starts.tolist(), ends.tolist())):
        if y != row:
            above, here, row = here if y == row + 1 else [], [], y
        first.append(run)
        boxes[run] = [start, y, end, y]
        for other, left, right in above:
            if left <= end and start <= right:
                a, b = sorted((root(run), root(other)))
                if a != b:
                    first[b] = a
                    one, two = boxes[a], boxes.pop(b)
                    boxes[a] = [min(one[0], two[0]), min(one[1], two[1]), max(one[2], two[2]), max(one[3], two[3])]
        here.append((run, start, end))
    return [tuple(boxes[run]) for run in sorted(boxes)]


def crop(scan: Path, box) -> tuple[bytes, tuple[int, int]]:
    """The picture as JPEG bytes and its size in pixels."""
    from PIL import Image

    with Image.open(scan) as opened:
        w, h = opened.size
        margin = .005
        x0, y0, x1, y1 = box
        piece = opened.convert('RGB').crop((max(0, round((x0 - margin) * w)), max(0, round((y0 - margin) * h)),
                                            min(w, round((x1 + margin) * w)), min(h, round((y1 + margin) * h))))
    if max(piece.size) > MAX_SIDE:
        piece.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    piece.save(out, format='JPEG', quality=85)
    return out.getvalue(), piece.size
