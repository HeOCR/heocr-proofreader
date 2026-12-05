"""Read the small raised number of a note, "⁷)", in the text and at the note itself.

The readers leave such a number out, or take it for a letter or a sign. Beside its tall bracket it looks like nothing
else on a page, so it is found on the scan. The line model reads its digits once they are enlarged. A mark counts only
with its partner: the same number in the text and at a note, rising in both.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from functools import reduce
from statistics import median

from PIL import Image, ImageOps

from heocr_proofreader.model import Word
from heocr_proofreader.reading._coverage import _components, _union

RAISED = str.maketrans('0123456789', '⁰¹²³⁴⁵⁶⁷⁸⁹')
# Digits that fill up alike in small worn print.
ALIKE = {'3', '5', '6', '8', '9', '0'}, {'1', '4', '7'}
SIGNS, QUOTES = '.,:;!?…', '"״”'


@dataclass
class Mark:
    row: int
    digits: tuple  # pixels
    bracket: tuple
    letter: float
    first: bool  # nothing printed before it in its row
    read: set = field(default_factory=set)
    printed: bool = False  # an ordinary "1)" that the reader has read


def _is_bracket(gray, box, letter, side=1):
    """A thin bow that is open to the right, where the number stands; to the left with ``side=-1``."""
    import numpy as np

    with gray.crop(box) as crop:
        ink = np.asarray(crop, dtype=np.int16)
    ink = ink < (int(ink.min()) + np.percentile(ink, 90)) / 2
    rows = [np.flatnonzero(row) for row in ink]
    centres = [row.mean() if len(row) else np.nan for row in rows]
    count, width = len(rows), box[2] - box[0]
    parts = centres[:max(1, count // 5)], centres[2 * count // 5:3 * count // 5 + 1], centres[-max(1, count // 5):]
    if any(np.isnan(part).all() for part in parts):
        return False
    top, middle, bottom = (np.nanmean(part) for part in parts)
    thick = float(np.median([len(row) for row in rows if len(row)]))
    return side * ((top + bottom) / 2 - middle) >= (.12 if side > 0 else .28) * width and (thick <= .62 * width or thick <= .2 * letter)


def _number_beside(bracket, parts, letter, ground):
    """The small digits directly to the right of a bracket, as printed."""
    tall = bracket[3] - bracket[1]
    digits, edge = [], bracket[2]
    for box in sorted(box for box in parts if box[0] >= bracket[2] - .12 * letter and box != bracket):
        high = box[3] - box[1]
        if box[0] - edge > (.42 if digits else .8) * letter:
            break
        if (digits and high < .6 * (digits[0][3] - digits[0][1]) and box[0] - edge > .12 * letter
                and box[2] - box[0] <= .25 * letter):
            break  # The quotation sign of the word before the mark.
        if (digits and high < .5 * letter and box[2] - box[0] <= .6 * letter
                and box[1] >= min(d[1] for d in digits) - .1 * letter and box[3] <= max(d[3] for d in digits) + .12 * letter):
            digits.append(box)  # A piece of a broken digit.
            edge = max(edge, box[2])
            continue
        if high < .2 * letter:
            continue
        small = high <= .62 * letter
        if high > .75 * letter and box[3] > ground - .15 * letter:
            break  # A letter stands on the line, a raised number above it.
        if not (.25 * letter <= high <= letter and box[2] - box[0] <= .8 * letter
                and box[3] <= bracket[3] - (.06 if small else .25) * tall
                and -.6 * letter <= box[1] - bracket[1] <= (.65 if small else .45) * letter):
            break
        digits.append(box)
        edge = box[2]
    if not 1 <= len(digits) <= 7:
        return None
    found = reduce(_union, digits)
    return found if found[3] - found[1] <= letter and found[2] - found[0] <= 1.8 * letter else None


def find_marks(gray: Image.Image, boxes) -> list[Mark]:
    """Small numbers beside a bracket in the rows of these boxes, in reading order."""
    width, height = gray.size
    parts = [box for box, _ in _components(gray)]
    marks = []
    for row, (x0, y0, x1, y1) in enumerate(boxes):
        left, right, top, bottom = (x0 - .035) * width, (x1 + .04) * width, y0 * height, y1 * height
        high = bottom - top
        own = [b for b in parts if left <= (b[0] + b[2]) / 2 <= right and b[3] - b[1] < 1.3 * high
               and top - .15 * high <= (b[1] + b[3]) / 2 <= bottom + .15 * high]
        letters = [b[3] - b[1] for b in own if b[3] - b[1] >= .3 * high and b[2] - b[0] >= .45 * (b[3] - b[1])]
        if len(letters) < 3:
            continue
        letter = median(letters)
        ground = median(b[3] for b in own if b[3] - b[1] >= .3 * high and b[2] - b[0] >= .45 * (b[3] - b[1]))
        for box in own:
            tall, wide = box[3] - box[1], box[2] - box[0]
            if not (.85 * letter <= tall <= 2.1 * letter and .12 * tall <= wide <= .5 * tall):
                continue
            digits = _number_beside(box, own, letter, ground)
            if digits and any(0 <= other[0] - digits[2] <= .6 * letter and abs(other[1] - box[1]) <= .12 * tall
                              and abs(other[3] - box[3]) <= .12 * tall and .6 * wide <= other[2] - other[0] <= 1.6 * wide
                              and _is_bracket(gray, other, letter, -1) for other in own):
                continue  # "(?)" and "(3)"
            if digits and not any(mark.digits == digits for mark in marks) and _is_bracket(gray, box, letter):
                first = not any(b[0] > digits[2] and b[3] - b[1] >= .4 * letter for b in own)
                marks.append(Mark(row, digits, box, letter, first))
    return sorted(marks, key=lambda mark: (mark.row, -mark.digits[0]))


def _is_one(gray, box):
    """A "1" in heavy print, which the line model often leaves out: an upright stem on a broader foot."""
    import numpy as np

    wide, high = box[2] - box[0], box[3] - box[1]
    if high < 8 or not .22 * high <= wide <= .6 * high:
        return False
    with gray.crop(box) as crop:
        ink = np.asarray(crop, dtype=np.int16)
    ink = ink < (int(ink.min()) + np.percentile(ink, 95)) / 2
    breadth = ink.sum(axis=1)
    foot, stem, head = (np.median(part) for part in (breadth[-max(1, high // 7):], breadth[2 * high // 5:3 * high // 4], breadth[:max(1, high // 6)]))
    return bool(stem and foot >= 1.25 * stem and foot >= head and ink.any(axis=1).all()
                and (ink.sum(axis=0) >= .8 * high).any())


def _enlarged(gray, box):
    pad = max(1, round(.12 * (box[3] - box[1])))
    with gray.crop((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)) as crop:
        paper = sorted(crop.tobytes())[int(.9 * crop.width * crop.height)]
        with crop.resize((max(1, round(44 * crop.width / crop.height)), 44), Image.Resampling.LANCZOS) as large:
            return ImageOps.expand(large, border=(14, 8), fill=paper)


def _number(text):
    text = (text or '').strip(" .,'`)(-–")
    text = {'l': '1', 'I': '1', 'i': '1', '|': '1'}.get(text, text)
    return {int(text)} if text.isascii() and text.isdecimal() and len(text) <= 3 and int(text) else set()


def _alike(read, number):
    a, b = str(read), str(number)
    return len(a) == len(b) and all(x == y or any(x in group and y in group for group in ALIKE) for x, y in zip(a, b))


def _fit(read, number):
    if number in read:
        return 2
    if not read:
        return 0
    if any(_alike(value, number) for value in read):
        return .9
    return .4 if any(len(str(value)) < len(str(number)) and str(value) in str(number) for value in read) else -9


def pair_marks(body: list[Mark], notes: list[Mark]) -> list[tuple[int, int, int]]:
    """(place in the text, place at a note, number) for the marks that fit each other."""
    pairs = []
    for i, one in enumerate(body):
        if not one.read:
            continue  # In the text, what looks like a mark and can't be read is nearly always a pair of letters.
        for j, two in enumerate(notes):
            if not two.read and not two.first:
                continue  # "י׳)" in the middle of a note looks like a mark that can't be read.
            near = {number for value in one.read | two.read for number in range(1, 100) if _alike(value, number)}
            agreed = one.read & two.read
            for number in sorted(one.read | two.read | near):
                if agreed and number not in agreed and not any('8' in str(value) for value in agreed):
                    continue  # Two readings that agree are wrong only where small print fills up to an 8.
                weight = _fit(one.read, number) + _fit(two.read, number)
                if weight >= 1.7:
                    pairs.append((i, j, number, weight))
    pairs.sort()
    best = []
    for k, (i, j, number, weight) in enumerate(pairs):
        chain = weight - (0 if number == 1 else .3), [k]
        for m in range(k):
            a, b, before, _ = pairs[m]
            if a < i and b < j and before < number:
                total = (best[m][0] + weight - .6 * (number - before - 1) - .5 * sum(bool(mark.read) for mark in body[a+1:i])
                         - .7 * sum(mark.first for mark in notes[b+1:j]) - .1 * (j - b - 1))
                if total > chain[0]:
                    chain = total, best[m][1] + [k]
        best.append(chain)
    if not best:
        return []
    chain = [pairs[k] for k in max(best, key=lambda item: item[0])[1]]

    def sure(number, weight):
        # Small print fills up: 3, 5 and 6 are read as 8 on both sides.
        return weight >= 4 and '8' not in str(number)

    def held(k, step):
        """An unbroken row of numbers leads from here to one that was read the same twice, or to the first or last mark."""
        while True:
            i, j, number, _ = chain[k]
            if not 0 <= k + step < len(chain):
                rest, more = (body[:i], notes[:j]) if step < 0 else (body[i+1:], notes[j+1:])
                return not any(m.read for m in rest) and not any(m.first or m.read for m in more) and (step > 0 or number == 1)
            a, _, other, weight = chain[k + step]
            if abs(other - number) != 1 or any(mark.read for mark in body[min(a, i)+1:max(a, i)]):
                return False
            if sure(other, weight):
                return True
            k += step

    alone = (len(chain) == 1 and sum(mark.first or bool(mark.read) for mark in notes) == 1 and notes[chain[0][1]].first
             and sum(bool(mark.read) for mark in body) <= 1
             # Only one of the two could be read, or both alike. "14" in the text doesn't fit a note that says 1.
             and chain[0][3] in (2, 2.9, 4))
    return [(i, j, number) for k, (i, j, number, weight) in enumerate(chain)
            if sure(number, weight) or alone or held(k, -1) and held(k, 1)]


def _letters(text):
    return re.sub(r'[^0-9A-Za-zא-ת]', '', text)


def _count(text):
    """Printed words, also where "ז'י'" was read without its space."""
    return sum(bool(_letters(word)) for word in re.sub(r"(?<=['׳])(?=[א-ת])", ' ', text).split())


def _like(words, text):
    return SequenceMatcher(None, _letters(''.join(word.text for word in words)), _letters(text), autojunk=False).ratio()


def _cuts(words, parts):
    """Where the row's words divide between the parts of the row that were read again."""
    count = len(words)
    scores = {(0, 0): (0, [])}
    for k, part in enumerate(parts):
        size, following = len(_letters(part)), {}
        printed = _count(part)
        for (_, start), (total, cuts) in scores.items():
            for end in ([count] if k == len(parts) - 1 else range(start, count + 1)):
                gain = (_like(words[start:end], part) if size else -float(bool(_letters(''.join(w.text for w in words[start:end]))))) * max(1, size)
                # A short word that was read otherwise here stays on its side of the mark.
                gain -= .6 * abs(_count(' '.join(word.text for word in words[start:end])) - printed)
                if (k + 1, end) not in following or total + gain > following[k + 1, end][0]:
                    following[k + 1, end] = total + gain, cuts + [end]
        scores = following
    return scores[len(parts), count][1][:-1]


