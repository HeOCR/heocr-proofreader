"""Large type that stands on its side, such as a quotation printed upwards or downwards between two columns.

The page reading gives nothing of it, or scraps. Here its strip is found on the scan, turned upright and read."""
from __future__ import annotations

from statistics import median

from PIL import ImageOps

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._coverage import _components
from heocr_proofreader.reading._tables import _around, _numbered


def _strips(gray, lines):
    """Tall narrow strips of large letters (pixels). Those that stand side by side are the rows of one text: they are together, from
    left to right, and there is white at both sides of them."""
    width, height = gray.size
    rows = [line.box for line in lines if line.box and len(line.words) > 2 and line.box[2] - line.box[0] > 4 * (line.box[3] - line.box[1])]
    if len(rows) < 6:
        return []
    normal = median(box[3] - box[1] for box in rows) * height
    letters = [box for box, ink in _components(gray) if ink > 6 and .8 * normal <= box[2] - box[0] <= 4 * normal
               and box[3] - box[1] <= 4 * normal and .02 * width < box[0] and box[2] < .98 * width]
    found = []
    for first in sorted(letters, key=lambda box: box[1]):
        if any(a <= (first[0] + first[2]) / 2 <= b and top <= first[1] < bottom for a, top, b, bottom in found):
            continue
        run, middle = [first], (first[0] + first[2]) / 2
        for box in sorted(letters, key=lambda box: box[1]):
            if box[1] >= run[-1][1] and box is not first and box[1] - max(b[3] for b in run) <= 2 * normal and (
                    abs((box[0] + box[2]) / 2 - middle) <= .5 * normal):
                run.append(box)
        a, b = min(box[0] for box in run), max(box[2] for box in run)
        top, bottom = run[0][1], max(box[3] for box in run)
        if len(run) < 8 or bottom - top < max(.12 * height, 5 * (b - a)) or b - a < 1.3 * normal:
            continue
        found.append((a, top, b, bottom))
    blocks = []
    for strip in sorted(found):
        last = blocks[-1][-1] if blocks else None
        if last and strip[0] - last[2] < last[2] - last[0] and min(strip[3], last[3]) - max(strip[1], last[1]) > .5 * min(strip[3] - strip[1], last[3] - last[1]):
            blocks[-1].append(strip)
        else:
            blocks.append([strip])
    return [block for block in blocks if _clear(gray, _around(block), normal)]


def _clear(gray, strip, normal) -> bool:
    """White runs down at both sides: letters that only happen to stand under each other in a text have others beside them."""
    import numpy as np

    left, top, right, bottom = strip
    page = np.asarray(gray, dtype=np.int16)[top:bottom]
    paper = np.percentile(page, 80)
    beside = max(2, round(.25 * normal))
    return all(side.size and (side < paper - 60).any(axis=1).mean() < .03
               for side in (page[:, max(0, left - beside - 1):max(0, left - 1)], page[:, right + 1:right + 1 + beside]))


def _reads(text) -> float:
    """How much of a text is Hebrew words that are known: letters read on the wrong side give few."""
    from heocr_proofreader.deciding._doubt import _known, unpointed

    words = [''.join(char for char in unpointed(word) if 'א' <= char <= 'ת') for word in text.split()]
    long = [word for word in words if len(word) > 1]
    return sum(len(word) for word in long if _known(word)) / max(1, sum(char.isalnum() for char in text))


def _upright(gray, block, recognize):
    """What the rows of a block say when the page is turned to the right, and to the left: each a list in reading order."""
    crops = []
    for at, (left, top, right, bottom) in enumerate(block):
        before = (block[at - 1][2] + left) // 2 if at else left - 4  # not into the next row
        after = (right + block[at + 1][0] + 1) // 2 if at + 1 < len(block) else right + 4
        with gray.crop((max(before, left - 4), top - 6, min(after, right + 4), bottom + 6)) as crop:
            clear = ImageOps.expand(ImageOps.autocontrast(crop, cutoff=2), 12, 255)  # coloured type is pale for a reader
            crops += [clear.rotate(angle, expand=True).convert('RGB') for angle in (-90, 90)]
    try:
        answers = [(answer or '').strip() for answer in recognize(crops)]
    except Exception:
        answers = []
    answers += [''] * (len(crops) - len(answers))
    return answers[::2], answers[::-2]  # printed upwards the first row is at the left, downwards at the right


def sideways(lines, image, recognize) -> list[list[Line]]:
    """Take the scraps of sideways type out of the lines. Returns each text on its side as rows of its own."""
    if recognize is None:
        return []
    out = []
    with image.convert('L') as gray:
        for block in _strips(gray, lines):
            texts = _upright(gray, block, recognize)
            down = _reads(' '.join(texts[1])) > _reads(' '.join(texts[0]))
            rows = [(text, tuple(value / size for value, size in zip(strip, gray.size * 2)))
                    for text, strip in zip(texts[down], block[::-1] if down else block)]
            whole = ' '.join(text for text, _ in rows)
            if _reads(whole) < .6 or len(whole.split()) < 2 or not all(text for text, _ in rows):
                continue
            place = _around(box for _, box in rows)
            lines[:] = [line for line in lines if not (line.box and _inside(line.box, place))]
            out.append([Line(_words(text, box, down), box=box) for text, box in rows])
    return out


def _inside(box, strip) -> bool:
    slack = .5 * (strip[2] - strip[0])
    return (strip[0] - slack <= box[0] and box[2] <= strip[2] + slack and strip[1] <= (box[1] + box[3]) / 2 <= strip[3])


def _words(text, box, down):
    """Each word at its share of the strip. ``down``: the row begins at the foot."""
    parts = text.split()
    total, at, words = sum(len(part) + 1 for part in parts) - 1, 0, []
    for part in parts:
        a, b = at / total, (at + len(part)) / total
        if down:
            a, b = 1 - b, 1 - a
        words.append(Word(part, (box[0], box[1] + a * (box[3] - box[1]), box[2], box[1] + b * (box[3] - box[1]))))
        at += len(part) + 1
    return words


def put_beside(lines, strips) -> None:
    """Each strip as a paragraph of its own, after a paragraph of the text to its right: the last one that ends beside or above the
    strip, best at the end of a sentence, since the last row of the page can go on over the leaf."""
    for rows in strips:
        left, _, right, foot = _around(row.box for row in rows)
        body = [i for i, line in enumerate(lines) if line.box and line.words and line.kind in ('text', 'verse', 'heading')]
        before = [i for i in body if lines[i].box[0] > (left + right) / 2]
        ends = [i for i in before if i + 1 == len(lines) or lines[i + 1].paragraph != lines[i].paragraph]
        beside = [i for i in ends if lines[i].box[3] <= foot + .02]
        closed = [i for i in beside if lines[i].text.rstrip('"״”\' ').endswith(('.', '?', '!'))]
        if before:
            at = (closed or beside or ends or before)[-1] + 1
        else:  # nothing at its right: before the text at its left
            at = body[0] if body else len(lines)
        lines[:] = _numbered([lines[:at], rows, lines[at:]])
