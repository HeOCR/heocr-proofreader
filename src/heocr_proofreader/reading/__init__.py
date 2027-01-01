"""Local heocr readers and scan-based line layout."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import queue
import re
import stat
import statistics
import threading
from bisect import bisect_left
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from difflib import SequenceMatcher
from functools import lru_cache
from inspect import signature
from itertools import groupby
from pathlib import Path

from PIL import Image, ImageOps

from heocr_proofreader import boxed
from heocr_proofreader.layout_marks import note_start
from heocr_proofreader.layout_stanzas import poem_groups
from heocr_proofreader.model import Box, Line, Reading, Word, another_block
from heocr_proofreader.parts import PageJob, Progress, Reader
from heocr_proofreader.reading._apart import over_each_other, part_page, pictures, without_pictures
from heocr_proofreader.reading._coverage import _components, recover
from heocr_proofreader.reading._flow import ends_short, join_pieces, order_columns, prose_in_columns, prose_round_a_picture, ragged_prose, split_rows, wide_prose
from heocr_proofreader.reading._foot import foot_row
from heocr_proofreader.reading._halves import verse_in_halves, without_poems
from heocr_proofreader.reading._folio import _letter_height, find_folios
from heocr_proofreader.reading._initials import find_initials, join_first, join_initials
from heocr_proofreader.reading._low_quotes import low_quotes
from heocr_proofreader.reading._note_marks import add_note_marks
from heocr_proofreader.reading._shared_calls import share_calls
from heocr_proofreader.reading._sideways import credits_beside, put_beside, sideways
from heocr_proofreader.reading._tables import covered, put_back, table_rows, without_doubles
from heocr_proofreader.reading._titled import first_rows, second_rows
from heocr_proofreader.reading._type import SQUARE, Print, coloured, differ
from heocr_proofreader.reading._under import under_pictures

RESOURCES = Path(__file__).resolve().parent.parent / 'resources'
os.environ['HEOCR_MODELS'] = str(RESOURCES / 'models')
if (RESOURCES / 'tessdata').is_dir():
    os.environ['TESSDATA_PREFIX'] = str(RESOURCES / 'tessdata')


def tesseract() -> str | None:
    for name in ('tesseract', 'tesseract.exe'):
        if (RESOURCES / 'tesseract' / name).is_file():
            return str(RESOURCES / 'tesseract' / name)
    return os.environ.get('HEOCR_PROOFREADER_DEV_TESSERACT')


def spread_words(text: str, box: Box) -> list[Word]:
    words = text.split()
    total = sum(len(w) for w in words) + .6 * max(0, len(words) - 1)
    x0, y0, x1, y1 = box
    out, at = [], 0.0
    for word in words:
        out.append(Word(word, (x1 - (at + len(word)) / total * (x1 - x0), y0, x1 - at / total * (x1 - x0), y1)))
        at += len(word) + .6
    return out


def word_places(text: str, box: Box, image: Image.Image) -> list[Word]:
    """Find word-sized runs of ink; fall back when gaps are ambiguous."""
    words = text.split()
    if not words:
        return []
    width, height = image.size
    x0, y0, x1, y1 = box
    left, right = max(0, int(x0 * width)), min(width, round(x1 * width))
    top, bottom = max(0, int(y0 * height)), min(height, round(y1 * height))
    if right <= left or bottom <= top:
        return spread_words(text, box)
    with image.crop((left, top, right, bottom)) as part, part.convert('L') as crop, \
            crop.point([255 if value < 180 else 0 for value in range(256)]) as dark:
        ink = [bool(value) for value in dark.getprojection()[0]]
    gaps, start = [], None
    for x, filled in enumerate(ink + [True]):
        if not filled and start is None:
            start = x
        elif filled and start is not None:
            if start > 0 and x < len(ink):
                gaps.append((start, x))
            start = None
    # Word gaps must be significantly wider than inter-letter gaps.
    minimum = max(2, round((bottom - top) * .16))
    gaps = [g for g in gaps if g[1] - g[0] >= minimum]
    if len(gaps) != len(words) - 1:
        return spread_words(text, box)
    boundaries = [0] + [round((a + b) / 2) for a, b in gaps] + [right - left]
    places = []
    for i, word in enumerate(words):
        a, b = boundaries[-2-i], boundaries[-1-i]
        places.append(Word(word, ((left + a) / width, y0, (left + b) / width, y1), exact=True))
    return places


def _attach_confidence(line: Line, source) -> None:
    """Use whole-word offsets, after layout has populated the final word boxes."""
    records = getattr(source, 'words', None)
    if not records:
        return
    spans = list(re.finditer(r'\S+', source.text))
    if [span.group() for span in spans] != [word.text for word in line.words]:
        return
    by_span = {(record['start'], record['end']): record for record in records}

    def scores(record, name, length):
        values = record.get(name, ())
        if len(values) == length and all(type(v) in (int, float) and 0 <= v <= 100 for v in values):
            return tuple(values)
        return ()

    for word, span in zip(line.words, spans):
        record = by_span.get(span.span())
        if not record or record.get('text') != word.text:
            continue
        score = record.get('confidence')
        if type(score) in (int, float) and 0 <= score <= 100:
            word.sure = score / 100
        word.letter_sure = tuple(value / 100 for value in scores(record, 'letter_confidences', len(word.text)))
        word.letter_margins = scores(record, 'letter_margins', len(word.text))
        alternative = record.get('alternative')
        if isinstance(alternative, str) and re.fullmatch(r'\S+', alternative) and alternative != word.text:
            word.alternative = alternative


MarginText = tuple[str, float]
_NUMBER = re.compile(r"""(?:\d{1,4}|[א-ת][׳']|[א-ת]{1,3}[״"][א-ת])""")


def _margin_text(line: Line) -> MarginText | None:
    if not line.box or line.kind not in ('text', 'running_head'):
        return None
    left, top, right, bottom = line.box
    if (top >= .13 and bottom <= .90) or right - left > .36 or len(line.words) > 5:
        return None
    words = line.text.split()
    if words and _NUMBER.fullmatch(words[0]):
        words.pop(0)
    if words and _NUMBER.fullmatch(words[-1]):
        words.pop()
    text = ' '.join(words)
    return (text, (top + bottom) / 2) if text else None


def _matches_margin(candidate: MarginText, other: MarginText) -> bool:
    text, y = candidate
    previous, previous_y = other
    if abs(y - previous_y) > .025:
        return False
    return text == previous or (min(len(text), len(previous)) >= 8
                                and SequenceMatcher(None, text, previous).ratio() >= .87)


def _ink(image, box):
    left, top, right, bottom = box
    with image.crop((round(left * image.width), round(top * image.height),
                     round(right * image.width), round(bottom * image.height))) as crop:
        return crop.point([255 if value < 135 else 0 for value in range(256)], '1')


def _gray_crop(gray, box):
    return gray.crop(tuple(round(value * size) for value, size in zip(box, gray.size * 2)))


def _framed_folio(line, gray):
    left, top, right, bottom = line.box
    if right - left > .22 or abs((left + right) / 2 - .5) > .18:
        return False
    match = re.fullmatch(r"[-–—−]+\s*(.*?)\s*[-–—−]+", line.text)
    if match:
        return bool(_NUMBER.fullmatch(match[1]))
    if not _NUMBER.fullmatch(line.text):
        return False
    with _gray_crop(gray, line.box) as crop:
        rules = [b for b, _ in _components(crop)
                 if b[2]-b[0] >= max(.12 * crop.width, 2.8 * (b[3]-b[1]))]
        return (any(b[2] <= .37 * crop.width for b in rules)
                and any(b[0] >= .63 * crop.width for b in rules))


def _rule_line(line, gray, normal):
    """Whether a row holds nothing but a printed horizontal line, such as the one below a running title."""
    left, top, right, bottom = line.box
    if right - left < .04 or bottom - top > .6 * normal or sum(char.isalnum() for char in line.text) > 4:
        return False
    width, height = gray.size
    start = max(0, top - normal)
    # Paper above and below tells the line from its background.
    with _gray_crop(gray, (max(0, left - .005), start, min(1, right + .005), min(1, bottom + normal))) as crop:
        parts = [box for box, _ in _components(crop)
                 if (top - start) * height - 2 <= (box[1] + box[3]) / 2 <= (bottom - start) * height + 2]
    flat = [b for b in parts if b[2]-b[0] >= max(8, 4 * (b[3]-b[1])) and b[3]-b[1] <= .4 * normal * height]
    return (sum(b[2]-b[0] for b in flat) >= .45 * (right - left) * width
            and not any(b[3]-b[1] >= .3 * normal * height for b in parts if b not in flat))


def _drawn(gray, box):
    """Whether the ink is a drawing. Leaves and tendrils cross every row and column more often than the strokes of any
    letter do, in large type and with a bracket or a dash, too."""
    import numpy as np

    with _gray_crop(gray, box) as crop:
        if min(crop.size) < 12:
            return False
        # A small copy fills the holes of worn print, which would count as strokes.
        with crop.resize((max(1, round(crop.width * 40 / crop.height)), 40), Image.Resampling.BOX) as small:
            page = np.asarray(small if crop.height > 40 else crop, dtype=np.int16)
    ink = page < np.percentile(page, 85) - 60
    rows, columns = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
    if not len(rows):
        return False
    ink = ink[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1].astype(np.int8)
    down, across = ((np.diff(part, axis=0, prepend=0) == 1).sum(axis=0) for part in (ink, ink.T))
    return down.mean() >= 2.95 and np.percentile(across, 90) >= 5


def _shadow(gray, box, tall=False):
    """Whether the box holds a dark band, not print: the shadow of a binding or the edge of the leaf, which would otherwise be
    offered as a line that was not read. Each dark row of print, or of a large letter, crosses strokes with two sharp edges
    each; a band has a seam at most. Most of a flat band is dark; a tall shadow may instead fade from the paper into the dark,
    passing through grey, where print is ink on paper with little grey between."""
    import numpy as np

    with _gray_crop(gray, box) as crop:
        if min(crop.size) < 6:
            return False
        page = np.asarray(crop, dtype=np.int16)
    dark = (page < 110).any(axis=1)
    if dark.mean() < .5 or np.percentile((np.abs(np.diff(page[dark], axis=1)) > 40).sum(axis=1), 75) > 2:
        return False
    if page.mean() < 120 and (page < 110).mean() > .5:
        return True
    return tall and (page < 160).mean() >= .25 and ((page > 110) & (page < 200)).mean() >= .15


def _speck(line, lines, gray, normal):
    """Whether a row is too small or too odd to be print: dirt, a dot, a piece of the next leaf, a small drawing.

    A dropped row is gone without a sign, so a mark that could be a letter stays: "א.", "—ד—", a large initial."""
    left, top, right, bottom = line.box
    height, signs = bottom - top, sum(char.isalnum() for char in line.text)
    if line.words and not signs and any(
            other is not line and other.box and len(other.words) > 1 and other.box[1] < (top + bottom) / 2 < other.box[3] + .2 * normal
            and (-.01 < left - other.box[2] < .025 or -.01 < other.box[0] - right < .025) for other in lines):
        return False  # The full stop or the dash of the row beside it.
    if height < .3 * normal and signs <= 3:
        return True
    if not line.words:
        return _shadow(gray, line.box, tall=height > 3 * normal)
    if right - left < .06 and height < .7 * normal and not re.search(r'''[^\s.,:;'"׳״`]''', line.text):
        return True
    if signs > 3:
        return False
    if bottom >= .995 and right - left < .15:  # cut off by the lower edge of the scan
        with _gray_crop(gray, (left, 1 - 2.5 / gray.height, right, 1)) as edge:
            if edge.size[0] and edge.size[1] and edge.getextrema()[0] < 120:
                return True
    if height > 6 * normal and (right - left) * gray.width < .5 * height * gray.height:
        return True  # upright, such as the shadow of a binding
    return signs <= 2 and height > 1.2 * normal and _drawn(gray, line.box)


def _dirt(line, gray, letter, ink):
    """Whether a row of no more than three signs is only dirt: every speck is much lower than a letter, or it is much paler
    than the print of this page. ``letter`` is a letter's height in pixels, ``ink`` how much darker than its paper the print is.
    Three stars or dots are all of one size and as dark as the print, and stay."""
    import numpy as np

    if sum(char.isalnum() for char in line.text) > 3 or line.words and not any(char.isalnum() for char in line.text):
        return False
    with _gray_crop(gray, line.box) as crop:
        if min(crop.size) < 3:
            return False
        parts = [box for box, count in _components(crop) if count >= 3]
        page = np.asarray(crop, dtype=np.int16)
    if not parts:  # a shadow or a rule: others decide. But where signs were read, a mark too pale to be seen as one is a stain
        return bool(line.words) and float(np.percentile(page, 90) - np.percentile(page, 3)) < .4 * ink
    heights = [box[3] - box[1] for box in parts]
    if max(heights) < .42 * letter:
        darkest = min(page[top:bottom, left:right].min() for left, top, right, bottom in parts)
        return not (2 <= len(parts) <= 7 and min(heights) >= .7 * max(heights)) or np.percentile(page, 90) - darkest < .4 * ink
    tall = [page[top:bottom, left:right] for left, top, right, bottom in parts if bottom - top >= .42 * letter]
    return max(np.percentile(page, 90) - np.percentile(part, 10) for part in tall) < .4 * ink


def _print_ink(gray, lines):
    """How much darker than its paper the print of these rows is."""
    import numpy as np

    marks = []
    for line in lines:
        with _gray_crop(gray, line.box) as crop:
            if min(crop.size) >= 3:
                marks.append(float(np.subtract(*np.percentile(np.asarray(crop), (90, 3)))))
    return statistics.median(marks) if marks else 0


def _ornament_line(line, gray, normal):
    # Short OCR guesses can cover either a whole flourish or a small piece of it.
    if sum(char.isalnum() for char in line.text) > 3:
        return False
    left, top, right, bottom = line.box
    if not line.words and bottom - top > 3 * normal:
        return False  # The recovery box can enclose a whole paragraph.
    width, height = gray.size
    if line.text.isdecimal() and right - left >= .12:
        with _gray_crop(gray, line.box) as crop:
            letters = [b for b, _ in _components(crop) if b[3]-b[1] >= .45 * crop.height]
            if len(letters) == 1 and letters[0][2]-letters[0][0] >= max(.78 * crop.width, 6 * crop.height):
                return True

    x = (left + right) / 2
    if not .30 <= x <= .70:
        return False
    letter = max(6, .68 * normal * height)
    xpad = max(.075, 3 * letter / width)
    ypad = letter / height
    area = (max(.18, left - xpad), max(0, top - ypad), min(.82, right + xpad), min(1, bottom + ypad))
    with _gray_crop(gray, area) as crop:
        # A solid bar is a dash beside a mark in large type.
        strokes = [b for b, ink in _components(crop) if b[2]-b[0] >= 2.0 * letter and b[3]-b[1] >= .50 * letter
                   and ink < .75 * (b[2]-b[0]) * (b[3]-b[1])]
    if len(strokes) < 2 or all(b[2]-b[0] < 1.4 * (b[3]-b[1]) for b in strokes):
        return False
    a, b = min(box[0] for box in strokes), max(box[2] for box in strokes)
    y0, y1 = min(box[1] for box in strokes), max(box[3] for box in strokes)
    if (any(char.isalnum() for char in line.text) and a >= (left - area[0]) * width - letter
            and b <= (right - area[0]) * width + letter):
        return _drawn(gray, line.box)  # The row holds all of it, so it can be a mark in large type with its dashes.
    centre = (x - area[0]) * width
    # A clear gap for a short caption inside a decorated frame is still text.
    approaches_centre = any(box[0] - .75 * letter <= centre <= box[2] + .75 * letter for box in strokes)
    return (b - a >= 4.5 * letter and a < centre < b and approaches_centre
            and (top - area[1]) * height <= y1 + .45 * letter
            and (bottom - area[1]) * height >= y0 - .45 * letter)


def _read_margin_crops(gray, recognize, boxes, clear=None):
    with ExitStack() as stack:
        padded = []
        for left, top, right, bottom in boxes:
            w, h = gray.size
            crop = clear or stack.enter_context(gray.crop((round(left*w)-1, round(top*h)-2,
                                                           round(right*w)+1, round(bottom*h)+2)))
            enlarged = stack.enter_context(crop.resize((round(44*crop.width/crop.height), 44)))
            padded.append(stack.enter_context(ImageOps.expand(enlarged, border=8, fill=255)))
        try:
            return [(answer or '').strip() for answer in recognize(padded)]
        except Exception:
            return []


def _framed_margin(gray, area, normal):
    """Locate a short group of upright glyphs between two horizontal bars."""
    if area[3] - area[1] < normal:
        return None
    width, height = gray.size
    letter = normal * height
    with _gray_crop(gray, area) as crop:
        parts = [box for box, _ in _components(crop)]
    bars = sorted(box for box in parts if .012 * width <= box[2] - box[0] <= .07 * width
                  and box[2] - box[0] >= 4 * (box[3] - box[1]))
    frames = []
    x0, y0 = round(area[0] * width), round(area[1] * height)

    def page_box(left, top, right, bottom):
        return ((x0 + left) / width, (y0 + top) / height, (x0 + right) / width, (y0 + bottom) / height)

    for i, left in enumerate(bars):
        for right in bars[i+1:]:
            if (not .025 * width <= right[0] - left[2] <= .13 * width
                    or abs(left[1] - right[1]) > .22 * letter):
                continue
            middle = [box for box in parts if left[2] < box[0] and box[2] < right[0]
                      and left[1] - .75 * letter <= box[1] <= left[1] + .25 * letter
                      and box[3] <= left[3] + .4 * letter]
            upright = [box for box in middle if .34 * letter <= box[3] - box[1] <= 1.15 * letter
                       and box[2] - box[0] <= box[3] - box[1]]
            if not 1 <= len(upright) <= 4 or len(middle) > 2 * len(upright) + 1:
                continue
            top = min(left[1], right[1], *(box[1] for box in middle))
            bottom = max(left[3], right[3], *(box[3] for box in middle))
            frames.append((page_box(left[0], top, right[2], bottom),
                           page_box(min(box[0] for box in middle), top, max(box[2] for box in middle), bottom)))
    return frames[0] if len(frames) == 1 else None


def _split_folio(line, gray, recognize=None):
    """Separate a compact outside folio across an actual gap in the ink."""
    left, top, right, bottom = line.box
    if (top >= .15 and bottom <= .90) or not 1 <= len(line.words) <= 9:
        return None
    number = next((word for word in (line.words[0], line.words[-1]) if _NUMBER.fullmatch(word.text)), None)
    title_words = [word for word in line.words if word is not number]
    if number is None:
        for edge in (0, -1):
            word = line.words[edge]
            joined = re.fullmatch(r"(.+?)([0-9]{1,4})" if edge == -1 else r"([0-9]{1,4})(.+)", word.text)
            if joined:
                title, folio = joined.groups()[::1 if edge == -1 else -1]
                if any('א' <= char <= 'ת' for char in title):
                    title_words[edge] = Word(title)
                    number = Word(folio)
                    break
    narrow_title = right - left <= .35 and abs((left + right) / 2 - .5) < .18
    if number is None:
        if recognize is None:
            return None
        if narrow_title:
            left, right = .025, .975
    elif not title_words:
        return None
    with _ink(gray, (left, top, right, bottom)) as mask:
        columns = mask.getprojection()[0]
    active = [i for i, ink in enumerate(columns) if ink]
    if not active or len(columns) < 2:
        return None
    for last, first in sorted(zip(active, active[1:]), key=lambda gap: gap[0] - gap[1]):
        if (first - last) / gray.width < max(.045, bottom - top):
            break
        left_box = (left + active[0] / gray.width, top, left + (last + 1) / gray.width, bottom)
        right_box = (left + first / gray.width, top, left + (active[-1] + 1) / gray.width, bottom)
        for folio, title in ((left_box, right_box), (right_box, left_box)):
            if (folio[2] - folio[0] < .10 and abs((folio[0] + folio[2]) / 2 - .5) > .24
                    and abs((title[0] + title[2]) / 2 - .5) < .18 and title[2] - title[0] < .43):
                if number is None:
                    if title[2] < line.box[0] or title[0] > line.box[2]:
                        continue
                    boxes = [folio] if narrow_title else [folio, title]
                    words = _read_margin_crops(gray, recognize, boxes)
                    if len(words) != len(boxes) or not _NUMBER.fullmatch(words[0]):
                        continue
                    heading = line
                    if not narrow_title:
                        if not any('א' <= char <= 'ת' for char in words[1]):
                            continue
                        heading = Line([Word(word) for word in words[1].split()], box=title)
                    return [heading, Line([Word(words[0])], 'page_number', folio)]
                return [Line(title_words, box=title),
                        Line([number], 'page_number', folio)]
    return None


_LABEL = re.compile(r"[א-ת]{2,}[׳':.]?")
_PAGE_LABELS = ('עמוד', "עמ'", 'עמ׳')
_NUMBERED = {*_PAGE_LABELS, 'דף', 'גליון', 'גיליון', 'חוברת', 'כרך', 'שנה', 'מספר', "מס'", 'מס׳', 'נומר', 'נומער'}
_IN_LETTERS = re.compile(r"""(?:[א-ת][׳']|[א-ת]{1,3}(?:[״"]|[׳']{2})[א-ת])[.,]?""")


def _labelled(words) -> bool:
    """A name and its number: עמוד 6, גליון 11. A number in letters, as in גליון י״א, only after a word that has numbers."""
    if len(words) != 2 or not _LABEL.fullmatch(words[0].text):
        return False
    return bool(re.fullmatch(r'[0-9]{1,4}[.,]?', words[1].text)
                or words[0].text.rstrip(':.') in _NUMBERED and _IN_LETTERS.fullmatch(words[1].text))


def _head_cells(line, gray, normal, isolated=False):
    """Cut a periodical's head (עמוד 6, the title, גליון 11) at its wide blanks. The readers join its parts in any way.

    A number stays with the word before it: that word tells the number of the page from the number of the issue. In a
    row that stands alone, one of the two numbers may have no word."""
    left, top, right, bottom = line.box
    words = line.words
    if (top >= .15 and bottom <= .90) or not 3 <= len(words) <= 9 or not (_labelled(words[:2]) or _labelled(words[-2:])):
        return None
    with _ink(gray, line.box) as mask:
        runs = []
        for x, ink in enumerate(mask.getprojection()[0]):
            if not ink:
                continue
            if runs and x - runs[-1][1] < .12 * gray.width:
                runs[-1][1] = x + 1
            else:
                runs.append([x, x + 1])
    # The box of a whole head on a tilted or speckled scan is taller than its letters.
    height = min(bottom - top, normal) * gray.height
    places = [(left + a / gray.width, top, left + b / gray.width, bottom) for a, b in reversed(runs) if b - a >= .3 * height]

    def outer(box, own):
        # Digits and room for a word more: the word stands beside them, not across the blank.
        return (abs((box[0] + box[2]) / 2 - .5) > .24 and box[2] - box[0] < .16
                and (box[2] - box[0]) * gray.width > .6 * (len(own[1].text) + 1) * height)

    def middle(box):
        return abs((box[0] + box[2]) / 2 - .5) < .18 and box[2] - box[0] < .43

    def bare(box, own):
        return (isolated and _NUMBER.fullmatch(own[0].text) and abs((box[0] + box[2]) / 2 - .5) > .24
                and (box[2] - box[0]) * gray.width <= .6 * (len(own[0].text) + 1) * height)

    def end(box, two, one):
        return two if _labelled(two) and outer(box, two) else one if bare(box, one) else []

    if len(places) == 3:
        first, last = end(places[0], words[:2], words[:1]), end(places[2], words[-2:], words[-1:])
        parts = [first, words[len(first):len(words) - len(last)], last]
        if not (all(parts) and len(first) + len(last) > 2 and middle(places[1])):
            return None
    elif len(places) == 2 and _labelled(words[:2]) and outer(places[0], words[:2]) and middle(places[1]):
        parts = [words[:2], words[2:]]
    elif len(places) == 2 and _labelled(words[-2:]) and outer(places[1], words[-2:]) and middle(places[0]):
        parts = [words[:-2], words[-2:]]
    else:
        return None
    return [Line(part, box=box) for part, box in zip(parts, places)]


def _at_side(line):
    return abs((line.box[0] + line.box[2]) / 2 - .5) > .24 and line.box[2] - line.box[0] < .16


def _head_apart(peers):
    """Whether the row is a head whose three parts were read as three lines: a number at each side, the title between them."""
    if len(peers) != 3:
        return False
    first, title, last = sorted(peers, key=lambda line: -line.box[2])
    sides = first, last
    return (any(_labelled(line.words) for line in sides)
            and all(_labelled(line.words) or (len(line.words) == 1 and _NUMBER.fullmatch(line.text)) for line in sides)
            and all(map(_at_side, sides))
            and abs((title.box[0] + title.box[2]) / 2 - .5) < .18 and title.box[2] - title.box[0] < .43)


def _head_pages(row):
    """The parts of a head that hold the page's number: the one that says so, or else a number without a word."""
    said = [part for part in row if _labelled(part.words) and part.words[0].text in _PAGE_LABELS]
    return said or [part for part in row if len(part.words) == 1 and _NUMBER.fullmatch(part.text)]


def _head_row(lines, peers, gray, normal, isolated):
    """The parts of a head, put together in ``lines`` from right to left, or None when no line of the row has such parts."""
    cells = {id(line): parts for line in peers if (parts := _head_cells(line, gray, normal, isolated))}
    if not cells and isolated:  # the page's number alone, joined to the title, and the issue's number apart
        cells = {id(line): parts for line in peers if (parts := _split_folio(line, gray))}
        if not _head_apart([part for line in peers for part in cells.get(id(line), [line])]):
            return None
    elif not cells:
        return None
    row = sorted((part for line in peers for part in cells.get(id(line), [line])), key=lambda part: -part.box[2])
    own = {id(line) for line in peers}
    at = next(i for i, line in enumerate(lines) if id(line) in own)
    lines[at:] = [*row, *(line for line in lines[at:] if id(line) not in own)]
    return row


def _without_folio(line, folio, title_read):
    """The words of a running title, without the number or whatever the reader made of it."""
    words = line.text.split()
    if len(words) < 2 or line.box[0] >= folio.digits[2] or line.box[2] <= folio.digits[0]:
        return words, ''
    at_start = folio.digits[0] > folio.title[0]
    edge, rest = (words[0], words[1:]) if at_start else (words[-1], words[:-1])
    if found := re.fullmatch(r'[^0-9א-ת]*([0-9]{1,4})[^0-9א-ת]*', edge):
        return rest, found[1]
    joined = re.fullmatch(r'([0-9]{1,4})([א-ת].*)' if at_start else r'(.*[א-ת])([0-9]{1,4})', edge)
    if joined:
        number, word = joined.groups() if at_start else joined.groups()[::-1]
        return [word, *rest] if at_start else [*rest, word], number
    def like(parts):
        return SequenceMatcher(None, title_read, ' '.join(parts)).ratio()
    drop = not any(char.isalnum() for char in edge) or title_read and len(edge) <= 4 and like(rest) > like(words)
    return (rest if drop else words), ''


def _folio_row(lines, gray, normal, spacing, recognize):
    """Put the page number that stands on the scan in a row of its own. Returns it and its running title."""
    def inside(line, box, slack=.02):
        left, top, right, bottom = line.box
        return (box[0] - slack <= left and right <= box[2] + slack
                and min(bottom, box[3]) - max(top, box[1]) >= .5 * min(bottom - top, box[3] - box[1]))

    for folio in find_folios(gray, normal, spacing):
        boxes = [folio.digits] + ([folio.title] if folio.title else [])
        answers = _read_margin_crops(gray, recognize, boxes, folio.print) if recognize else []
        answers += [''] * (len(boxes) - len(answers))
        number = answers[0].strip(' .,-–—־')
        if not (re.fullmatch(r'[0-9]{1,4}', number) or folio.framed and _NUMBER.fullmatch(number)):
            number = ''
        own = [line for line in lines if line.box and inside(line, folio.place, .06 if folio.title is None else .02)]
        for line in own:
            found = re.findall(r'[0-9]+', line.text)
            if not number and len(found) == 1 and len(found[0]) <= 4:
                number = found[0]
        titles = {}
        if folio.title:
            row = (min(folio.title[0], folio.digits[0]), folio.title[1], max(folio.title[2], folio.digits[2]), folio.title[3])
            for line in lines:
                if line.box and line.words and not any(line is other for other in own) and inside(line, row):
                    titles[id(line)] = line, *_without_folio(line, folio, answers[1])
            number = number or next((found for _, _, found in titles.values() if found), '')
        unread = any(len(words) < len(line.text.split()) for line, words, _ in titles.values())
        if not number and not folio.framed and not unread:
            continue  # Nothing but the place speaks for a page number.
        for line, words, _ in titles.values():
            if line.box[0] < folio.digits[2] and line.box[2] > folio.digits[0]:
                line.words, line.box = [Word(word) for word in words], folio.title
        result = next((line for line in own if number and line.text == number),
                      Line([Word(number)] if number else [], 'page_number', folio.place))
        taken = {id(line) for line in own}
        at = next((i for i, line in enumerate(lines) if id(line) in taken or id(line) in titles),
                  0 if folio.digits[1] < .5 else len(lines))
        lines[at:] = [result, *(line for line in lines[at:] if id(line) not in taken)]
        return result, [line for line, _, _ in titles.values()]
    return None


def _same_column(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) >= .50 * min(a[2]-a[0], b[2]-b[0])


def _printed_rules(gray):
    """The horizontal lines printed on the page. Worn ones are put together again from their pieces."""
    with gray.copy() as preview:
        preview.thumbnail((1500, 1500))
        width, height = preview.size
        pieces = sorted(b for b, _ in _components(preview)
                        if b[2]-b[0] >= max(.015 * width, 5 * (b[3]-b[1])) and b[3]-b[1] <= .012 * height)
    rules = []
    for box in pieces:
        for rule in rules:
            (left, top, right, bottom), ink = rule
            if -2 <= box[0] - right <= .03 * width and abs(box[1] + box[3] - top - bottom) <= .008 * height:
                rule[:] = [(left, min(top, box[1]), max(right, box[2]), max(bottom, box[3])), ink + box[2] - box[0]]
                break
        else:
            rules.append([box, box[2] - box[0]])
    return [(left / width, top / height, right / width, bottom / height) for (left, top, right, bottom), ink in rules
            if right - left >= .08 * width and ink >= .6 * (right - left)]


def _labels(positioned, below_rule, ruled):
    """Small rows low on a page that were taken for notes and are none, as the labels of a drawing: no mark, no rule over them, and
    they do not begin at the margin of the text above. The rows under a note's first one can begin anywhere."""
    found = []
    for i, line in enumerate(positioned):
        if line.kind != 'footnote' or line.note or id(line) in below_rule or not re.search('[א-ת]', line.text) or ruled(line.box):
            continue
        above = [prior for prior in positioned[:i] if _same_column(line.box, prior.box)]
        if above and above[-1].kind == 'footnote' and not any(above[-1] is other for other in found):
            continue
        margin = [prior.box[2] for prior in above if prior.kind in ('text', 'verse') and len(prior.words) > 3][-8:]
        if len(margin) > 2 and line.box[2] < statistics.median(margin) - .05:
            found.append(line)
    return found


def _rule_above(rules, box, normal):
    left, top, right, _ = box
    # A short line in the middle of a column closes a heading or a part, and the notes don't begin there.
    return any(rule[0] < right + .09 and rule[2] > left - .09
               and (rule[2] > right - .06 or rule[2] - rule[0] >= .6 * (right - left))
               and top - 1.8 * normal <= rule[1] <= top + .33 * normal for rule in rules)


def _below_note_rule(lines, rules):
    """Rows below the short line that sets the notes apart: it begins at the right edge of its column."""
    found = set()
    for left, top, right, bottom in rules:
        if top < .4 or right - left > .42:
            continue
        column = [line for line in lines if min(right, line.box[2]) - max(left, line.box[0]) > 0]
        above = [line for line in column if line.box[3] <= bottom + .3 * (line.box[3] - line.box[1])]
        ends = sorted(line.box[2] for line in above)
        # One row may reach out of its column.
        if len(ends) < 4 or not -.03 <= ends[-2] - right <= .04:
            continue
        edge = min(line.box[0] for line in above)
        if any(other[2] < left and other[0] > edge - .03 and abs(other[1] - top) < .01 for other in rules):
            continue  # The worn remains of a line across the whole column.
        found.update(id(line) for line in lines if line not in above and line.box[1] > top - .01
                     and edge - .03 <= (line.box[0] + line.box[2]) / 2 <= ends[-1] + .03)
    return found


def _density(gray, box):
    with _ink(gray, box) as mask:
        return mask.histogram()[255] / max(1, mask.width * mask.height)


def _ink_height(gray, box):
    """Middle 80% of ink by row, ignoring a few high accents or low specks."""
    with _ink(gray, box) as mask, mask.convert('L') as light:
        weights = list(light.resize((1, light.height), Image.Resampling.BOX).tobytes())
    total = sum(weights)
    if not total:
        return 0
    mass, rows = 0, 0
    for weight in weights:
        mass += weight
        rows += .10 * total <= mass <= .90 * total
    return rows / gray.height


_SENTENCE_END = re.compile(r"[.?!:][\"”״'’)]*$")
_ITEM_MARK = re.compile(r"^(?:[-–•*■]|[0-9]+[.)]|[א-תA-Za-z][.)]|\w{1,12}:)\s")


def _ragged(ends, width):
    """Require several different line ends, above ordinary scan and type jitter."""
    ends = sorted(ends)
    if ends[-1] - ends[0] < max(.03, .12 * width):
        return False
    # If most lines reach the same edge, the short ones may end paragraphs.
    majority = (3 * len(ends) + 4) // 5
    tolerance = max(.012, .055 * width)
    return all(last - first > tolerance for first, last in zip(ends, ends[majority - 1:]))


def _full_rows(lines):
    """The ids of the rows that fill the whole width, when the page is prose set to both margins; else none.

    Prose has a sharp left edge: many rows end within a hair of each other, and hardly a row goes further. The rows of a poem end
    anywhere: of 613 pages of poems, by the length of their lines, one had seven such rows."""
    rows = [line for line in lines if line.kind in ('text', 'verse') and line.box and len(line.words) >= 2]
    best = []
    for step in range(-8, 9) if len(rows) >= 7 else ():  # a page can be tilted
        left, right = ([line.box[edge] - step / 200 * line.box[1] for line in rows] for edge in (0, 2))
        margin = statistics.quantiles(right, n=10)[-1]
        ends = sorted(left)
        for end in ends:
            if bisect_left(ends, end - .006) > .12 * len(rows):
                break
            full = [line for line, a, b in zip(rows, left, right) if abs(a - end) <= .006 and margin - b <= .15 * (margin - end)]
            best = max(best, full, key=len)
    return {id(line) for line in best} if len(best) >= max(7, .18 * len(rows)) else set()


def _repeated_indent(lines, edge):
    """Two recurring alignments, with the inset lines on a regular cadence."""
    anchors = [(i, line.box[edge]) for i, line in enumerate(lines) if line.kind != 'heading']
    if len(anchors) < 7:
        return False
    ordered = sorted(value for _, value in anchors)
    for left, right in zip(ordered[2:-3], ordered[3:-2]):
        if not .035 <= right - left <= .15 or left - ordered[0] > .026 or ordered[-1] - right > .026:
            continue
        groups = ([i for i, value in anchors if value <= left],
                  [i for i, value in anchors if value >= right])
        inset = min(groups, key=len)
        gaps = [after - before for before, after in zip(inset, inset[1:])]
        if min(gaps) >= 2 and max(gaps) - min(gaps) <= 1:
            return True
    return False


def _verse_stanza(rows):
    # A wrapped list or a succession of speaker cues can be short and ragged, too.
    lines = [line for row in rows for line in row]
    if sum(bool(_ITEM_MARK.match(line.text)) for line in lines) * 2 >= len(lines):
        return False

    if len(rows[0]) == 2:
        lefts, rights = zip(*rows)
        left_inner = [line.box[2] for line in lefts]
        right_inner = [line.box[0] for line in rights]
        if max(left_inner) - min(left_inner) > .025 or max(right_inner) - min(right_inner) > .025:
            return False
        # In paired verse the inner edges stay put and both outer ends vary.
        # A regular gutter alone is also common in side-by-side prose.
        return all(_ragged([line.box[edge] for line in halves],
                           statistics.median(line.box[2] - line.box[0] for line in halves))
                   for halves, edge in ((lefts, 0), (rights, 2)))

    lefts = [line.box[0] for line in lines]
    rights = [line.box[2] for line in lines]
    widths = [right - left for left, right in zip(lefts, rights)]
    width = statistics.median(widths)
    if width >= .68:
        return False
    centres = [(left + right) / 2 for left, right in zip(lefts, rights)]
    return ((max(rights) - min(rights) <= .025 and _ragged(lefts, width))
            or (max(lefts) - min(lefts) <= .025 and _ragged(rights, width))
            or (max(centres) - min(centres) <= .025 and _ragged(widths, width))
            or (_repeated_indent(lines, 2) and _ragged(lefts, width))
            or (_repeated_indent(lines, 0) and _ragged(rights, width)))


def _verse_runs(lines, spacing, full):
    candidates = sorted((line for line in lines if line.kind in ('text', 'heading') and line.box and line.words),
                        key=lambda line: line.box[1])
    rows = []
    for i, line in enumerate(candidates):
        if (len(line.words) <= 2 and line.box[2] - line.box[0] < .16
                and line.box[3] - line.box[1] < .5 * spacing):
            continue  # a small subtitle or label supplies no evidence for a verse run
        if line.kind == 'heading' and not (
                2 <= i < len(candidates) - 2 and len(line.words) >= 3
                and candidates[i-1].kind == candidates[i+1].kind == 'text'
                and line.box[1] - candidates[i-1].box[1] <= 1.65 * spacing
                and candidates[i+1].box[1] - line.box[1] <= 1.65 * spacing):
            continue
        if not rows or line.box[1] - rows[-1][0].box[1] > .4 * spacing:
            rows.append([])
        rows[-1].append(line)

    run = []
    for row in [*rows, []]:
        row.sort(key=lambda line: line.box[0])
        single = len(row) == 1
        paired = len(row) == 2 and row[1].box[0] - row[0].box[2] > .045
        if run and (not (single or paired) or len(row) != len(run[-1])
                    or min(line.box[1] for line in row) - min(line.box[1] for line in run[-1]) > 1.65 * spacing):
            prose = sum(id(line) in full for parts in run for line in parts) >= max(2, .18 * len(run))
            if len(run) >= 3 and not prose and _verse_stanza(run):
                for parts in run:
                    for line in parts:
                        line.kind = 'verse'
            run = []
        if single or paired:
            run.append(row)


def _verse_page(lines, normal, spacing):
    """Complete the verse of a page of poems, where one row that was read too long or too short breaks a stanza."""
    rows = sorted((line for line in lines if line.kind in ('text', 'verse') and line.box and len(line.words) >= 2
                   and line.box[3] - line.box[1] >= .6 * normal), key=lambda line: line.box[1])
    rows = [line for i, line in enumerate(rows) if any(
        abs(other.box[1] - line.box[1]) <= 1.65 * spacing for other in rows[max(0, i-1):i] + rows[i+1:i+2])]
    beside = sum(before.box[3] - after.box[1] > .1 * normal
                 and min(before.box[2], after.box[2]) <= max(before.box[0], after.box[0])
                 for before, after in zip(rows, rows[1:]))
    if len(rows) < 8 or beside > .1 * len(rows) or sum(bool(_ITEM_MARK.match(line.text)) for line in rows) * 3 >= len(rows):
        return  # Rows beside each other belong to columns, or stand around a picture.
    width = statistics.median(line.box[2] - line.box[0] for line in rows)
    if width >= .62 or not _ragged([line.box[0] for line in rows], width):
        return
    # Every row of verse begins at the right edge or at one indent, or in the middle.
    ends = [line.box[2] for line in rows]
    for _ in range(2):
        edge = max(ends, key=lambda value: sum(abs(value - other) <= .018 for other in ends))
        ends = [value for value in ends if abs(value - edge) > .018] or [0]
    centres = [(line.box[0] + line.box[2]) / 2 for line in rows]
    middle = statistics.median(centres)
    if len(ends) > .2 * len(rows) and sum(abs(value - middle) > .018 for value in centres) > .2 * len(rows):
        return
    height = statistics.median(line.box[3] - line.box[1] for line in rows)
    for i, line in enumerate(rows):
        # Where the poem comes from, in small type below it.
        source = (line.kind == 'text' and line is rows[-1] and line.box[2] - line.box[0] < .45 * width
                  and line.box[3] - line.box[1] < .92 * height)
        title = (line.kind == 'text' and line.box[2] - line.box[0] < .65 * width
                 and (i == 0 or line.box[1] - rows[i-1].box[1] > 1.4 * spacing)
                 and i + 1 < len(rows) and rows[i+1].box[1] - line.box[1] > 1.1 * spacing)
        if not title and not source:
            line.kind = 'verse'


def _margin_tilt(lines):
    """How far the edges of the text move sideways from the top of the page to its foot."""
    rows = [line.box for line in lines if line.box and line.kind == 'text' and line.box[2] - line.box[0] > .55]
    far = [((b[0] - a[0]) / (b[1] - a[1]), (b[2] - a[2]) / (b[1] - a[1]))
           for i, a in enumerate(rows) for b in rows[i+1:] if b[1] - a[1] > .2]
    if len(rows) < 8 or len(far) < 10:
        return 0
    left, right = (statistics.median(values) for values in zip(*far))
    # The gutter can cut one side of a tilted page.
    return right if left * right > 0 and .3 < left / right < 3 and abs(right) > .02 else 0


def _margins(boxes, tilt):
    if len(boxes) < 2:
        return (0, 1)
    rights = sorted(box[2] - tilt * box[1] for box in boxes)
    # One row may reach too far, into dirt beside the text.
    right = next((b for a, b in zip(rights[-2::-1], rights[::-1]) if b - a <= .015), rights[-1])
    return statistics.quantiles((box[0] - tilt * box[1] for box in boxes), n=5)[0], right


def _pitch(lines, column):
    """How far the rows of prose stand from each other, each measured to the next one of its own column."""
    rows = [line for line in lines if line.kind == 'text' and line.box and len(line.words) >= 4]
    gaps = [below.box[1] - row.box[1] for row, below in zip(rows, rows[1:])
            if below.box[1] > row.box[1] and column.get(id(row)) == column.get(id(below))]
    return statistics.median(gaps) if len(gaps) >= 6 else 0


def _beside_picture(lines, index, column, margin, tilt):
    """Where the rows around this one begin. A picture at the right pushes them in, much further than an indent."""
    def begins(line):
        return line.box[2] - tilt * line.box[1]

    line = lines[index]
    if margin - begins(line) <= .1:
        return margin
    near = [begins(other) for other in (*lines[max(0, index - 2):index], *lines[index + 1:index + 3])
            if other.box and other.words and other.kind == line.kind and column.get(id(other)) == column.get(id(line))
            and abs(begins(other) - begins(line)) <= .1]
    return max(*near, begins(line)) if len(near) >= 2 else margin


def _corner_folio(lines, gray, normal, spacing, recognize):
    """A page number with no title beside it, close to the text: the last row, or at the outer corner the first one.

    A paragraph never ends in a short row at the left, and a number alone in the middle is no part of one. At the right edge a
    number could be the last word of a paragraph ("in the year / 1948"), so there the row before it has to end the paragraph, or to
    break off in a word that goes on overleaf."""
    rows = sorted((line for line in lines if line.box and line.words), key=lambda line: line.box[1])
    body = [line for line in rows if len(line.words) > 2]
    if len(body) < 5:
        return None
    left, right = (statistics.median(line.box[side] for line in body) for side in (0, 2))
    for line, beside in ((rows[-1], rows[-2]), (rows[0], rows[1])):
        at_foot = line is rows[-1]
        a, top, b, bottom = line.box
        others = [other for other in rows if other is not line]
        if (b - a >= .10 or len(line.words) > 1 or len(line.text) > 5 or not (bottom > .5 if at_foot else top < .25)
                or any(other.box[3] - .35 * normal > top if at_foot else other.box[1] + .35 * normal < bottom for other in others)
                or any(_NUMBER.fullmatch(other.text) and abs(other.box[0] - a) < .05 for other in others)):
            continue
        number = line.text.strip('.,-–—־ ') if line.text[-1:] not in '.,:;' else line.text
        if not re.fullmatch('[0-9]{1,4}', number) and recognize:
            answer = next(iter(_read_margin_crops(gray, recognize, [line.box])), '')
            number = answer if re.fullmatch('[0-9]{1,4}', answer) else number
        digits = re.fullmatch('[0-9]{1,4}', number)
        if not digits and not _NUMBER.fullmatch(number):
            continue
        outer = a < left + .06 and b < left + .5 * (right - left)
        middle = at_foot and abs((a + b) / 2 - (left + right) / 2) < .06
        closed = (beside.box[0] > left + .08 * (right - left) or beside.text.rstrip('"״”').endswith(('.', '?', '!'))
                  or re.search(r'[א-ת]{3}[-־‐‑]$', beside.text) is not None
                  or abs(line.box[1] - beside.box[1]) > 1.35 * spacing)
        if outer or middle or at_foot and digits and len(number) < 4 and b > right - .06 and closed:
            if number != line.text:
                line.words = [Word(number)]
            return line
    return None


def _read_twice(whole, part) -> bool:
    """``part`` stands inside the longer row ``whole``, and its words are there too."""
    inside = min(whole.box[2], part.box[2]) - max(whole.box[0], part.box[0]) > .9 * (part.box[2] - part.box[0])
    if not inside or part.box[2] - part.box[0] > .9 * (whole.box[2] - whole.box[0]):
        return False
    same = SequenceMatcher(None, part.text, whole.text, autojunk=False).get_matching_blocks()
    return sum(block.size for block in same if block.size > 2) >= .8 * len(part.text)


def _one_row(lines, pieces, gray, recognize):
    """Read the pieces of one printed row again as a whole. The first of them becomes the row and the others go.
    When the whole can't be read, the pieces that have words are joined, and the unread ones stay to be seen."""
    box = tuple(pick(piece.box[side] for piece in pieces) for side, pick in enumerate((min, min, max, max)))
    answer = (_read_margin_crops(gray, recognize, [box]) or [''])[0]
    doubles = {id(b) for b in pieces for a in pieces if a is not b and a.words and b.words and _read_twice(a, b)}
    lines[:] = [line for line in lines if id(line) not in doubles]
    pieces = [piece for piece in pieces if id(piece) not in doubles]
    known = sum(char.isalnum() for piece in pieces for char in piece.text)
    if sum(char.isalnum() for char in answer) < .7 * known:
        pieces = sorted((piece for piece in pieces if piece.words), key=lambda piece: -piece.box[2])
        answer = ' '.join(piece.text for piece in pieces)
        box = tuple(pick(piece.box[side] for piece in pieces) for side, pick in enumerate((min, min, max, max)))
    keep = next(piece for piece in pieces if piece.words)
    keep.words, keep.box = spread_words(answer, box), box
    lines[:] = [line for line in lines if line is keep or not any(line is piece for piece in pieces)]


def _whole_rows(lines, rows, gray, recognize, normal, apart=1.8):
    """Join the pieces of a caption's rows, or of a running head. Pale print is often read in pieces, some of them not at all."""
    near = apart * normal * gray.height / gray.width
    left = sorted(rows, key=lambda line: line.box[1])
    while left:
        row = [left.pop(0)]
        grown = True
        while grown:
            box = tuple(pick(piece.box[side] for piece in row) for side, pick in enumerate((min, min, max, max)))
            more = [line for line in left if abs(line.box[1] + line.box[3] - box[1] - box[3]) < normal
                    and line.box[0] - box[2] < near and box[0] - line.box[2] < near]
            left = [line for line in left if not any(line is other for other in more)]
            row += more
            grown = bool(more)
        if len(row) > 1 and any(line.words for line in row):
            _one_row(lines, row, gray, recognize)


def layout(lines: list[Line], image: Image.Image, other_margins: tuple[MarginText, ...] = (),
           recognize=None, art=None) -> list[Line]:
    """Only call a line a heading or margin role when its geometry supports it."""
    positioned = sorted((line for line in lines if line.box and line.words), key=lambda line: line.box[1])
    if not positioned:
        return lines
    main = [line for line in positioned if .14 < line.box[1] < .54] or positioned
    normal = statistics.median(line.box[3] - line.box[1] for line in main)
    increments = [after.box[1] - before.box[1] for before, after in zip(positioned, positioned[1:])]
    spacing = statistics.median(
        [gap for gap in (increments[1:-1] or increments) if gap >= .8 * normal] or [1.2 * normal]
    )

    with image.convert('L') as gray:
        ornaments = {id(line) for line in lines
                     if line.box and (
                         _speck(line, lines, gray, normal) or _rule_line(line, gray, normal) or _ornament_line(line, gray, normal))}
        if ornaments:
            lines[:] = [line for line in lines if id(line) not in ornaments]
            positioned = [line for line in positioned if id(line) not in ornaments]
            main = [line for line in main if id(line) not in ornaments] or positioned
            if not positioned:
                return lines
        ink, letter = _print_ink(gray, main), _letter_height(gray, normal)
        dirt = {id(line) for line in lines if line.box and _dirt(line, gray, letter, ink)}
        if dirt and any(id(line) not in dirt for line in positioned):
            lines[:] = [line for line in lines if id(line) not in dirt]
            positioned = [line for line in positioned if id(line) not in dirt]
            main = [line for line in main if id(line) not in dirt] or positioned
        if recognize is not None:
            top = [line for line in lines if line.box and line.box[1] < .07 and not _NUMBER.fullmatch(line.text)]
            under = [line.box[1] for line in positioned if line.box[1] >= .07]
            if len(top) > 1 and under and min(under) - max(line.box[3] for line in top) > 1.5 * normal:
                _whole_rows(lines, top, gray, recognize, normal, 2.5)
                positioned = [line for line in positioned if any(line is other for other in lines)]
                main = [line for line in main if any(line is other for other in lines)] or positioned
        rules = _printed_rules(gray)
        if art is not None:  # the edge of a picture is no printed line
            down, across = art.shape
            rules = [rule for rule in rules if art[max(0, int(rule[1] * down) - 2):int(rule[3] * down) + 3,
                                                   int(rule[0] * across):int(rule[2] * across) + 1].mean() < .3]
        ink_density = statistics.median(_density(gray, line.box) for line in main)
        ink_heights = {id(line): _ink_height(gray, line.box) for line in positioned}
        body_ink = statistics.median(ink_heights[id(line)] for line in main)

        def small(line):
            ink = ink_heights.get(id(line), 0)
            return (0 < ink < .87 * body_ink) or line.box[3] - line.box[1] < .90 * normal

        folios, headers = set(), set()
        seen = set()
        printed = foot_row(lines, gray, normal, spacing, _labelled) or _folio_row(lines, gray, normal, spacing, recognize)
        if printed:
            folios.add(id(printed[0]))
            headers.update(id(line) for line in printed[1])
        elif corner := _corner_folio(lines, gray, normal, spacing, recognize):
            folios.add(id(corner))
        for edge in positioned if not printed else ():
            y = edge.box[1]
            if id(edge) in seen or not (y < .15 or edge.box[3] > .90):
                continue
            peers = [line for line in positioned if abs(line.box[1] - y) <= .45 * spacing]
            others = [abs(line.box[1] - y) for line in positioned if line not in peers]
            isolated = bool(others and min(others) > 1.35 * spacing)
            seen.update(id(line) for line in peers)
            at_boundary = any(line is positioned[0] or line is positioned[-1] for line in peers)
            if not (isolated or at_boundary):
                continue
            if row := _head_row(lines, peers, gray, normal, isolated):
                pages = {id(part) for part in _head_pages(row)}
                folios |= pages
                headers.update(id(part) for part in row if id(part) not in pages)
                continue
            for line in peers:
                if isolated and _framed_folio(line, gray):
                    folios.add(id(line))
                    continue
                split = _split_folio(line, gray, recognize if len(peers) == 1 else None)
                if split:
                    i = lines.index(line)
                    lines[i:i+1] = sorted(split, key=lambda part: -part.box[2])
                    headers.add(id(split[0]))
                    folios.add(id(split[1]))
                elif isolated and abs((line.box[0] + line.box[2]) / 2 - .5) > .24 and _NUMBER.fullmatch(line.text):
                    titles = [p for p in peers if p is not line and _margin_text(p)
                              and abs((p.box[0] + p.box[2]) / 2 - .5) < .18]
                    if titles:
                        folios.add(id(line))
                        headers.update(id(p) for p in titles)

        if recognize is not None and not printed:
            above = min(.15, positioned[0].box[1] - .1 * normal)
            below = max(.90, max(line.box[3] for line in positioned) + .1 * normal)
            for at_top, area in ((True, (.26, .015, .76, above)), (False, (.26, below, .76, .985))):
                if any(id(line) in folios and (line.box[1] < .5) == at_top for line in lines):
                    continue
                if frame := _framed_margin(gray, area, normal):
                    place, digits = frame
                    answers = _read_margin_crops(gray, recognize, [digits])
                    words = [Word(answers[0])] if answers and _NUMBER.fullmatch(answers[0]) else []
                    folio = Line(words, 'page_number', place)
                    lines.insert(0 if at_top else len(lines), folio)
                    folios.add(id(folio))

        join_pieces(lines)
        if recognize is not None:
            split_rows(lines, gray, lambda boxes: _read_margin_crops(gray, recognize, boxes))
        positioned = sorted((line for line in lines if line.box and line.words), key=lambda line: line.box[1])
        look, squares = Print(image, normal), set()
        for line in positioned:
            if id(line) not in folios | headers and (square := look.square(line, gray)):
                words = line.words[1:] if len(line.words) > 1 and not any(char.isalnum() for char in line.words[0].text) else line.words
                line.words = [Word(SQUARE), *words]
                line.box = min(line.box[0], square[0]), min(line.box[1], square[1]), max(line.box[2], square[2]), max(line.box[3], square[3])
                squares.add(id(line))
        below_rule = _below_note_rule([line for line in positioned if id(line) not in folios | headers], rules)
        for i, line in enumerate(positioned):
            left, top, right, bottom = box = line.box
            line.words = word_places(line.text, box, gray)
            line.kind, line.note = 'text', None
            height = bottom - top
            centered = abs((left + right) / 2 - .5) < .12
            before = positioned[i - 1] if i else None
            next_line = positioned[i + 1] if i < len(positioned) - 1 else None
            before_gap = top - before.box[1] if before else float('inf')
            after_gap = next_line.box[1] - top if next_line else float('inf')
            edge = (i == 0 and top < .13) or (next_line is None and bottom > .90)
            edge_gap = after_gap if i == 0 else before_gap
            number = _NUMBER.fullmatch(line.text)
            mark = note_start(line.text)
            column_before = next((prior for prior in reversed(positioned[:i])
                                  if _same_column(box, prior.box)), None)
            column_after = next((following for following in positioned[i+1:]
                                 if _same_column(box, following.box)), None)
            column_gap = top - column_before.box[1] if column_before else float('inf')
            follows_note = (column_before and column_before.kind == 'footnote'
                            and column_gap <= 1.55 * spacing)
            if id(line) in folios or not printed and edge and edge_gap > 1.35 * spacing and right - left < .10 and number:
                line.kind = 'page_number'
            elif id(line) in headers:
                line.kind = 'running_head'
            elif id(line) in below_rule or top > .46 and column_before and not number and (
                (small(line) and mark and column_gap > 1.55 * spacing)
                or (small(line) and not column_after and column_gap > 1.3 * spacing and _rule_above(rules, box, normal))
                or (small(line) and column_after and
                    ((small(column_after) or right-left >= .55 * (column_after.box[2]-column_after.box[0]))
                     and _rule_above(rules, box, normal)
                     or (small(column_after) and column_gap > 1.6 * spacing and not small(column_before))))
                or (follows_note and (small(line) or
                    (height <= normal and column_after and small(column_after)
                     and column_after.box[1] - top <= 1.55 * spacing)))
            ):
                line.kind = 'footnote'
                line.note = mark
            elif (centered and len(positioned) > 1 and before_gap > 1.4 * spacing and after_gap > 1.4 * spacing
                  and (height > normal * 1.18 or (ink_density > 0 and _density(gray, box) > 1.45 * ink_density))):
                line.kind = 'heading'
            elif (len(main) >= 8 and height > 2.5 * normal and ink_heights[id(line)] > 2 * body_ink and len(line.words) <= 4
                  and re.search('[א-ת]{3}', line.text) and (line.box[2] - line.box[0]) * image.width > height * image.height
                  and not any(other.box[1] < line.box[1] and len(other.words) >= 6 for other in positioned) and not any(
                      other is not line and other.box[0] < line.box[2] and other.box[2] > line.box[0]
                      and other.box[1] < line.box[3] - .2 * height and other.box[3] > line.box[1] + .2 * height for other in positioned)):
                line.kind = 'heading'  # a title in very large type over the text, also at the side; lower down it is a quotation
            elif edge and height <= normal * 1.1 and len(positioned) > 1:
                candidate = _margin_text(line)
                if candidate and (edge_gap > 1.55 * spacing
                                  or any(_matches_margin(candidate, previous) for previous in other_margins)):
                    line.kind = 'running_head'

        # Ordinary text never follows the notes.
        for i, line in enumerate(positioned):
            if line.kind == 'footnote' and id(line) not in below_rule and 2 <= sum(
                    after.kind == 'text' and len(after.words) > 2 and not small(after) and _same_column(line.box, after.box)
                    for after in positioned[i+1:]):
                line.kind, line.note = 'text', None
        for line in _labels(positioned, below_rule, lambda box: _rule_above(rules, box, normal)):
            line.kind = 'text'

    notes = [line for line in lines if line.kind == 'footnote' and line.box and line.words]
    for line in lines:
        if line.box and not line.words and any(
                _same_column(line.box, note.box)
                and note.box[1] <= (line.box[1]+line.box[3])/2 <= note.box[3] for note in notes):
            line.kind = 'footnote'

    if art is not None and art.any():
        tinted = coloured(lines, look)
        for line in lines:
            if id(line) in tinted:
                line.kind, line.note = 'caption', None
        if tinted and recognize is not None:
            with image.convert('L') as gray:
                captions = [line for line in lines if id(line) in tinted]
                _whole_rows(lines, captions + [line for line in lines if line.box and not line.words and any(
                    abs(line.box[1] + line.box[3] - other.box[1] - other.box[3]) < normal for other in captions)], gray, recognize, normal)

    with image.convert('L') as gray:
        halves = verse_in_halves(lines, gray, normal, spacing)
    full = _full_rows(lines)
    _verse_runs(lines, spacing, full)
    stanzas = poem_groups(lines)
    labels = {id(group[0]) for group in stanzas}
    for group in stanzas:
        for line in group:
            line.kind = 'verse'
    if not full and not halves:  # the other rows of a page with such a poem can well be prose
        _verse_page(lines, normal, spacing)
    talk = not halves and wide_prose(lines)
    beside_letter = join_initials(lines, normal)
    column = order_columns(lines)
    for line in first_rows(lines, column):
        join_first(line, normal)
    ragged_prose(lines, column)
    prose_in_columns(lines, column, below_rule)
    beside_art = prose_round_a_picture(lines) if art is not None and art.any() else set()
    paragraph = 0
    previous = None
    tilt = _margin_tilt(lines)
    margins = {}
    for kind in ('text', 'footnote'):
        own = [line.box for line in lines if line.kind == kind and line.box and line.words]
        if kind == 'text' and len(own) < 6:  # A few titles have no margin of their own.
            own += [line.box for line in lines if line.kind == 'verse' and line.box and line.words]
        margins[kind] = _margins(own, tilt)
        for place in {column[id(line)] for line in lines if column.get(id(line))}:  # Each printed column has its own margins.
            own = [line.box for line in lines if line.kind == kind and line.box and line.words and column.get(id(line)) == place
                   and line.box[3] - line.box[1] < 1.5 * normal]  # A quotation in large type can stand out of its column.
            if len(own) >= 4:
                margins[kind, place] = _margins(own, tilt)
    pitch = _pitch(lines, column)
    unindented = _without_indents(lines, full, margins, tilt, talk) if (full or talk) and not any(column.values()) else False
    hanging = _hanging_numbers(lines, column)
    opening = second_rows(lines, column) | beside_letter
    brief = _short_ends(lines) if not any(column.values()) else set()
    quotations = _large_type(lines, normal) if any(column.values()) or art is not None and art.any() else set()
    for index, line in enumerate(lines):
        if not line.words:
            line.paragraph = paragraph
            continue
        if previous and line.box and previous.box:
            gap = line.box[1] - previous.box[1]
            indent, wide = False, normal * 1.8
            if line.kind == previous.kind and line.kind in margins:
                left, right = margins.get((line.kind, column.get(id(line))), margins[line.kind])
                last_left, last_right = margins.get((line.kind, column.get(id(previous))), margins[line.kind])
                if line.kind == 'text':  # Beside a picture the column is narrower, and so is its margin.
                    right, last_right = _beside_picture(lines, index, column, right, tilt), _beside_picture(lines, at, column, last_right, tilt)
                step = .025
                if column.get(id(line)):  # An indent in a narrow column is narrow. It shows against the rows next to it.
                    after = next((other for other in lines[index + 1:] if other.box and other.words), line)
                    clear = min(previous.box[2], after.box[2]) - line.box[2] > .035 * (right - left)
                    step = min(step, (.035 if clear and column.get(id(after)) == column[id(line)] else .06) * (right - left))
                shift, before = tilt * line.box[1], tilt * previous.box[1]
                if line.kind == 'text' and (column.get(id(line)) or id(line) in beside_art):
                    wide = max(wide, min(1.35 * pitch, 2.6 * normal))
                if line.kind == 'text' and previous.box[0] - before <= last_left + .06 * (last_right - last_left):
                    wide = max(wide, min(1.35 * pitch, 2.6 * normal))  # Rows set far apart: a full row goes on in the next one.
                # The row before an indent is full, or it is the short end of a paragraph of one row.
                indent = line.box[2] - shift < right - step and (
                    previous.box[2] - before >= last_right - step or previous.box[0] - before > last_left + .06)
            # The second piece of a row that was read in two goes on from the first.
            pieces = (line.kind == previous.kind == 'text' and column.get(id(line)) == column.get(id(previous))
                      and (column.get(id(line)) or art is not None and art.any()) and line.box[2] <= previous.box[0]
                      and abs(sum(line.box[1::2]) - sum(previous.box[1::2])) < normal and previous.box[0] - line.box[2] < 3 * normal)
            large = id(line) in quotations, id(previous) in quotations
            if id(line) in hanging:
                paragraph += 1
            elif id(line) in opening:
                pass  # beside a large first letter the rows begin further in
            elif id(previous) in brief and line.kind == 'text':
                paragraph += 1
            elif id(previous) in hanging and line.kind == 'text' and gap < 1.8 * normal and (
                    len(previous.words) == 1 or not ends_short(lines, at, column)):
                pass  # the note goes on: next to its number it only looks indented
            elif pieces or all(large) and gap < 2 * (line.box[3] - line.box[1]) and not another_block(previous.box, line.box):
                pass
            elif line.kind == previous.kind == 'text' and any(large):
                paragraph += 1  # A quotation in large type, and the text it stands in.
            elif line.kind == previous.kind == 'verse':
                stanza_gap = gap > 1.65 * spacing and line.box[1] - previous.box[3] > .65 * spacing
                if id(line) in labels or stanza_gap and id(previous) not in labels:
                    paragraph += 1
            elif (line.kind != previous.kind or gap > wide or indent or another_block(previous.box, line.box) or id(line) in squares
                  or line.kind == 'text' and column.get(id(line)) and _SENTENCE_END.search(previous.text)
                  and (differ(look.weight(previous), look.weight(line)) or ends_short(lines, at, column))
                  or unindented and line.kind == previous.kind == 'text' and (
                      _NUMBER.fullmatch(previous.text) or ends_short(lines, at, column, margins['text'][0] + tilt * previous.box[1]))):
                paragraph += 1
        line.paragraph = paragraph
        previous, at = line, index
    return lines


def _hanging_numbers(lines, column) -> set:
    """The first rows of notes or items whose numbers stand in the margin, outside the text: 14, 15, 16. A number can be missing."""
    rows = [line for line in lines if line.kind == 'text' and line.box and line.words]
    numbered = [(line, int(line.words[0].text)) for line in rows if re.fullmatch('[0-9]{1,3}', line.words[0].text)]
    out = []
    for line, value in numbered:
        near = [other for other in rows if other is not line and column.get(id(other)) == column.get(id(line))
                and not re.fullmatch('[0-9]{1,3}', other.words[0].text)]
        if near and .015 <= line.box[2] - min(near, key=lambda other: abs(other.box[1] - line.box[1])).box[2] <= .08:
            out.append((line, value))
    best = run = []
    for line, value in out:
        run = [*run, (line, value)] if run and 0 < value - run[-1][1] <= 2 else [(line, value)]
        best = max(best, run, key=len)
    return {id(line) for line, _ in best} if len(best) >= 4 else set()


def _without_indents(lines, full, margins, tilt, talk) -> bool:
    """Whether the page's prose, set to both margins, begins its paragraphs at the margin: only the short row before tells of them."""
    rows = [line for line in lines if line.kind == 'text' and line.box and len(line.words) > 1]
    left, right = margins['text']
    inset = [.02 < right - (line.box[2] - tilt * line.box[1]) < .12 for line in rows]
    alone = sum(here and not after for here, after in zip(inset, [*inset[1:], False]))  # the rows of a quotation are inset together
    return (talk or sum(id(line) in full for line in rows) >= .3 * len(rows)) and alone <= max(1, .05 * len(rows))


def _short_ends(lines) -> set:
    """The last rows of paragraphs in wide prose with an uneven left edge: much shorter than the two rows at each side of them, which are all
    long, and at the end of a sentence."""
    rows = [line for line in lines if line.kind == 'text' and line.box and line.words]
    if len(rows) < 12:
        return set()
    width = statistics.median(line.box[2] - line.box[0] for line in rows)
    long = [line.box[2] - line.box[0] >= .85 * width and len(line.words) >= 5 for line in rows]
    if width < .5 or sum(long) < .6 * len(rows):
        return set()
    return {id(line) for i, line in enumerate(rows) if 2 <= i < len(rows) - 2 and line.box[2] - line.box[0] <= .7 * width
            and long[i-2] and long[i-1] and long[i+1] and long[i+2] and abs(line.box[2] - rows[i-1].box[2]) <= .015
            and abs(line.box[2] - rows[i+1].box[2]) <= .015 and _SENTENCE_END.search(line.text)}


def _large_type(lines, normal) -> set:
    """The rows of text in large type. A row that is only tall, as with a large first letter, has letters as narrow as the others."""
    rows = [line for line in lines if line.kind == 'text' and line.box and len(line.text) > 5]
    if len(rows) < 6:
        return set()
    wide = {id(line): (line.box[2] - line.box[0]) / len(line.text) for line in rows}
    usual = statistics.median(wide.values())
    return {id(line) for line in rows if line.box[3] - line.box[1] > 1.5 * normal and wide[id(line)] > 1.25 * usual}


def _line_reader_options() -> dict:
    """heocr's own line reader stays off: the ordinary reader reads with Tesseract.

    n2 reads whole rows too, and the two make the same mistakes: a maqaf read as a hyphen, for example. A word that both misread
    has no mark, so the proofreader is not told of it. Tesseract errs in other places. The line reader also makes a page slower, and it
    could read an old, pointed or unknown book (issue #107). Older heocr versions have no such option.
    """
    import heocr
    return {'ocr_line_reader': False} if 'ocr_line_reader' in signature(heocr.extract).parameters else {}


class _Teller:
    """Passes on what heocr tells of its work (since heocr#830), and stops heocr when the reading is cancelled.

    heocr can be asked for the same page more than once, and can read the lines of a page twice itself. Each time the count
    starts again, and ``round`` tells the window so."""

    def __init__(self, job: PageJob, cancel: threading.Event) -> None:
        self.job, self.cancel, self.rounds = job, cancel, 0

    def options(self) -> dict:
        import heocr
        return {'progress': self} if 'progress' in signature(heocr.extract).parameters else {}

    def __call__(self, now) -> bool:
        if self.cancel.is_set():
            return False
        if now.lines and not now.line:
            self.rounds += 1
        if self.job.tell:
            self.job.tell(Progress(now.stage, now.line, now.lines, max(1, self.rounds)))
        return True


def _cancelled() -> tuple:
    """heocr's sign that it stopped because it was told to. It is not an ``Exception``."""
    import heocr
    return (heocr.Cancelled,) if hasattr(heocr, 'Cancelled') else ()


PRINT_MODELS = {
    'modern': 'modern-documents',
    'old': 'old-print',
    'pointed': 'pointed',
    'unknown': 'modern-literature',
}


def _route_unavailable(document) -> bool:
    return any('route_unavailable' in page.flags for page in document.pages)


def _side_by_side(document) -> bool:
    """Whether most lines of a page have another line beside them: columns, or verse in two halves."""
    width = {page.index: page.width for page in document.pages}
    lines = [(block.page or 0, *line.bbox) for block in document.blocks for line in block.lines or []
             if line.bbox[2] - line.bbox[0] > .12 * width.get(block.page or 0, 1)]

    def beside(a, b):
        return (a[0] == b[0] and min(a[4], b[4]) - max(a[2], b[2]) > .5 * min(a[4] - a[2], b[4] - b[2])
                and (a[3] <= b[1] or b[3] <= a[1]))

    paired = sum(any(beside(a, b) for b in lines if b is not a) for a in lines)
    return len(lines) >= 6 and paired > .5 * len(lines)


def _white_strip(document, scan: Path) -> bool:
    """Whether a white strip could run through the long lines of the page, as between columns that were read together.

    In ordinary prose the gaps between words never stand below each other in seven rows of eight."""
    import numpy as np

    with Image.open(scan) as image, image.convert('L') as gray:
        page = np.asarray(gray)
    height, width = page.shape
    sizes = {item.index: (item.width, item.height) for item in document.pages}
    cells, rows = np.arange(0, width, max(1, width // 200)), []
    for block in document.blocks:
        w, h = sizes.get(block.page or 0, (1, 1))
        for line in block.lines or []:
            x0, y0, x1, y1 = line.bbox
            if (x1 - x0) / w < .4:
                continue
            margin = .1 * (y1 - y0)
            band = page[max(0, int((y0 + margin) / h * height)):max(1, int((y1 - margin) / h * height))]
            if not band.size:
                continue
            ink = (band < np.percentile(band, 80) - 45).any(axis=0)
            white = np.add.reduceat(ink.astype(int), cells) == 0
            white[:int(x0 / w * len(white)) + 1] = False
            white[int(x1 / w * len(white)):] = False
            rows.append((y0, white[int(.15 * len(white)):int(.85 * len(white))]))
    if len(rows) < 5:
        return True  # Too few to say.
    rows = np.array([white for _, white in sorted(rows, key=lambda row: row[0])])
    size = min(8, len(rows))
    return any(rows[i:i + size].mean(axis=0).max() > .8 for i in range(len(rows) - size + 1))


def _ran_together(document, ordinary) -> int:
    """How many rows of ``document`` hold two rows that ``ordinary`` reads side by side, with clear white between them."""
    def rows(source):
        return [(block.page or 0, *line.bbox) for block in source.blocks for line in block.lines or []]

    def inside(part, whole):
        return (part[0] == whole[0] and whole[2] < (part[2] + part[4]) / 2 < whole[4]
                and min(part[3], whole[3]) - max(part[1], whole[1]) > .8 * (part[3] - part[1]))

    parts, count = rows(ordinary), 0
    for whole in rows(document):
        own = sorted((part for part in parts if inside(part, whole)), key=lambda part: part[1])
        count += any(b[1] - a[3] > a[4] - a[2] and min(a[4], b[4]) - max(a[2], b[2]) > .4 * min(a[4] - a[2], b[4] - b[2])
                     for a, b in zip(own, own[1:]))
    return count


def _in_columns(job, doc, read):
    """The reading to keep of a page that heocr took for a photo.

    A page saved without its resolution, and old paper, count as photos. The photo reader reads the letters better, but it runs
    narrow columns together, joins the words of a drawing to the text beside it and takes verse in two halves apart (heocr 0.4.0
    to 0.4.24). When the ordinary reading sees such rows otherwise, the ordinary one is right. A page of plain prose needs no
    second reading."""
    if job.print == 'pointed' or not any('ocr_photo_pieces' in page.flags for page in doc.pages) or not (
            _side_by_side(doc) or _white_strip(doc, job.scan)):
        return doc
    ordinary = read(ocr_photo_pieces=False)
    return ordinary if _side_by_side(ordinary) != _side_by_side(doc) or _ran_together(doc, ordinary) >= 2 else doc


def _without_rows_across(lines, size):
    """Faint small print can be cut into rows that stand upright across the printed lines. A Hebrew row is never much
    taller than wide, so such a row is dropped, and the printed lines are found again where nothing was read."""
    width, height = size
    upright = [line for line in lines if line.box and (line.box[3] - line.box[1]) * height > 2.5 * (line.box[2] - line.box[0]) * width
               and (line.box[3] - line.box[1]) > .05]
    return [line for line in lines if line not in upright] if len(upright) >= 3 else lines


class Heocr:
    id, family, paid = 'heocr', 'heocr', False

    def __init__(self) -> None:
        # The workflow creates one set of readers per open book.
        self._page_margins: dict[str, tuple[MarginText, ...]] = {}

    def _layout(self, page: str, lines: list[Line], image: Image.Image, recognize=None, art=None) -> None:
        others = tuple(margin for name, margins in self._page_margins.items() if name != page for margin in margins)
        layout(lines, image, others, recognize, art)
        positioned = sorted((line for line in lines if line.box), key=lambda line: line.box[1])
        edges = [positioned[0], positioned[-1]] if len(positioned) > 1 else positioned
        self._page_margins[page] = tuple(margin for line in edges if (margin := _margin_text(line)))

    def ready(self) -> str:
        return '' if tesseract() else 'no_tesseract'

    def estimate(self, job: PageJob) -> float:
        return 0.0

    def _models(self, job: PageJob) -> tuple[str, ...]:
        preferred = PRINT_MODELS.get(job.print, PRINT_MODELS['unknown'])
        others = (model for model in PRINT_MODELS.values() if model != preferred)
        return preferred, *others, 'heb'

    def _extract(self, job: PageJob, model: str, tell: dict | None = None):
        import heocr

        def read(**more):
            return heocr.extract(str(job.scan.resolve()), tesseract=tesseract(), convert=False,
                                 repairs=False, ocr_model=model, **_line_reader_options(), **(tell or {}), **more)

        return _in_columns(job, read(**({'ocr_photo_pieces': False} if job.print == 'pointed' else {})), read)

    def _read_document(self, job: PageJob, cancel: threading.Event):
        share_calls(_processors)
        models = self._models(job)
        tell = _Teller(job, cancel).options()
        for model in models:
            if cancel.is_set():
                return None, model, False
            doc = self._extract(job, model, tell)
            # A bundled model can already have fallen back to stock inside heocr.
            # Try the other print models first in that case.
            if not _route_unavailable(doc) and 'bundled_model_unavailable' not in doc.flags:
                break
        return doc, model, model != models[0]

    def read(self, job: PageJob, cancel: threading.Event) -> Reading:
        if cancel.is_set():
            return Reading(self.id, self.family, 'failed', reason='cancelled')
        result = queue.Queue(maxsize=1)
        def run():
            try:
                with boxed.readable(job.scan) as scan:
                    page = replace(job, scan=scan)
                    doc, model, fallback = self._read_document(page, cancel)
                    if job.tell:
                        job.tell(Progress('finish'))  # the rows heocr left out, and the order of them all
                    answer = self._finish(page, doc, model, fallback, cancel)
                result.put((answer, None))
            except _cancelled():
                pass  # nobody waits for the answer
            except Exception as exc:
                result.put((None, exc))
        threading.Thread(target=run, daemon=True).start()
        while not cancel.is_set():
            try:
                reading, error = result.get(timeout=.1)
                break
            except queue.Empty:
                continue
        else:
            return Reading(self.id, self.family, 'failed', reason='cancelled')
        if error:
            reason = 'unreadable' if isinstance(error, OSError) else 'bug'
            if isinstance(error, FileNotFoundError) and self.id == 'heocr-n2' and self.ready() == 'no_model':
                reason = 'no_model'
            return Reading(self.id, self.family, 'failed', reason=reason)
        return reading

    def _finish(self, job, doc, model, fallback, cancel):
        if cancel.is_set():
            return Reading(self.id, self.family, 'failed', reason='cancelled')
        try:
            import heocr
            if _route_unavailable(doc):
                return Reading(self.id, self.family, 'failed', reason='no_model')
            size = {p.index: (p.width, p.height) for p in doc.pages}
            lines = []
            scored = []
            for block in doc.blocks:
                w, h = size.get(block.page or 0, (1, 1))
                for line in block.lines or []:
                    x0, y0, x1, y1 = line.bbox
                    box = (x0 / w, y0 / h, x1 / w, y1 / h)
                    final = Line(spread_words(line.text, box), box=box)
                    lines.append(final)
                    if getattr(line, 'words', None):
                        scored.append((final, line))
            if cancel.is_set():
                return Reading(self.id, self.family, 'failed', reason='cancelled')
            with Image.open(job.scan) as image, self._line_reader(doc, cancel) as recognize:
                lines[:] = _without_rows_across(lines, image.size)
                rows = table_rows(doc, image, spread_words, recognize)
                lines[:] = without_doubles(lines, rows)
                with image.convert('L') as gray:
                    rows = without_poems(lines, rows, gray)
                art = pictures(image)

                def read(gray, boxes):
                    return _read_margin_crops(gray, recognize, boxes)

                lines[:], rows = part_page(lines, rows, image, art, read)
                recover(without_pictures(covered(image, rows), art), lines, recognize, cancel, pointed=job.print == 'pointed')
                lines[:] = over_each_other(lines, image, read)
                strips = [*sideways(lines, image, recognize), *credits_beside(lines, image, recognize, art)]
                lines[:] = under_pictures(lines, image, art, read)
                if cancel.is_set():
                    return Reading(self.id, self.family, 'failed', reason='cancelled')
                with image.convert('L') as gray:
                    find_initials(gray, lines, recognize)
                    self._layout(job.page, lines, image, recognize, art)
                    put_beside(lines, strips, art)
                    for line, source in scored:
                        _attach_confidence(line, source)
                    low_quotes(gray, lines)
                    if not cancel.is_set() and (digits := _digit_reader()):
                        add_note_marks(gray, lines, digits)
                put_back(lines, rows)  # only now: a table's rows are no verse, no heading and no columns
            return Reading(self.id, self.family, 'ok' if lines else 'empty',
                           reason='model_fallback' if fallback and lines else '', lines=lines,
                           version=f'{heocr.__version__} ({model})', raw=doc.text)
        except OSError:
            return Reading(self.id, self.family, 'failed', reason='unreadable')
        except Exception:
            return Reading(self.id, self.family, 'failed', reason='bug')

    @contextmanager
    def _line_reader(self, doc, cancel):
        from heocr.ocr.tesseract import OcrUnavailable, Tesseract, _temporary_models

        engine = getattr(doc, '_ocr_engine', None)

        def recognize(crops):
            nonlocal engine
            if self.id == 'heocr-n2' and (crnn := getattr(doc, '_crnn', None)) is not None:
                return crnn.recognize_many(crops)
            if engine is None:
                return []
            # extract() closes its temporary traineddata when the page read ends.
            if not engine.tessdata.is_dir():
                previous = engine
                engine = Tesseract.find(previous.cmd, model=previous.released.name if previous.released else None)
                engine.hebrew_page = previous.hebrew_page
            try:
                results = engine.recognize_line_batch(crops, dpi=300)
            except OcrUnavailable:
                results = []
                for crop in crops:
                    if cancel.is_set():
                        break
                    try:
                        results.append(engine.recognize(crop, dpi=300, psm=7))
                    except OcrUnavailable:
                        results.append(None)
            return [' '.join(line.text for line in result.lines) if result else '' for result in results]

        with _temporary_models():
            yield recognize


def _file_stamp(path: Path) -> tuple[int, ...] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino


_n2_lock = threading.Lock()


def _n2_model() -> tuple[Path, str] | None:
    """Return a verified model, rechecking only when the files change."""
    development = os.environ.get('HEOCR_PROOFREADER_DEV_N2')
    path = Path(os.path.abspath(os.path.expanduser(development))) if development else RESOURCES / 'models' / 'n2.onnx'
    manifest = None if development else path.with_name('models.json')
    with _n2_lock:
        stamp = _file_stamp(path)
        if stamp is None:
            return None
        manifest_stamp = _file_stamp(manifest) if manifest else None
        if manifest and manifest_stamp is None:
            return None
        return _verified_n2(path, stamp, manifest, manifest_stamp)


@lru_cache(maxsize=1)
def _verified_n2(path: Path, stamp: tuple[int, ...], manifest: Path | None,
                 manifest_stamp: tuple[int, ...] | None) -> tuple[Path, str] | None:
    # The stamps are part of the cache key, and guard against changes during hashing.
    expected = None
    if manifest:
        try:
            data = json.loads(manifest.read_text(encoding='utf-8'))
            entries = data.get('files', data)
            entry = data.get('n2', entries.get('n2.onnx', entries.get('n2', {})))
            expected = entry.get('sha256') if isinstance(entry, dict) else entry
            if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', expected):
                return None
        except (OSError, ValueError, AttributeError):
            return None
    digest = hashlib.sha256()
    try:
        with path.open('rb') as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
    except OSError:
        return None
    actual = digest.hexdigest()
    if expected and actual != expected.lower():
        return None
    if _file_stamp(path) != stamp or (manifest and _file_stamp(manifest) != manifest_stamp):
        return None
    return path, actual


@lru_cache(maxsize=1)
def _n2_runtime_available() -> bool:
    try:
        from heocr.ocr import crnn
    except ImportError:
        return False
    # Since heocr#339 (after 0.4.1) the reader turns lines round with heocr's own code; before, it needed python-bidi.
    return callable(getattr(crnn, 'logical_with_order', None)) and all(
        importlib.util.find_spec(name) is not None for name in ('numpy', 'onnxruntime')
    )


def _processors() -> int:
    try:
        cores = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cores = os.cpu_count() or 1
    limit = os.environ.get('HEOCR_PROOFREADER_CPU_THREADS', '')
    if limit.isascii() and limit.isdecimal() and int(limit):
        cores = min(cores, int(limit))
    return cores


def _n2_threads() -> int:
    """The processors n2 may use: all but one, which stays for the ordinary reader."""
    return max(1, _processors() - 1)


_n2_sessions: dict[str, object] = {}


def _share_n2_session(digest: str) -> None:
    """Let heocr read with one n2 that stays loaded and uses several processors.

    heocr loads a line model anew for each call and runs it on one processor. The model's bytes, its input and its
    reading are heocr's own: only the session is another one. Other line models are left alone.
    """
    from heocr.ocr import crnn

    if getattr(crnn.CrnnReader, 'proofreader_n2', None) == digest:
        return
    original = getattr(crnn.CrnnReader, 'original', crnn.CrnnReader)

    class Reader(original):
        proofreader_n2 = digest

        def __init__(self, model, sha256, *args, **options):
            # heocr passes its own reading options (since 0.4.11 at least convention=). The loaded reader keeps them,
            # so one reader is kept per set of options; options that cannot be compared get a reader of their own.
            key = (sha256, args, tuple(sorted(options.items())))
            try:
                hash(key)
            except TypeError:
                key = None
            if sha256 != digest or key is None:
                super().__init__(model, sha256, *args, **options)
                return
            with _n2_lock:
                if key not in _n2_sessions:
                    import onnxruntime

                    super().__init__(model, sha256, *args, **options)
                    settings = onnxruntime.SessionOptions()
                    settings.intra_op_num_threads = _n2_threads()
                    settings.inter_op_num_threads = 1
                    settings.add_session_config_entry('session.intra_op.allow_spinning', '0')
                    self._session = onnxruntime.InferenceSession(
                        Path(model).read_bytes(), sess_options=settings, providers=['CPUExecutionProvider'])
                    _n2_sessions.clear()
                    _n2_sessions[key] = dict(vars(self))
                self.__dict__.update(_n2_sessions[key])

    Reader.original = original
    Reader.__name__ = original.__name__
    crnn.CrnnReader = Reader


def _digit_reader():
    """The bundled line model for single crops, whichever reader the page belongs to. None without it."""
    weights = _n2_model()
    if weights is None or not _n2_runtime_available():
        return None
    from heocr.ocr import crnn

    path, digest = weights
    _share_n2_session(digest)
    reader = crnn.CrnnReader(str(path), digest)
    reader.min_confidence = None  # It belongs to whole rows.
    return reader.recognize_many


class HeocrN2(Heocr):
    id = 'heocr-n2'

    def ready(self) -> str:
        if _n2_model() is None or not _n2_runtime_available():
            return 'no_model'
        return super().ready()

    def _models(self, job: PageJob) -> tuple[str, ...]:
        return (PRINT_MODELS.get(job.print, PRINT_MODELS['unknown']),)

    def _extract(self, job: PageJob, model: str, tell: dict | None = None):
        import heocr
        weights = _n2_model()
        if weights is None or not _n2_runtime_available():
            raise FileNotFoundError('n2 model or runtime unavailable')
        path, digest = weights
        options = {}
        if 'crnn_word_confidence' in signature(heocr.extract).parameters:
            options['crnn_word_confidence'] = True
        if job.print == 'pointed':
            options['ocr_photo_pieces'] = False
        options.update(_line_reader_options(), **(tell or {}))
        _share_n2_session(digest)

        def read(**more):
            return heocr.extract(str(job.scan.resolve()), tesseract=tesseract(), convert=False,
                                 repairs=False, ocr_model=model,
                                 crnn_model=str(path), crnn_sha256=digest, **{**options, **more})

        return _in_columns(job, read(), read)


def read_strips(job: PageJob, strips: list[Box], cancel: threading.Event) -> list[list[Word]]:
    """One local block read per strip, with word coordinates back on the scan. No transcription or services."""
    from heocr.models import files_for
    from heocr.ocr.tesseract import Tesseract, _temporary_models

    cmd = tesseract()
    if not cmd or cancel.is_set():
        return []
    answers = []
    with boxed.readable(job.scan) as scan, Image.open(scan) as image, _temporary_models():
        engine = Tesseract.find(cmd, model=files_for(PRINT_MODELS[job.print])[0])
        width, height = image.size
        for strip in strips:
            if cancel.is_set():
                return []
            bounds = tuple(round(value * size) for value, size in zip(strip, image.size * 2))
            x, y = bounds[:2]
            with image.crop(bounds) as crop:
                result = engine.recognize(crop, dpi=300, psm=6)
            words = []
            for line in result.lines:
                for word in line.words:
                    a, b, c, d = word.bbox
                    box = ((x+a)/width, (y+b)/height, (x+c)/width, (y+d)/height)
                    words.append(Word(word.text, box, exact=True))
            answers.append(words)
    return answers


def local_readers() -> list[Reader]:
    return [HeocrN2(), Heocr()]
