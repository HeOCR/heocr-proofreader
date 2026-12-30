"""The large first letter of a piece, two or three rows high, belongs to the first word beside it."""

import re
from difflib import SequenceMatcher
from statistics import median

from PIL import Image, ImageOps

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._coverage import _components

_LETTER = re.compile('[א-ת]')


def _joined(letter, word):
    """The word with its first letter. A score for each letter is kept only when both have one."""
    word.text = letter.text[0] + word.text
    for name in ('letter_sure', 'letter_margins'):
        one, rest = getattr(letter, name), getattr(word, name)
        setattr(word, name, (*one[:1], *rest) if one and rest else ())
    word.sure = min(letter.sure, word.sure) if None not in (letter.sure, word.sure) else word.sure
    if letter.box and word.box:
        word.box = word.box[0], min(letter.box[1], word.box[1]), max(letter.box[2], word.box[2]), word.box[3]
    word.alternative = None


def _beside(lines, box, normal):
    """The rows that begin at a large letter, when they are such rows: at least two, set in, over a full row that begins at the letter's
    own edge. The first of them doesn't reach over the letter, so nothing was read there yet."""
    left, top, right, bottom = box
    near = sorted((line for line in lines if line.kind == 'text' and line.box and len(line.words) > 1 and line.box[0] < left
                   and top - normal < line.box[1] < bottom + 1.5 * normal and abs(line.box[2] - right) < .06), key=lambda line: line.box[1])
    inset = [line for line in near if (line.box[1] + line.box[3]) / 2 < bottom]
    under = near[len(inset):]
    if (len(inset) < 2 or not under or abs(inset[0].box[1] - top) > normal or abs(under[0].box[2] - right) > .015
            or not -.01 <= left - inset[0].box[2] <= .04 or not _LETTER.match(inset[0].words[0].text)):
        return None
    for line in inset[1:]:
        # What was made of the letter's lower part stands first in the row beside it.
        made = next((n for n, word in enumerate(line.words) if len(re.findall('[א-ת]', word.text)) > 1), None)
        if line.box[2] > left + .01 and (made is None or made > 2):
            return None
    return inset


