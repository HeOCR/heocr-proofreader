"""Read a page boundary using the printed prose margins and paragraph style."""

import re
from statistics import median

from heocr_proofreader.model import TextLine

BODY_KINDS = ('text', 'verse')
MARGIN_KINDS = ('page_number', 'running_head', 'footnote')
_SENTENCE_END = ('.', '?', '!', '…')
_DASH_END = re.compile(r'(?:^|\s)[-־]+$|[–—―−]+$|--+$')
_INNER_DASH = re.compile(r'(?<=\s)(?:[–—―−]+|--+)(?=\s)')
_CLOSING = '"\'”’״׳»)]}'
_LIST_START = re.compile(r'^\s*(?:[–—―−]|--|[-*•▪]\s|\(?\d{1,3}[.)]\s|\([א-ת]\)\s|[א-ת][.)]\s)')


_SPLIT_WORD = re.compile(r'[א-ת][\u0591-\u05c7]*[-‐‑־]$')
_MARKS_AT_END = re.compile(r'(?:\*+|[⁰¹²³⁴⁵⁶⁷⁸⁹]+\)?|\^\{[^{}]*\}|\[\^[^\[\]\s]+\]|(?<=[.!?…:,])\d{1,3}\)?)$')


def printed_body(lines: list[TextLine]) -> list[TextLine]:
    return [line for line in lines if line.kind not in MARGIN_KINDS and line.text.strip()]


def _column_rows(lines, edge):
    """Use the nearby lines in this column, even on a two-column page."""
    rows = []
    for line in lines:
        if line.kind != 'text' or not line.box:
            continue
        box = line.box
        overlap = min(box[2], edge[2]) - max(box[0], edge[0])
        if box[2] - box[0] >= .13 and overlap >= .65 * min(box[2] - box[0], edge[2] - edge[0]):
            rows.append(line)
    return rows


def _edges(rows):
    boxes = [row.box for row in rows]
    count = (len(boxes) + 1) // 2
    return (median(sorted(box[0] for box in boxes)[:count]),
            median(sorted((box[2] for box in boxes), reverse=True)[:count]))


def picture_fraction(lines, box) -> float | None:
    """The share of its own printed column occupied by a picture, if there is enough prose to measure it."""
    rows = _column_rows(lines, box)
    if len(rows) < 2:
        return None
    left, right = _edges(rows)
    return min(1.0, (box[2] - box[0]) / (right - left))


def _tolerance(width):
    # Keep a closing row that is even one normal type space short from
    # looking flush just because the page has wide margins.
    return min(.016, max(.006, .024 * width))


def _indent_votes(rows, left, right):
    tolerance = _tolerance(right - left)
    flush, indented = 0, 0
    for before, opening in zip(rows, rows[1:]):
        if (before.kind != 'text' or opening.kind != 'text' or not before.box or not opening.box
                or opening.starts is False or _LIST_START.match(opening.text)
                or opening.starts is not True and opening.paragraph == before.paragraph):
            continue
        inset = right - opening.box[2]
        if abs(before.box[2] - right) > tolerance or opening.box[0] >= right - .13:
            continue
        if abs(inset) <= tolerance:
            flush += 1
        elif tolerance < inset < .16 * (right - left):
            indented += 1
    return flush, indented


def _stanza_spacing(rows):
    """Short groups of printed rows separated by a recurring wide gap."""
    tops = sorted(line.box[1] for line in rows)
    gaps = [after-before for before, after in zip(tops, tops[1:]) if after-before > .01]
    if len(gaps) < 4:
        return False
    normal = median(sorted(gaps)[:len(gaps)//2])
    wide = [i for i, gap in enumerate(gaps) if gap >= 1.45 * normal]
    return (len(wide) * 2 >= len(gaps) - 1
            and any(2 <= b-a <= 3 for a, b in zip(wide, wide[1:])))


def _ends_dialogue(last_text, last_words, opening):
    dash = _DASH_END.search(last_words)
    if not dash:
        return False
    before_dash = last_words[:dash.start()].rstrip()
    if last_text != last_words or before_dash.endswith(_SENTENCE_END + tuple(_CLOSING) + (':',)):
        return True
    # A second dash early in a flush opening can close an interruption
    # which began at the end of the previous page.
    return not _INNER_DASH.search(' '.join(opening.split()[:8]))


def page_body(lines: list[TextLine]) -> list[TextLine]:
    """The lines of a page that a paragraph over the page break can belong to."""
    from ._verse import printed_rows

    return [line for line in printed_rows(printed_body(lines))[0] if line.kind != 'caption']


def page_breaks(pages: list[list[TextLine]]) -> list[bool]:
    """For each page (its lines), whether its first paragraph goes on from the page before it, or from the last one that has text.
    The window's checkbox and every export ask here."""
    from ._structure import structured

    joins, before = [], []
    for lines in structured(pages):
        body = page_body(lines)
        joins.append(continues_page(before, body))
        before = body or before
    return joins


def _ending(line: TextLine) -> str:
    """The line's text without the marks of notes and of bold at its end."""
    text = line.text.rstrip()
    last = next((token for token in reversed(line.tokens) if token.text.strip()), None)
    if last and any(stop >= len(last.text.rstrip()) for _, stop in last.sup):
        text = text[:len(text) - len(last.text.rstrip()) + min(start for start, stop in last.sup if stop >= len(last.text.rstrip()))]
    while found := _MARKS_AT_END.search(text):
        text = text[:found.start()].rstrip()
    return text


def continues_page(previous: list[TextLine], current: list[TextLine]) -> bool:
    """What ``page_breaks`` says of one page break. What the proofreader said goes first."""
    if not previous or not current:
        return False
    last, first = previous[-1], current[0]
    if last.kind != first.kind or first.kind not in BODY_KINDS:
        return False
    if first.starts is not None:
        return first.starts is False
    opening = first.text.lstrip('* ') if first.text.startswith('**') else first.text
    if first.kind != 'text' or _LIST_START.match(opening):
        return False
    last_text = _ending(last)
    if _SPLIT_WORD.search(last_text) and re.match(r'[א-ת]', opening):
        return True  # the page ends in the middle of a word
    last_words = last_text.rstrip(_CLOSING).rstrip()
    if not last_words or last_words.endswith(':') or _ends_dialogue(last_text, last_words, first.text):
        return False
    earlier = _column_rows(previous[:-1], last.box) if last.box else []
    later = _column_rows(current[1:], first.box) if first.box else []
    if not earlier or not later:  # the margins tell nothing: a sentence that has not ended goes on
        return not last_text.endswith((*_SENTENCE_END, *_CLOSING, ';'))
    tail, opening = earlier[-8:], later[:8]
    if _stanza_spacing(tail) or _stanza_spacing(opening):
        return False
    previous_left, previous_right = _edges(tail)
    current_left, current_right = _edges(opening)
    previous_width = previous_right - previous_left
    current_width = current_right - current_left
    if (last.box[0] > previous_left + _tolerance(previous_width)
            or last.box[2] - last.box[0] < .75 * previous_width
            or not -.045 <= current_right - first.box[2] <= _tolerance(current_width)):
        return False
    if not last_words.endswith(_SENTENCE_END):
        return True

    before_flush, before_indent = _indent_votes(previous, previous_left, previous_right)
    after_flush, after_indent = _indent_votes(current, current_left, current_right)
    return before_indent + after_indent > before_flush + after_flush
