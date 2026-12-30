"""An opening quotation mark that stands low, „שלום", as in many older books. The readers give it as a straight one or leave it
out, but on the scan it can't be mistaken: two small strokes side by side on the foot of the line, right before the word."""
from __future__ import annotations

import re
from dataclasses import replace
from statistics import median

from heocr_proofreader.reading._coverage import ink_boxes

_START = re.compile(r"""([(\[]*)(["״”“'׳]*)(?=[א-ת])""")


def _two_strokes(gray, box):
    """A blot of the two strokes run together: most of its rows still show two."""
    import numpy as np

    with gray.crop(box) as crop:
        ink = np.asarray(crop, dtype=np.int16)
    ink = ink < (int(ink.min()) + int(ink.max())) / 2
    return np.mean(np.diff(ink, axis=1, prepend=False, append=False).sum(axis=1) == 4) >= .5


def _pairs(gray, own, letter, ground):
    """Two strokes of one size beside each other, low in the row, with nothing over them. In pale print the feet of a letter look the
    same, but its roof is over them. Two of a row of dots have a third beside them."""
    small = sorted(b for b in own if .25 * letter <= b[3] - b[1] <= .55 * letter)
    strokes = [b for b in small if .05 * letter <= b[2] - b[0] <= .45 * letter]
    pairs = [(b, b) for b in small if .4 * letter <= b[2] - b[0] and b[3] - b[1] >= .35 * letter and _two_strokes(gray, b)]
    pairs += [(a, b) for at, a in enumerate(strokes) for b in strokes[at + 1:]
              if -.12 * letter <= b[0] - a[2] <= .3 * letter
              and abs(a[1] - b[1]) <= .14 * letter and abs(a[3] - b[3]) <= .14 * letter]
    for a, b in pairs:
        middle, top = (a[1] + a[3] + b[1] + b[3]) / 4, min(a[1], b[1])
        others = [c for c in own if c not in (a, b)]
        if (.3 * letter <= b[2] - a[0] <= .7 * letter and .05 * letter <= ground - middle <= .32 * letter
                and not any(c[0] < b[2] - near and c[2] > a[0] + near and c[1] < top and c[3] > top - .7 * letter
                            and max(c[2] - c[0], tall) > .15 * letter for c in others
                            for tall in [c[3] - c[1]] for near in [(.1 if tall > .6 * letter else .02) * letter])
                and not any(abs(c[1] - a[1]) <= .14 * letter and abs(c[3] - a[3]) <= .14 * letter and c[2] - c[0] <= .45 * letter
                            and min(abs(c[0] - b[2]), abs(a[0] - c[2])) <= .5 * letter for c in others if a is not b)):
            yield a[0], b[2]


def low_quotes(gray, lines) -> None:
    """Give the words of these lines the low marks that stand before them in the scan."""
    width, height = gray.size
    tops = [line.box[1] for line in lines if line.box and len(line.words) > 1 and re.search('[א-ת]', line.text)]
    up = sum(after < before for before, after in zip(tops, tops[1:]))
    if up > max(2, .5 * (len(tops) - 1)):
        return  # it was read from the foot up: the scan is upside down, so what looks low is high
    for line in lines:
        if not line.box or line.kind == 'page_number' or not any(_START.match(word.text) for word in line.words):
            continue
        x0, y0, x1, y1 = line.box
        left, right, top, bottom = (x0 - .02) * width, (x1 + .02) * width, y0 * height, y1 * height
        high = bottom - top
        own = [b for b in ink_boxes(gray) if left <= (b[0] + b[2]) / 2 <= right and b[3] - b[1] < 1.3 * high
               and top - .15 * high <= (b[1] + b[3]) / 2 <= bottom + .15 * high]
        letters = [b for b in own if b[3] - b[1] >= .3 * high and b[2] - b[0] >= .45 * (b[3] - b[1])]
        if len(letters) < 3:
            continue
        letter = median(b[3] - b[1] for b in letters)
        for start, end in set(pair for b in letters for pair in _pairs(
                gray, [c for c in own if abs(c[0] - b[0]) <= 3 * letter], letter,
                median(c[3] for c in letters if abs(c[0] - b[0]) <= 3 * letter))):
            if not any(b[3] - b[1] >= .4 * letter and -.1 * letter <= start - b[2] <= .6 * letter for b in own):
                continue  # nothing is printed right after it
            near = [(abs((start + end) / 2 - word.box[2] * width), at) for at, word in enumerate(line.words) if word.box]
            away, at = min(near, default=(letter, 0))
            found = _START.match(line.words[at].text) if near and away < letter else None
            if found:
                word = line.words[at]
                a, b = found.end(1), found.end()

                def seen(values, top):  # the scan is sure of the mark; the letters keep their own scores
                    return (*values[:a], top, *values[b:]) if len(values) == len(word.text) else values

                line.words[at] = replace(word, text=found[1] + '„' + word.text[b:],
                                         letter_sure=seen(word.letter_sure, 1.), letter_margins=seen(word.letter_margins, 100.))