def _without_remains(words, part, at_start, at_end, opened, in_note):
    """Drop what a reader made of the number beside this part of the row. Also gives the signs of the sentence that stood
    there: the one after a mark often hangs on the word before it. ``at_start`` and ``at_end`` are the numbers beside it, or 0."""
    words, signs = list(words), ['', '']
    # Some readers did read the number: "11(" or "1)".
    if words and at_start and re.fullmatch(rf'[()]*{at_start}[()]*', words[0].text):
        words = words[1:]
    elif words and at_end and re.fullmatch(rf'[()]*{at_end}[()]*', words[-1].text):
        words = words[:-1]
    for edge, wanted in ((0, at_start), (-1, at_end)):
        for _ in range(2):
            if not wanted or not words:
                break
            text = words[edge].text
            rest = words[1:] if edge == 0 else words[:-1]
            if not _letters(text):
                if re.search(r'[-–—―=]', text):
                    break
            elif len(_letters(text)) > 2 or _letters(text) in {_letters(word) for word in part.split()[:2] + part.split()[-2:]} \
                    or _like(rest, part) < _like(words, part):
                break
            elif (re.search('[א-ת]', text) and _count(' '.join(word.text for word in words)) <= _count(part)
                  and not (rest and _like([rest[edge]], part.split()[edge]) >= .7)):
                break  # A short word that was read otherwise here: "ו'." and "ז'."
            signs[edge] = signs[edge] or ''.join(char for char in text if char in SIGNS)
            words = rest
    if at_end and words:
        last = words[-1].text
        seen = part.split()[-1].rstrip(SIGNS + QUOTES + ')') if part.split() else ''
        # In a note the sentence ends before the next number: "שם. ²) כתב יד".
        tail = re.search(rf'[{re.escape(SIGNS + QUOTES)}]*$', last)[0]
        bare = last if in_note or not any(char in SIGNS for char in tail) else last[:len(last) - len(tail)]
        signs[-1] = signs[-1] or last[len(bare):]
        if bare.endswith(')') and not opened:
            bare = bare.rstrip(")'")  # It is the bracket of the mark.
        if not in_note and _letters(seen) and bare != seen and bare.startswith(seen) and len(bare) - len(seen) <= 2 and bare[-1] not in ')"״':
            bare = seen
        if bare and bare != last:
            words[-1] = replace(words[-1], text=bare, letter_sure=(), letter_margins=(), alternative=None)
    return words, signs


