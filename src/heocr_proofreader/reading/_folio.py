"""Find the printed page number on the scan itself.

The ordinary page reading often takes "— 11 —" for a word, or joins the number to the running title. Here the place
comes from the ink: a short group of digits, alone in the first or the last row, or at the outer end of a running title.
Only that group is then read.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import reduce

from PIL import Image

from heocr_proofreader.model import Box
from heocr_proofreader.reading._coverage import _components, _union

TOP, BOTTOM = .18, .87


@dataclass
class Folio:
    digits: Box  # only the number
    place: Box  # the number with the dashes or ornaments around it
    title: Box | None = None  # the running title in the same row
    framed: bool = False  # between two dashes
    print: Image.Image | None = None  # the digits in black on white, when they stand on a dark disc


def _letter_height(gray: Image.Image, normal: float) -> float:
    """The height of an ordinary letter. A row's box also holds its points and, on a tilted page, its slope."""
    width, height = gray.size
    with gray.crop((round(.3 * width), round(.25 * height), round(.7 * width), round(.55 * height))) as crop:
        letters = sorted((b[3] - b[1], ink) for b, ink in _components(crop)
                         if .15 * normal * height <= b[3]-b[1] <= 1.1 * normal * height
                         and b[2]-b[0] <= 3 * (b[3]-b[1]))
    low, high, half = .30 * normal * height, .75 * normal * height, .75 * sum(ink for _, ink in letters)
    for size, ink in letters:
        half -= ink
        if half <= 0:
            return min(high, max(low, size))
    return .55 * normal * height


def _rows(parts, letter):
    """Ink that shares a height, from top to bottom."""
    rows = []
    for box in sorted(parts, key=lambda b: b[1]):
        if rows and box[1] < rows[-1][1] - .2 * letter:
            rows[-1][0].append(box)
            rows[-1][1] = max(rows[-1][1], box[3])
        else:
            rows.append([[box], box[3]])
    return [boxes for boxes, _ in rows]


def _groups(boxes, letter):
    groups = []
    for box in sorted(boxes):
        # A dash stands closer to its number than one word to the next.
        dash = groups and any(b[2]-b[0] >= 2.5 * (b[3]-b[1]) and b[3]-b[1] <= .4 * letter for b in (box, groups[-1]))
        if groups and box[0] - groups[-1][2] <= (.35 if dash else .75) * letter:
            groups[-1] = _union(groups[-1], box)
        else:
            groups.append(box)
    return groups


def _number_like(box, letter):
    wide, high = box[2] - box[0], box[3] - box[1]
    return .5 * letter <= high <= 2.1 * letter and .15 * high <= wide <= 4.2 * high


def _alone(groups, letter, width):
    """A number near the middle of the page, with nothing else in its row but one sign on each side."""
    for box in groups:
        left, top, right, bottom = box
        if not _number_like(box, letter) or abs((left + right) / 2 - width / 2) > .18 * width:
            continue
        near, far = [], []
        for other in groups:
            if other is not box:
                (near if max(left - other[2], other[0] - right) <= .09 * width else far).append(other)
        if any(other[3] - other[1] > .55 * (bottom - top) for other in far):
            continue  # More letters in the row.
        before = max((other for other in near if other[2] <= left), key=lambda b: b[2], default=None)
        after = min((other for other in near if other[0] >= right), key=lambda b: b[0], default=None)
        if not near:
            return box, box, False
        if (before and after and abs((left - before[2]) - (after[0] - right)) <= 1.2 * letter
                and max(before[2]-before[0], after[2]-after[0]) <= .075 * width
                and abs((before[2]-before[0]) - (after[2]-after[0])) <= letter):
            bars = all(b[2]-b[0] >= 2.5 * (b[3]-b[1]) for b in (before, after))
            return box, reduce(_union, (before, after), box), bars
    return None


def _beside_title(groups, letter, width):
    """A number at the outer end of a row whose other letters stand in the middle."""
    solid = [b for b in groups if b[3]-b[1] >= .45 * letter]
    if len(solid) < 2:
        return None
    for box, rest in ((solid[0], solid[1:]), (solid[-1], solid[:-1])):
        title = reduce(_union, rest)
        if (_number_like(box, letter) and box[2] - box[0] <= .10 * width
                and abs((box[0] + box[2]) / 2 - width / 2) > .24 * width
                and max(title[0] - box[2], box[0] - title[2]) >= .045 * width
                and abs((title[0] + title[2]) / 2 - width / 2) < .18 * width
                and 2 * letter < title[2] - title[0] < .43 * width):
            return box, title
    return None


