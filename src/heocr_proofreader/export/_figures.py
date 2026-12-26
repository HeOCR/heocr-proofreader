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
    whole, above = ink.copy(), None  # with the labels of drawings, which are part of them
    for line in lines:
        if line.box:
            x0, y0, x1, y1 = line.box
            ink[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
            if not is_label(line) or ends_paragraph(line, above):
                whole[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
                above = line
    joined = _grown(ink)
    boxes = []
    for left, top, right, bottom in _areas(joined):
        w, h = right - left + 1 - 8, bottom - top + 1 - 8  # the growing gave 4 pixels on each side
        if w < .15 * width or h < .08 * height or (w > .95 * width and h > .95 * height):
            continue
        area = ink[top + 4:bottom - 3, left + 4:right - 3] if w > 0 and h > 0 else ink[:0, :0]
        if not area.size:
            continue
        # Text the reader missed has rows of ink with white between them. A photograph is ink nearly throughout. A diagram is open:
        # less ink, but it goes on from row to row and from side to side, which a line of missed text or a frame does not.
        gaps = (area.mean(axis=1) < .02).mean()
        drawn = whole[top + 4:bottom - 3, left + 4:right - 3]
        open_drawing = drawn.mean() >= .08 and (drawn.mean(axis=1) < .02).mean() <= .05 and (drawn.mean(axis=0) < .02).mean() <= .15
        box = (left + 4) / width, (top + 4) / height, (right - 3) / width, (bottom - 3) / height
        if (area.mean() >= .15 and gaps <= .15 or open_drawing) and not _is_table(area, box, lines):
            boxes.append(box)
    boxes = [_with_labels(box, lines) for box in _bridged(boxes, lines)]
    return sorted(_merged(boxes), key=lambda box: box[1])


def _rules(ink) -> list[float]:
    """Where printed rules cross the whole area from side to side, 0 to 1 from the top. They can lean a little."""
    import numpy as np

    height, width = ink.shape
    best: list[float] = []
    for lean in range(-round(.03 * width), round(.03 * width) + 1):
        moved = np.zeros(height)
        for start in range(0, width, 8):
            shift = round(lean * (start + 4) / width)
            moved += np.roll(ink[:, start:start + 8].sum(axis=1), -shift)
        marked = np.concatenate(([False], moved >= .6 * width, [False])).astype(int)
        starts, ends = np.nonzero(np.diff(marked) == 1)[0], np.nonzero(np.diff(marked) == -1)[0]
        found = [(a + b) / 2 / height for a, b in zip(starts.tolist(), ends.tolist()) if b - a <= 6]
        best = max(best, found, key=len)
    return best


def _is_table(ink, box, lines) -> bool:
    """A ruled table: rules in both directions, and text in most of the cells between them. Its words are text, not the labels
    of a drawing (section 10 of the Ben-Yehuda guidelines: a table is typed)."""
    across, down = _rules(ink), _rules(ink.T)
    if len(across) < 3 or len(down) < 3:
        return False
    filled = set()
    for line in lines:
        if line.box and line.text.strip():
            x, y = (((line.box[i] + line.box[i + 2]) / 2 - box[i]) / (box[i + 2] - box[i]) for i in (0, 1))
            row, col = sum(rule < y for rule in across), sum(rule < x for rule in down)
            if 0 < row < len(across) and 0 < col < len(down):
                filled.add((row, col))
    return len(filled) >= .5 * (len(across) - 1) * (len(down) - 1)


def _bridged(boxes, lines):
    """The labels at both sides of a drawing can stand on its lines and cut it in two. Two parts with two labels between them are
    one drawing; two photographs have one caption between them."""
    labels = [line.box for line in lines if is_label(line)]

    def touches(label, box):
        return min(label[2], box[2]) - max(label[0], box[0]) > -.01 and min(label[3], box[3]) - max(label[1], box[1]) > -.015

    out = []
    for box in boxes:  # from the top down
        for i, other in enumerate(out):
            if sum(touches(label, box) and touches(label, other) for label in labels) >= 2:
                out[i] = min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), max(box[3], other[3])
                break
        else:
            out.append(box)
    return out


def _merged(boxes):
    """A label can cut a drawing in two. Parts that lie mostly in each other's box are one picture."""
    out = []
    for box in sorted(boxes, key=lambda box: (box[0] - box[2]) * (box[3] - box[1])):  # the largest first
        for i, other in enumerate(out):
            shared = max(0, min(box[2], other[2]) - max(box[0], other[0])) * max(0, min(box[3], other[3]) - max(box[1], other[1]))
            if shared > .5 * (box[2] - box[0]) * (box[3] - box[1]):
                out[i] = min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), max(box[3], other[3])
                break
        else:
            out.append(box)
    return out


def is_label(line) -> bool:
    """A row of one or two words that nobody typed: beside or inside a drawing it is one of its labels."""
    return bool(line.box and line.kind == 'text' and line.by != 'user' and 1 <= len(line.text.split()) <= 2)


def ends_paragraph(line, above) -> bool:
    """A short row under a paragraph's rows, beginning where they do: its last row, not a label."""
    _, top, right, _ = line.box
    return (above is not None and 0 < top - above.box[1] < 2.5 * (above.box[3] - above.box[1])
            and -.015 < above.box[2] - right < .07)


def _with_labels(box, lines):
    """The box of the drawing with the labels that stand partly outside it: their letters were taken away with the text."""
    above = None
    for line in lines:
        if not line.box:
            continue
        x0, y0, x1, y1 = line.box
        if (is_label(line) and not ends_paragraph(line, above) and y0 < box[3] and box[1] < y1
                and min(x1, box[2]) - max(x0, box[0]) > -.02):
            box = min(x0, box[0]), min(y0, box[1]), max(x1, box[2]), max(y1, box[3])
        else:
            above = line
    return box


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