def _as_a_row(gray, box, row):
    """The row with the large letter before it in the row's own size, as a line reader knows print."""
    width, height = gray.size
    left, top, right, bottom = (round(value * size) for value, size in zip(box, (width, height) * 2))
    x0, y0, x1, y1 = round(row[0] * width), round(row[1] * height), min(left - 1, round(row[2] * width) + 2), round(row[3] * height)
    with gray.crop((x0, y0, x1, y1)) as text, gray.crop((left, top, right, bottom)) as letter:
        parts = [part for part, _ in _components(text) if part[3] - part[1] >= .3 * text.height]
        high = median(part[3] - part[1] for part in parts) if parts else .7 * text.height
        foot = median(part[3] for part in parts) if parts else .9 * text.height
        gap = max(2, round(.15 * high))
        with letter.resize((max(1, round(letter.width * high / letter.height)), max(1, round(high))), Image.Resampling.LANCZOS) as small:
            edge = max((part[2] for part in parts), default=text.width)
            whole = Image.new('L', (edge + gap + small.width + gap, text.height), sorted(text.tobytes())[text.width * text.height * 9 // 10])
            whole.paste(text, (0, 0))
            whole.paste(small, (edge + gap, max(0, round(foot - high))))
    with whole, whole.resize((round(44 * whole.width / whole.height), 44), Image.Resampling.LANCZOS) as large:
        return ImageOps.expand(large, border=8, fill=255)


def _beside_it(gray, box, row):
    """The row as far as the letter."""
    width, height = gray.size
    with gray.crop((round(row[0] * width), round(row[1] * height), round(box[0] * width) - 1, round(row[3] * height))) as text, \
            text.resize((round(44 * text.width / text.height), 44), Image.Resampling.LANCZOS) as large:
        return ImageOps.expand(large, border=8, fill=255)


def _first_letter(row, word):
    """The letter as read before its row. The word has to be the one that was read there, longer by this letter only: some readers
    give the whole word without telling that its row begins at the letter."""
    with_it, before = (re.sub('[^א-ת]', '', text.split()[0]) if text and text.split() else '' for text in (row, word))
    same = len(with_it) == len(before) + 1 and SequenceMatcher(None, with_it[1:], before, autojunk=False).ratio() >= .75
    return with_it[0] if before and same else ''


def find_initials(gray, lines, recognize) -> None:
    """Add the large first letters that no reader has read, each as a row of its own for ``join_initials``. ``recognize`` reads pictures
    of rows."""
    rows = [line.box[3] - line.box[1] for line in lines if line.kind == 'text' and line.box and len(line.words) > 2]
    if len(rows) < 6:
        return
    normal, (width, height) = median(rows), gray.size
    found = []
    for left, top, right, bottom in (box for box, _ in _components(gray)):
        high, wide = (bottom - top) / height / normal, (right - left) / (bottom - top)
        box = left / width, top / height, right / width, bottom / height
        if not (1.4 <= high <= 4.5 and .3 <= wide <= 1.4) or any(
                line.box and len(line.text) <= 3 and line.box[0] < box[2] and line.box[2] > box[0]
                and line.box[1] < box[3] and line.box[3] > box[1] for line in lines):
            continue  # no letter of that size, or one that was read
        if inset := _beside(lines, box, normal):
            found.append((box, inset))
    if not found or len(found) > 12:
        return
    pictures = [_as_a_row(gray, box, inset[0].box) for box, inset in found]
    over = [(line, box) for box, inset in found for line in inset[1:] if line.box[2] > box[0] + .01]
    answers = list(recognize(pictures + [_beside_it(gray, box, line.box) for line, box in over]))
    if len(answers) != len(found) + len(over):
        return
    without = {id(line): answer for (line, _), answer in zip(over, answers[len(found):])}
    for (box, inset), row in zip(found, answers):
        if not (letter := _first_letter(row, inset[0].words[0].text)):
            continue
        lines.append(Line([Word(letter, box, exact=True)], 'text', box))
        for line in inset[1:]:
            if id(line) in without:
                again = (without[id(line)] or '').split()
                # A number or a letter goes only when the row was read again without it.
                while (len(re.findall('[א-ת]', (made := line.words[0].text))) < 2 and made not in again[:1]
                       and (again or not re.search(r'[^\W_]', made))):
                    del line.words[0]
                line.box = line.box[0], line.box[1], inset[0].box[2], line.box[3]


def join_initials(lines, normal) -> set:
    """Join a letter that was read as a row of its own to the row that begins beside it. The row under that one has to begin beside the
    letter too, and a full row under both has to begin at the letter's own edge: so it is no letter in the margin and no item of a list.
    Returns the ids of the rows that only look indented because the letter stands there."""
    beside = set()
    for line in [line for line in lines if line.kind == 'text' and line.box and len(line.words) == 1 and _LETTER.fullmatch(line.text)]:
        left, top, right, bottom = line.box
        if bottom - top < 1.5 * normal:
            continue
        rows = sorted((other for other in lines if other is not line and other.kind == 'text' and other.box and len(other.words) > 1
                       and other.box[0] < left and other.box[2] > left - .04 and top - normal < other.box[1] < bottom + 2 * normal),
                      key=lambda other: other.box[1])
        inset = [other for other in rows if abs(other.box[2] - left) <= .02 and other.box[1] < bottom - .2 * normal]
        under = [other for other in rows if not any(other is each for each in inset)]
        if (len(inset) < 2 or abs(inset[0].box[1] - top) > normal or not under or under[0].box[1] < inset[-1].box[1]
                or abs(under[0].box[2] - right) > .015 or not _LETTER.match(inset[0].words[0].text)):
            continue
        first = inset[0]
        _joined(line.words[0], first.words[0])
        first.box = first.box[0], first.box[1], right, first.box[3]
        lines[:] = [other for other in lines if other is not line]
        beside.update(id(other) for other in inset[1:])
    return beside


def join_first(line, normal):
    """The same where the letter was read into its row as a word: only for the first row under a title, and only when the row is as high
    as the letter."""
    if (len(line.words) > 2 and line.box[3] - line.box[1] > 1.4 * normal and re.fullmatch('[א-ת][:.,]?', line.words[0].text)
            and _LETTER.match(line.words[1].text)):
        _joined(line.words[0], line.words[1])
        del line.words[0]