def _printed_marks(rows, raised, size):
    """Marks in full-size digits. Some books raise the number in the text only, or only at the note."""
    width, height = size
    marks = []
    for row, line in enumerate(rows):
        if any(mark.row == row and mark.first for mark in raised):
            continue
        found = re.fullmatch(r'\(?([0-9]{1,2})\)', line.words[0].text) if line.kind == 'footnote' else None
        if found and int(found[1]):
            x0, y0, x1, y1 = line.box
            box = round(x1 * width) - 1, round(y0 * height), round(x1 * width), round(y1 * height)
            marks.append(Mark(row, box, box, (y1 - y0) * height / 2, True, {int(found[1])}, True))
    return marks


def add_note_marks(gray: Image.Image, lines, read) -> None:
    """Put the raised numbers of the notes into the rows. ``read`` reads crops of single rows."""
    rows = [line for line in lines if line.box and line.words and line.kind in ('text', 'verse', 'heading', 'footnote')]
    if not any(line.kind == 'footnote' for line in rows):
        return
    marks = find_marks(gray, [line.box for line in rows])
    marks += _printed_marks(rows, marks, gray.size)
    marks.sort(key=lambda mark: (mark.row, -mark.digits[0]))
    body = [mark for mark in marks if rows[mark.row].kind != 'footnote']
    notes = [mark for mark in marks if rows[mark.row].kind == 'footnote']
    if not body or not notes:
        return
    raised = [mark for mark in marks if not mark.printed]
    for mark, text in zip(raised, read([_enlarged(gray, mark.digits) for mark in raised]) if raised else ()):
        mark.read = _number(text) or ({1} if not (text or '').strip() and _is_one(gray, mark.digits) else set())
    found = {}
    for i, j, number in pair_marks(body, notes):
        for mark in (body[i], notes[j]):
            if not mark.printed:
                found.setdefault(mark.row, []).append((mark, number))
    width, height = gray.size
    jobs = []
    for row, own in found.items():
        x0, y0, x1, y1 = rows[row].box
        pad = .12 * (y1 - y0)
        top, bottom = max(0, round((y0 - pad) * height)), min(height, round((y1 + pad) * height))
        edges = [round((x1 + .004) * width), *(x for mark, _ in own for x in (mark.digits[2] + 1, mark.bracket[0] - 1)),
                 round((x0 - .004) * width)]
        parts = [(left, top, right, bottom) if right - left >= .5 * mark_size else None
                 for right, left in zip(edges[::2], edges[1::2]) for mark_size in (own[0][0].letter,)]
        jobs.append((row, own, parts))
    crops = [gray.crop(part) for _, _, parts in jobs for part in parts if part]
    answers = iter(read(crops)) if crops else iter(())
    for row, own, parts in jobs:
        texts = [(next(answers, '') or '') if part else '' for part in parts]
        line = rows[row]
        cuts = [0, *_cuts(line.words, texts), len(line.words)]
        words, before = [], ''
        for k, (start, end) in enumerate(zip(cuts, cuts[1:])):
            part, (after, following) = _without_remains(
                line.words[start:end], texts[k], own[k-1][1] if k else 0, own[k][1] if k < len(own) else 0,
                sum(word.text.count('(') - word.text.count(')') for word in line.words[:max(start, end - 1)]) > 0
                or end > start and '(' in line.words[end - 1].text, line.kind == 'footnote')
            if k:
                # The sign after the mark: as read beside it, as left of what stood there, or from the word before it.
                seen = re.match(rf"[ )']*([{re.escape(SIGNS)}]+)", texts[k])
                if part and part[0].text[:1] in SIGNS:
                    bare = part[0].text.lstrip(SIGNS)
                    after = after or part[0].text[:len(part[0].text) - len(bare)]
                    part = [replace(part[0], text=bare), *part[1:]] if bare else part[1:]
                words[-1].text += seen[1] if seen and len(seen[1]) >= len(before) else before or after
                # "— ²)": the dash between two notes, which the reader put behind the number it couldn't read.
                if part and re.fullmatch(r"[-–—―]+[ ()'.,]*", part[0].text) and not re.match(r'\s*[-–—―]', texts[k]):
                    dash, part = replace(part[0], text=part[0].text[0]), part[1:]
                    if part and re.fullmatch(rf'[()]*{own[k-1][1]}[()]*', part[0].text):
                        part = part[1:]
                    if re.search(r'[-–—―]\W*$', texts[k-1]) and not (len(words) > 1 and words[-2].text[-1:] in '-–—―'):
                        words.insert(-1, dash)
            before = following
            words += part
            if k < len(own):
                mark, number = own[k]
                box = _union(mark.bracket, mark.digits)
                words.append(Word(str(number).translate(RAISED) + ')',
                                  (box[0] / width, box[1] / height, box[2] / width, box[3] / height), exact=True))
        line.words = words
        if line.kind == 'footnote' and own and own[0][0].first:
            line.note = words[0].text if words else line.note
