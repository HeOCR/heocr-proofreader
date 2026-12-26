"""Paragraphs that only the print shows: the items of a lettered list, and the summary under a chapter's title.

Both rules come from HeOCR_Join, a script that a volunteer proofreader (GitHub: ehud-s) wrote and shared in issue 291; the code here
is new. What the proofreader said about a paragraph (``starts``) is never changed.
"""

from dataclasses import replace
import re
from statistics import median

_ITEM = re.compile(r'^\s*\(?(?:([א-ת]{1,2})|(\d{1,3}))[.)]\s+\S')
_ONES, _TENS = ' אבגדהוזחט', ' יכלמנסעפצ'
_NUMBERS = {('טו' if n == 15 else 'טז' if n == 16 else (_TENS[n // 10] + _ONES[n % 10]).replace(' ', '')): n for n in range(1, 100)}
_ALIGNED = .035  # of the page's width
_PASSED = ('page_number', 'running_head', 'footnote')


def structured(pages):
    """The pages (each a list of lines) with a new paragraph at every item of a list, and a chapter's summary as one paragraph."""
    return _with_items([_with_summary(lines) for lines in pages])


def _edges(lines):
    """The left and right edge of the page's prose: the wider half of its long rows."""
    boxes = sorted((line.box for line in lines if line.kind == 'text' and line.box and len(line.text) >= 35), key=lambda box: box[0] - box[2])
    if len(boxes) < 3:
        return None
    wide = boxes[:max(3, (len(boxes) + 1) // 2)]
    return median(box[0] for box in wide), median(box[2] for box in wide)


def _items(lines):
    """The rows that open with א. or (3), as (row, whether a digit, number, how far in from the right edge)."""
    if not (edges := _edges(lines)):
        return []
    found = []
    for row, line in enumerate(lines):
        if line.kind == 'text' and line.box and (match := _ITEM.match(line.text)):
            letters, digits = match.groups()
            inset = edges[1] - line.box[2]
            if (number := int(digits) if digits else _NUMBERS.get(letters)) and -.045 <= inset <= .115:
                found.append((row, bool(digits), number, inset))
    return found


def _with_items(pages):
    """One letter with a full stop can open any sentence. Two rows in turn that open with א. and ב. at one distance from the edge,
    with nothing but prose between them, are a list, also when a page ends between them."""
    items = [_items(lines) for lines in pages]
    starts = [set() for _ in pages]

    def follow(a, b):
        return a[1] == b[1] and b[2] == a[2] + 1 and abs(a[3] - b[3]) <= _ALIGNED

    def prose(lines):
        return all(line.kind in ('text', *_PASSED) for line in lines)

    for page, (lines, own) in enumerate(zip(pages, items)):
        for a, b in zip(own, own[1:]):
            if follow(a, b) and prose(lines[a[0]:b[0]]):
                starts[page] |= {a[0], b[0]}
        if own and page + 1 < len(pages) and items[page + 1]:
            a, b = own[-1], items[page + 1][0]
            if follow(a, b) and prose(lines[a[0]:]) and prose(pages[page + 1][:b[0]]):
                starts[page].add(a[0])
                starts[page + 1].add(b[0])
    return [[replace(line, starts=True) if row in rows and line.starts is None else line for row, line in enumerate(lines)]
            for lines, rows in zip(pages, starts)]


def _with_summary(lines):
    """Under a chapter's title: two or more rows of one width in the middle of the page, then white, then prose at full width."""
    if not (edges := _edges(lines)):
        return lines
    left, right = edges
    width = right - left

    def centred(line):
        return (line.kind == 'text' and line.box and line.starts is None and line.box[0] > left + .035 and line.box[2] < right - .035
                and abs(line.box[0] + line.box[2] - left - right) < .05)

    for title, line in enumerate(lines):
        if line.kind != 'heading':
            continue
        first = title + 1
        if first < len(lines) and lines[first].kind == 'text' and lines[first].box and lines[first].box[2] - lines[first].box[0] >= .93 * width:
            first += 1  # a second title as wide as the page
        end = first
        while end < len(lines) and centred(lines[end]):
            end += 1
        rows = lines[first:end]
        if len(rows) < 2 or end == len(lines) or lines[end].kind != 'text' or not lines[end].box:
            continue
        widths = [row.box[2] - row.box[0] for row in rows]
        full = widths[:-1]  # the last row can be shorter
        below = lines[end].box
        if (min(full) >= .45 * width and max(full) - min(full) <= .08 * width and widths[-1] <= max(full) + .02
                and below[1] - rows[-1].box[3] >= .015 and below[0] <= left + .035 and below[2] - below[0] >= .65 * width):
            return [*lines[:first], *(replace(row, paragraph=rows[0].paragraph) for row in rows), *lines[end:]]
    return lines
