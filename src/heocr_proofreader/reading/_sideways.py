"""Type that stands on its side: large, such as a quotation printed upwards or downwards between two columns, or small along the edge
of a picture, such as the name of its photographer.

The page reading gives nothing of it, or scraps. Here its strip is found on the scan, turned upright and read."""
from __future__ import annotations

from statistics import median

from PIL import Image, ImageOps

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


def _upright(gray, block, recognize, grow=1):
    """What the rows of a block say when the page is turned to the right, and to the left: each a list in reading order."""
    crops = []
    for at, (left, top, right, bottom) in enumerate(block):
        before = (block[at - 1][2] + left) // 2 if at else left - 4  # not into the next row
        after = (right + block[at + 1][0] + 1) // 2 if at + 1 < len(block) else right + 4
        with gray.crop((max(before, left - 4), top - 6, min(after, right + 4), bottom + 6)) as crop:
            large = crop.resize((crop.width * grow, crop.height * grow), Image.Resampling.LANCZOS)
            clear = ImageOps.expand(ImageOps.autocontrast(large, cutoff=2), 12, 255)  # coloured type is pale for a reader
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


def _along_pictures(gray, lines, art):
    """Strips (pixels) of small letters under each other along the left or the right edge of a picture, with white at their other side."""
    width, height = gray.size
    rows = [line.box for line in lines if line.box and len(line.words) > 2 and line.box[2] - line.box[0] > 4 * (line.box[3] - line.box[1])]
    if len(rows) < 4:
        return []
    normal = median(box[3] - box[1] for box in rows) * height
    down, across = art.shape

    def picture(x, y):
        return 0 <= x < width and 0 <= y < height and bool(art[int(y * down / height), int(x * across / width)])

    letters = []
    for box, ink in _components(gray):
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if (ink > 4 and .2 * normal <= box[2] - box[0] <= .9 * normal and .1 * normal <= box[3] - box[1] <= .9 * normal
                and not picture(x, y) and picture(x - 2 * normal, y) != picture(x + 2 * normal, y)):
            letters.append(box)
    letters.sort(key=lambda box: box[1])
    found = []
    for at, first in enumerate(letters):
        middle = (first[0] + first[2]) / 2
        if any(a <= middle <= b and top <= first[1] < bottom for a, top, b, bottom in found):
            continue
        run, bottom = [first], first[3]
        for box in letters[at + 1:]:
            if box[1] - bottom > 1.2 * normal:
                break
            if abs((box[0] + box[2]) / 2 - middle) <= .3 * normal:
                run.append(box)
                bottom = max(bottom, box[3])
        strip = _around(run)
        wide = strip[2] - strip[0]
        if len(run) >= 7 and wide <= 1.2 * normal and strip[3] - strip[1] >= 5 * wide:
            beside = [box for box in letters if strip[1] <= box[1] < strip[3] and (0 < box[0] - strip[2] < .6 * normal or 0 < strip[0] - box[2] < .6 * normal)]
            if len(beside) <= .1 * len(run):
                found.append(strip)
    return found


def credits_beside(lines, image, recognize, art) -> list[list[Line]]:
    """The small type along the edge of a picture, each as a caption of its own. Names are in no list of words, so less of it has to be
    known than of a quotation, but nearly all of it is Hebrew letters: the grain of a drawing gives others."""
    if recognize is None or art is None or not art.any():
        return []
    out = []
    with image.convert('L') as gray:
        for strip in _along_pictures(gray, lines, art):
            grow = max(1, round(33 / (strip[2] - strip[0])))  # small letters are read well only when they are made larger
            texts = [side[0] for side in _upright(gray, [strip], recognize, grow)]
            down = _reads(texts[1]) > _reads(texts[0])
            text = texts[down]
            signs = [char for char in text if char.isalnum()]
            if len(text.split()) < 2 or len(signs) < 7 or sum('א' <= char <= 'ת' for char in signs) < .85 * len(signs) or _reads(text) < .3:
                continue
            box = tuple(value / size for value, size in zip(strip, gray.size * 2))
            lines[:] = [line for line in lines if not (line.box and _inside(line.box, box))]
            out.append([Line(_words(text, box, down), box=box, kind='caption')])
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


def _picture_by(strip, art):
    """The box of the picture at whose edge a strip stands, along the middle of the strip."""
    down, across = art.shape
    row = art[min(down - 1, int((strip[1] + strip[3]) / 2 * down))]
    a, b = int(strip[0] * across), min(across - 1, int(strip[2] * across))
    near = [x for step in range(1, max(2, across // 20)) for x in (a - step, b + step) if 0 <= x < across and row[x]]
    if not near:
        return None
    left = right = near[0]
    while left > 0 and row[left - 1]:
        left -= 1
    while right < across - 1 and row[right + 1]:
        right += 1
    column = art[:, (left + right) // 2]
    top = bottom = min(down - 1, int((strip[1] + strip[3]) / 2 * down))
    while top > 0 and column[top - 1]:
        top -= 1
    while bottom < down - 1 and column[bottom + 1]:
        bottom += 1
    return left / across, top / down, (right + 1) / across, (bottom + 1) / down


def _after_caption(lines, strip, art):
    """The place after the caption of the picture beside the strip: rows of it above, under or beside the picture."""
    if art is None or (picture := _picture_by(strip, art)) is None:
        return None
    own = [i for i, line in enumerate(lines) if line.kind == 'caption' and line.box and line.words
           and line.box[0] < picture[2] + .02 and picture[0] - .02 < line.box[2]
           and line.box[1] < picture[3] + .06 and picture[1] - .06 < line.box[3]]
    if not own:
        return None
    at = own[-1] + 1
    while at < len(lines) and lines[at].kind == 'caption' and lines[at].paragraph == lines[at - 1].paragraph:
        at += 1
    return at


def put_beside(lines, strips, art=None) -> None:
    """Each strip as a paragraph of its own, after a paragraph of the text to its right: the last one that ends beside or above the
    strip, best at the end of a sentence, since the last row of the page can go on over the leaf. The name of a photographer stands
    after the caption of the picture, if it has one."""
    for rows in strips:
        if rows[0].kind == 'caption' and (at := _after_caption(lines, rows[0].box, art)) is not None:
            lines[:] = _numbered([lines[:at], rows, lines[at:]])
            continue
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
