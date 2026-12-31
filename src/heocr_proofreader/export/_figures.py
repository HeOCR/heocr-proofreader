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


def find(scan: Path, lines, tables=()) -> list[tuple[float, float, float, float]]:
    """The boxes (0 to 1 of the page) of the pictures on the scan, top to bottom. Among them are the ``tables`` in which most cells
    were not read (``is_table``): they must not go missing without a word. One that was read is text."""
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
    text = in_the_text(lines)
    for line in lines:
        if line.box:
            x0, y0, x1, y1 = line.box
            ink[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
            if not is_label(line) or id(line) in text or ends_paragraph(line, above):
                whole[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
                above = line
    read = [table for table in tables if table.is_read(lines)]
    for table in read:
        x0, y0, x1, y1 = table.box
        for marked in (ink, whole):
            marked[max(0, int(y0 * height) - 2):int(y1 * height) + 3, max(0, int(x0 * width) - 2):int(x1 * width) + 3] = False
    joined = _grown(ink)
    boxes, drawings, others = [], [], []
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
        if area.mean() >= .15 and gaps <= .15 or open_drawing:
            boxes.append(box)
        elif _is_drawing(area) and not is_table(box, tables) and not _at_the_edge(box):
            drawings.append(box)
        else:
            others.append(box)
    for box in drawings:  # with the parts of it that its labels cut off
        for other in others:
            if _shared(box, other):
                box = _around(box, other)
        boxes.append(box)
    boxes = [_with_labels(box, lines) for box in _bridged(boxes, lines)]
    boxes += [box for box in _dark(gray, lines) if not any(_shared(box, other) > .5 * _size(box) for other in boxes)]
    # A table with little print in it is no picture by its ink. Three squares inside a drawing are no table.
    boxes += [table.box for table in tables if table not in read and _size(table.box) >= .015
              and not any(_shared(table.box, box) > .5 * _size(table.box) for box in boxes)]
    return sorted(_merged(boxes), key=lambda box: box[1])


def classified(scan, lines, tables):
    """Use a drawing's complete frame instead of just its dense inner strokes or the guessed cell boundaries."""
    found = find(scan, lines, tables)
    frames = _framed_drawings(scan, lines, tables)
    if frames:
        found = [box for box in found if not any(_shared(box, frame) > .6 * _size(box) for frame in frames)] + frames
    return {box: box not in frames and is_table(box, tables) for box in found}


def _framed_drawings(scan, lines, tables):
    """Recover a frame around a drawing mistaken for a grid. Only isolated labels are allowed inside a line drawing."""
    from PIL import Image

    candidates = [t for t in tables if not _at_the_edge(t.box) and .03 < _size(t.box) < .65]
    if not candidates:
        return []
    with Image.open(scan) as image:
        gray = image.convert('L')
    frames = []
    prose = in_the_text(lines)
    for table in candidates:
        rows = [line for line in lines if line.box and line.text.strip() and _shared(table.box, line.box)]
        # Never turn legible cells, a paragraph, or a person's correction into part of the image.
        if rows and (not _caption_below(table.box, lines) or len(rows) > 2 or table.is_read(lines) or any(
                not is_label(line) or id(line) in prose or line.frame
                or _shared(table.box, line.box) < _size(line.box)
                or any(t.by == 'user' and t.settled_by != 'page' for t in line.tokens) for line in rows)):
            continue
        if box := _framed(gray, table.box, labelled=bool(rows)):
            frames.append(box)
    return frames


def _caption_below(box, lines):
    """With words in the frame, require independent evidence from a caption below it."""
    left, _, right, end = box
    return any(line.kind == 'caption' and line.box and line.text.strip()
               and 0 <= line.box[1] - end <= .04 and left <= line.box[0] < line.box[2] <= right
               and abs(line.box[0] + line.box[2] - left - right) <= .2 * (right - left) for line in lines)


def _clear_inside(frame):
    """Follow each sloping rule. A narrow strip of paper separates even a tall mast from the frame."""
    import numpy as np

    gap = max(4, round(.018 * min(frame.shape)))
    for view in (frame, frame[::-1], frame.T, frame.T[::-1]):
        margin = round(.1 * view.shape[1])
        side = view[:, margin:-margin]
        outside = side[:len(side) // 10]
        if not outside.any(axis=0).all():
            return False
        edge = outside.argmax(axis=0)
        x = np.arange(len(edge))
        dx = x - x.mean()
        slope = (dx * (edge - edge.mean())).sum() / (dx * dx).sum()
        if abs(slope) > .1 or np.abs(edge - edge.mean() - slope * dx).max() > 2:
            return False
        if any(side[edge + offset, x].any() for offset in (gap, gap + 1, gap + 2)):
            return False
    return True


def _tone_patches(gray):
    """Many separate fields of different greys. Empty cells, solid fills and connected rulings do not qualify."""
    import numpy as np

    h, w = gray.shape
    ink = gray < 210
    if ink.mean() < .65:
        return False
    tones, area = [], 0
    for x, y, r, b in _areas(ink):
        width, height = r - x + 1, b - y + 1
        if width > .3 * w or height > .3 * h:
            return False
        if min(width, height) >= 8 and .5 < width / height < 2:
            patch = gray[y:b + 1, x:r + 1]
            if (patch < 210).mean() > .8:
                tones.append(np.median(patch))
                area += patch.size
    return len(tones) >= 20 and area > .6 * gray.size and np.std(tones) > 30


def _framed(gray, box, *, labelled=False):
    import numpy as np
    from PIL import Image

    w, h = gray.size
    a, b, c, d = (round(n * f) for n, f in zip((w, h, w, h), box))
    pad = round(.06 * min(c - a, d - b))
    if pad < 10 or min(a, b, w - c, h - d) < pad:
        return None
    piece = gray.crop((a - pad, b - pad, c + pad, d + pad))
    width, height = piece.size
    piece.thumbnail((800, 800), Image.Resampling.BILINEAR)
    ink = np.asarray(piece) < 160
    # The outer component must surround the supposed table on all sides.
    frames = [(x, y, r + 1, s + 1) for x, y, r, s in _areas(ink)
              if r - x > .83 * piece.width and s - y > .83 * piece.height]
    if len(frames) != 1:
        return None
    x, y, r, s = frames[0]
    if min(x, y, piece.width - r, piece.height - s) < 2:
        return None
    frame = ink[y:s, x:r]
    sx, sy = width / piece.width, height / piece.height
    outline = ((a - pad + x * sx) / w, (b - pad + y * sy) / h,
               (a - pad + r * sx) / w, (b - pad + s * sy) / h)
    dy, dx = (round(.07 * length) for length in frame.shape)
    if ink.mean() > .3:
        if labelled:  # a word in a shaded cell outweighs the variation in tones
            return None
        inside = np.asarray(piece)[y + dy:s - dy, x + dx:r - dx]
        return outline if _clear_inside(frame) and _tone_patches(inside) else None
    # A ruling that joins the border crosses the clear band. When a stroke comes close,
    # check along the actual slope of all four sides before rejecting the picture.
    for view in (frame, frame.T):
        n = round(.065 * len(view))
        m = round(.06 * view.shape[1])
        if view[n:n + 3, m:-m].any() or view[-n - 3:-n, m:-m].any():
            if not _clear_inside(frame):
                return None
            break
    inner = frame[dy:-dy, dx:-dx]
    marks = [(r - l, b - t) for l, t, r, b in _areas(inner) if max(r - l, b - t) > 4]
    if not 1 <= len(marks) <= 8 or not any(u > .5 * inner.shape[1] and v > .45 * inner.shape[0] for u, v in marks):
        return None
    # A long sloping contour inside the frame, well beyond page tilt.
    # Shaded grids, horizontal blanks and an isolated inner rectangle fail.
    present = inner.any(axis=1)
    for side in (inner, inner[:, ::-1]):
        edge = side.argmax(axis=1)
        step = max(1, len(side) // 8)
        delta = edge[step:] - edge[:-step]
        if any(((sign * delta > .3 * step) & (sign * delta < 2 * step)
                & present[step:] & present[:-step]).sum() > .24 * len(side) for sign in (-1, 1)):
            return outline
    return None


def _is_drawing(area) -> bool:
    """A drawing in thin lines has little ink, but most of it is one mark that goes through its whole inside. A frame is empty there,
    and rows of missed text are many marks."""
    marks = _areas(_grown(area, (1,)))
    if not marks:
        return False
    left, top, right, bottom = max(marks, key=lambda mark: (mark[2] - mark[0]) * (mark[3] - mark[1]))
    wide, high = right - left + 1, bottom - top + 1
    inside = area[top + high // 8:bottom + 1 - high // 8, left + wide // 8:right + 1 - wide // 8]
    return bool(wide * high >= .5 * area.size and inside.size and inside.mean() >= .05
                and (~inside.any(axis=1)).mean() <= .25 and (~inside.any(axis=0)).mean() <= .25)


def _dark(page, lines):
    """The dark areas that the reader kept out of the text: a pale or an even photograph has no ink that stands out from what is around
    it. A shaded ground with rows of text on it is text."""
    from heocr_proofreader.reading._apart import pictures

    dark = pictures(page)
    height, width = dark.shape
    out = []
    for left, top, right, bottom in _areas(dark):
        box = left / width, top / height, (right + 1) / width, (bottom + 1) / height
        inside = [line for line in lines if line.box and len(line.text.split()) > 2 and _shared(line.box, box) > .7 * _size(line.box)]
        if (box[2] - box[0] >= .15 and box[3] - box[1] >= .08 and not _at_the_edge(box)
                and (len(inside) < 3 or sum(_size(line.box) for line in inside) < .1 * _size(box))):
            out.append(box)
    return out


def _at_the_edge(box) -> bool:
    """What is dark at the edge of a scan is the table under the page, or the next page."""
    return min(box[0], box[1], 1 - box[2], 1 - box[3]) < .015


def _around(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def is_table(box, tables) -> bool:
    """Whether a box that ``find`` gave is one of the ``tables`` and not a picture with a small table in it."""
    return any(_shared(table.box, box) > .6 * _size(box) for table in tables)


def _size(box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _shared(a, b) -> float:
    return _size((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _bridged(boxes, lines):
    """The labels at both sides of a drawing can stand on its lines and cut it in two. Two parts with two labels between them are
    one drawing; two photographs have one caption between them."""
    text = in_the_text(lines)
    labels = [line.box for line in lines if is_label(line) and id(line) not in text]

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
            if _shared(box, other) > .5 * _size(box):
                out[i] = min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), max(box[3], other[3])
                break
        else:
            out.append(box)
    return out


def is_label(line) -> bool:
    """A row of one or two words that nobody typed: beside or inside a drawing it is one of its labels."""
    return bool(line.box and line.kind == 'text' and line.by != 'user' and 1 <= len(line.text.split()) <= 2)


def in_the_text(lines) -> set[int]:
    """The short rows (their ``id``) that are no labels: a row of a paragraph with longer rows, in a narrow column beside a picture,
    and a title in large type."""
    rows = [line for line in lines if line.box]
    if not rows:
        return set()
    usual = sorted(line.box[3] - line.box[1] for line in rows)[len(rows) // 2]
    found = {id(line) for line in rows if line.box[3] - line.box[1] > 1.4 * usual and len(line.text) > 4}

    def joined(a, b):
        return (a.kind == b.kind == 'text' and a.paragraph == b.paragraph and abs(a.box[1] - b.box[1]) < 3 * usual
                and min(a.box[2], b.box[2]) > max(a.box[0], b.box[0]))

    for order in (rows, rows[::-1]):  # down the paragraph from a longer row, and up
        before = None
        for line in order:
            if len(line.text.split()) > 2 or before is not None and joined(line, before):
                before = line
                found.add(id(line))
            else:
                before = None
    return found


def ends_paragraph(line, above) -> bool:
    """A short row under a paragraph's rows, beginning where they do: its last row, not a label."""
    _, top, right, _ = line.box
    return (above is not None and 0 < top - above.box[1] < 2.5 * (above.box[3] - above.box[1])
            and -.015 < above.box[2] - right < .07)


def _with_labels(box, lines):
    """The box of the drawing with the labels that stand partly outside it: their letters were taken away with the text."""
    above, text = None, in_the_text(lines)
    for line in lines:
        if not line.box:
            continue
        x0, y0, x1, y1 = line.box
        if (is_label(line) and id(line) not in text and not ends_paragraph(line, above) and y0 < box[3] and box[1] < y1
                and min(x1, box[2]) - max(x0, box[0]) > -.02):
            box = min(x0, box[0]), min(y0, box[1]), max(x1, box[2]), max(y1, box[3])
        else:
            above = line
    return box


def _grown(ink, steps=(1, 2, 1)):
    """The ink with 4 pixels more on every side, or as many as the ``steps`` make (what ``MaxFilter(9)`` gives, which took half of the export's time)."""
    grown = ink.copy()
    for by in steps:  # 1, then 3, then 4 pixels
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


def crop(scan: Path, box, *, straighten=False) -> tuple[bytes, tuple[int, int]]:
    """The picture as JPEG bytes and its size in pixels."""
    from PIL import Image

    with Image.open(scan) as opened:
        w, h = opened.size
        margin = .005
        x0, y0, x1, y1 = box
        piece = opened.convert('RGB').crop((max(0, round((x0 - margin) * w)), max(0, round((y0 - margin) * h)),
                                            min(w, round((x1 + margin) * w)), min(h, round((y1 + margin) * h))))
    corrected = None
    if straighten:
        from . import _deskew

        try:
            corrected = _deskew.straighten(piece)
        except (ValueError, ArithmeticError, OSError):
            pass  # a failed measurement must leave the ordinary picture available
        if corrected is not None:
            piece = corrected
    if max(piece.size) > MAX_SIDE:
        piece.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    if corrected is not None:
        piece.save(out, format='JPEG', quality=95, subsampling=0)
    else:
        piece.save(out, format='JPEG', quality=85)
    return out.getvalue(), piece.size