def _on_disc(gray, parts, letter):
    """A number on a dark or coloured disc, alone in its row. The disc is one piece of ink, and its digits are not seen apart from it."""
    import numpy as np

    page = np.asarray(gray, dtype=np.int16)
    paper = np.percentile(page, 75)
    for left, top, right, bottom in parts:
        wide, high = right - left, bottom - top
        if not (2 * letter <= high <= 7 * letter and .85 <= wide / high <= 1.18) or any(
                min(bottom, b[3]) - max(top, b[1]) > .3 * letter and b[3] - b[1] > .45 * letter
                and max(left - b[2], b[0] - right) > -.1 * wide and max(left - b[2], b[0] - right) < 4 * letter for b in parts):
            continue
        own = page[top:bottom, left:right]
        down, across = np.ogrid[-1:1:high * 1j, -1:1:wide * 1j]
        far = np.sqrt(down * down + across * across)
        rim = own[(far > .75) & (far < .9)]
        ground = np.median(rim)
        if ground > paper - 25 or np.mean(abs(rim - ground) < 30) < .8 or np.median(own[far > 1.15]) < (paper + ground) / 2:
            continue  # no even disc on white paper
        signs = {}
        for sign in (1, -1):  # black digits, or white ones
            ink = (sign * (ground - own) > 40) & (far < .75)
            if ink.sum() >= .1 * letter * letter:
                signs[sign] = ink
        if not signs:
            continue
        sign, ink = max(signs.items(), key=lambda item: item[1].sum())
        rows, cols = np.nonzero(ink.any(axis=1))[0], np.nonzero(ink.any(axis=0))[0]
        box = left + int(cols[0]), top + int(rows[0]), left + int(cols[-1]) + 1, top + int(rows[-1]) + 1
        if not _number_like(box, letter):
            continue
        deep = max(40, np.percentile(sign * (ground - own)[ink], 80))
        clear = np.where(far < .75, 255 - np.clip(sign * (ground - own) / deep, 0, 1) * 255, 255).astype(np.uint8)
        clear = Image.fromarray(clear).crop((box[0] - left - 1, box[1] - top - 2, box[2] - left + 1, box[3] - top + 2))
        return box, (left, top, right, bottom), clear
    return None


def find_folios(gray: Image.Image, normal: float, spacing: float) -> list[Folio]:
    """Where a page number may stand, the top of the page first. The caller reads the digits."""
    width, height = gray.size
    if normal * height < 8:
        return []
    letter = _letter_height(gray, normal)
    found = []
    for start, end in ((0, round(TOP * height)), (round(BOTTOM * height), height)):
        with gray.crop((0, start, width, end)) as crop:
            parts = [b for b, ink in _components(crop) if ink >= max(6, .03 * letter * letter)
                     and b[0] > .01 * width and b[2] < .99 * width]
        rules = [b for b in parts if b[2]-b[0] >= max(.05 * width, 8 * (b[3]-b[1]))]
        # A long printed line must not tie the running title to the text below it.
        rows = _rows([b for b in parts if b[2]-b[0] < .16 * width and b[3]-b[1] <= 4 * letter
                      and not (b in rules and not any(abs((b[1]+b[3]) - (o[1]+o[3])) < letter
                                                      for o in parts if o is not b and o not in rules))], letter)
        if start:
            rows.reverse()

        def on_page(box, start=start):
            return box[0] / width, (start + box[1]) / height, box[2] / width, (start + box[3]) / height

        with gray.crop((0, start, width, end)) as crop:
            hit = _on_disc(crop, parts, letter)
        if hit and (start + hit[1][1] > .9 * height if start else hit[1][3] < .1 * height):
            found.append(Folio(on_page(hit[0]), on_page(hit[1]), print=hit[2]))
            continue
        for row in rows[:8]:
            groups = _groups(row, letter)
            if hit := _alone(groups, letter, width):
                box, place, bars = hit
                ruled = any(b[2]-b[0] <= .16 * width and 0 <= b[1] - box[3] <= 1.5 * letter
                            and b[0] <= (box[0] + box[2]) / 2 <= b[2] for b in rules)
                clear = all(abs(reduce(_union, other)[1] - box[1]) > 1.35 * spacing * height
                            for other in rows if other is not row and len(_groups(other, letter)) > 1)
                if place != box or ruled or clear:
                    found.append(Folio(on_page(box), on_page(place), framed=bars))
                    break
            if hit := _beside_title(groups, letter, width):
                found.append(Folio(on_page(hit[0]), on_page(hit[0]), on_page(hit[1])))
                break
            if sum(b[3]-b[1] >= .5 * letter for b in row) > 8:
                break  # The text itself begins here.
    return found
