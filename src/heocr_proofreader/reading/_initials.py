"""The large first letter of a piece, two or three rows high, belongs to the first word beside it."""

import re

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
