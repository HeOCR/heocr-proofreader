"""How the rows of a boxed text stand: each row's side, which rows are one paragraph, and a list in two columns. Goes by the places
of the lines only, for the library Word export and for a frame that the proofreader marks."""
from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median


_ITEM = re.compile(r"[-–—•·*]|[.(]?(?:[0-9]{1,3}|[א-ת]{1,2}['׳]?)[.)](?![0-9])|\.[0-9]{1,3}\b")  # "1." can be read as ".1"


@dataclass(frozen=True)
class Piece:
    """A line, or the words ``start`` to ``stop`` (of those that are not empty) of a line that was read across two columns."""

    row: int
    start: int = 0
    stop: int | None = None


@dataclass
class Part:
    """A paragraph inside the frame."""

    pieces: list[Piece]
    align: str  # 'start', 'center', 'both' or 'end'


Cells = list[list[Part]]
"""What stands side by side, from the right: one cell, or the two columns of a list. A cell can be empty."""


@dataclass
class _Row:
    piece: Piece
    box: tuple[float, float, float, float]


def side(box, left: float, right: float) -> str:
    """The side on which one row stands between two edges."""
    before, after = (box[0] - left) / (right - left), (right - box[2]) / (right - left)
    if before < .05 and after < .15:
        return 'start'  # it fills the width
    if abs(before - after) <= .07:
        return 'center'
    return 'end' if before < .5 * after else 'start'


def goes_on(above, box, left: float, right: float) -> bool:
    """A full row, and under it one that begins at the right edge: one paragraph."""
    width = right - left
    return (above[0] - left) / width < .05 and (right - above[2]) / width < .15 and (right - box[2]) / width < .04


def _all_centred(boxes, left: float, right: float) -> bool:
    width = right - left
    margins = [((box[0] - left) / width, (right - box[2]) / width) for box in boxes]
    return all(abs(a - b) <= .07 for a, b in margins) and any(min(pair) > .12 for pair in margins)


def _in_two(lines, rows: list[_Row]) -> dict[int, tuple[_Row, _Row]]:
    """Single lines that were read across both columns, each cut at its widest gap. Only gaps in the same place in rows that follow
    one another are columns, and only words whose places were measured can show one."""
    gaps = {}
    for at, row in enumerate(rows):
        words = [token for token in lines[row.piece.row].tokens if token.text.strip()]
        if len(words) < 2 or not all(token.box and token.exact for token in words):
            continue
        white = [(a.box[0] - b.box[2], i + 1) for i, (a, b) in enumerate(zip(words, words[1:]))]
        widest, cut = max(white)
        if widest >= .035 and widest >= 3 * max([.004, *(gap for gap, i in white if i != cut)]):
            gaps[at] = words[cut].box[2], words[cut - 1].box[0], cut
    out = {}
    for at, (a, b, cut) in gaps.items():
        if any(min(b, gaps[near][1]) - max(a, gaps[near][0]) >= .02 for near in (at - 1, at + 1) if near in gaps):
            row, box = rows[at].piece.row, rows[at].box
            out[at] = (_Row(Piece(row, 0, cut), (b, *box[1:])), _Row(Piece(row, cut), (box[0], box[1], a, box[3])))
    return out


def _in_the_text(parts: list[Part], boxes: dict, lines, width: float) -> None:
    """In text with an uneven left edge a long row can stand in the middle by chance. It is a row of the text when it begins where the
    row beside it begins, or a little further in, as the first row of a paragraph."""
    def long(part: Part) -> bool:
        box = boxes[part.pieces[0]]
        return lines[part.pieces[0].row].kind == 'text' and box[2] - box[0] > .5 * width

    for order in (range(len(parts)), range(len(parts) - 1, -1, -1)):
        for at in order:
            if parts[at].align != 'center' or not long(parts[at]):
                continue
            edge = boxes[parts[at].pieces[0]][2]
            above = boxes[parts[at - 1].pieces[-1]][2] if at and parts[at - 1].align in ('start', 'both') else None
            below = boxes[parts[at + 1].pieces[0]][2] if at + 1 < len(parts) and parts[at + 1].align in ('start', 'both') else None
            if (any(other is not None and abs(other - edge) <= .015 * width for other in (above, below))
                    or below is not None and long(parts[at + 1]) and 0 < below - edge <= .08 * width):
                parts[at].align = 'start'


def _bands(rows: list[_Row]) -> list[list[_Row]] | None:
    """The rows from the top down, those at one height together, from the right. None when two lie on one another."""
    bands: list[list[_Row]] = []
    for row in sorted(rows, key=lambda row: row.box[1] + row.box[3]):
        if bands:
            first = bands[-1][0].box
            shared = min(first[3], row.box[3]) - max(first[1], row.box[1])
            if shared > .5 * min(first[3] - first[1], row.box[3] - row.box[1]):
                if any(min(other.box[2], row.box[2]) > max(other.box[0], row.box[0]) for other in bands[-1]):
                    return None
                bands[-1].append(row)
                continue
        bands.append([row])
    return [sorted(band, key=lambda row: -row.box[2]) for band in bands]


def _runs(bands: list[list[_Row]]) -> list[tuple[int, int]] | None:
    """The bands (first, and one after the last) of each list in two columns. None when rows stand side by side and make no list."""
    runs, at = [], 0
    while at < len(bands):
        if len(bands[at]) == 1:
            at += 1
            continue
        end, low, high = at, 0., 1.
        while end < len(bands) and len(bands[end]) == 2:
            right, left = bands[end]
            if min(high, right.box[0]) - max(low, left.box[2]) < .01:
                break
            low, high, end = max(low, left.box[2]), min(high, right.box[0]), end + 1
        if end - at < 2 or end < len(bands) and len(bands[end]) > 1:
            return None
        # One column can be longer. Alone in the left one a row is no ordinary row; in the right one it is, unless the other column
        # was read after it.
        while end < len(bands):
            row, = bands[end]
            later = any(other.piece.row > row.piece.row for band in bands[at:end] for other in band)
            if not (row.box[2] <= high and row.box[2] <= bands[at][1].box[2] + .1 and row.box[0] < low or row.box[0] >= low and later):
                break
            end += 1
        runs.append((at, end))
        at = end
    return runs


def layout(lines, rows, left: float | None = None, right: float | None = None, boxes=None) -> list[Cells] | None:
    """The ``rows`` (numbers of ``lines``, in order) between the edges of their frame, or without edges between their own. ``boxes``
    are their places with the page's tilt taken out. None when it is not clear: then nothing is said about them."""
    places = boxes or {row: lines[row].box for row in rows}
    if not rows or not all(places.get(row) for row in rows):
        return None
    found = [_Row(Piece(row), places[row]) for row in rows]
    cut = _in_two(lines, found)
    bands = _bands([part for at, row in enumerate(found) for part in cut.get(at, (row,))])
    if bands is None or (runs := _runs(bands)) is None:
        return None
    # Only the columns may have been read in another order than from the top down.
    last = -1
    groups: list[list[list[_Row]]] = []
    at = 0
    for start, end in [*runs, (len(bands), len(bands))]:
        if at < start:
            groups.append([[band[0]] for band in bands[at:start]])
            numbers = [band[0].piece.row for band in bands[at:start]]
            if numbers != sorted(numbers) or numbers[0] <= last:
                return None
            last = numbers[-1]
        if start < end:
            middle = max(band[1].box[2] for band in bands[start:end] if len(band) == 2)
            columns = [[row for band in bands[start:end] for row in band if (row.box[0] >= middle) == first] for first in (True, False)]
            numbers = [row.piece.row for column in columns for row in column]
            if min(numbers) <= last or any([row.piece.row for row in column] != sorted(row.piece.row for row in column) for column in columns):
                return None
            groups.append(bands[start:end])
            last = max(numbers)
        at = end
    alone = [band[0].box for group in groups for band in group if all(len(other) == 1 for other in group)]
    every = [row.box for band in bands for row in band]
    low, high = min(box[0] for box in every), max(box[2] for box in every)
    centred = bool(alone) and _all_centred(alone, left if left is not None else low, right if right is not None else high)
    if not centred and left is None and not runs and len(alone) > 1:  # no frame to measure by: rows of different lengths over one middle
        middles = [(box[0] + box[2]) / 2 for box in alone]
        widths = [box[2] - box[0] for box in alone]
        centred = max(abs(x - median(middles)) for x in middles) <= .015 and min(widths) < .85 * max(widths)
    out: list[Cells] = []
    for group in groups:
        if any(len(band) == 2 for band in group):
            middle = max(band[1].box[2] for band in group if len(band) == 2)
            for band in group:
                cells: Cells = [[], []]
                for row in band:
                    cells[row.box[0] < middle].append(Part([row.piece], 'start'))
                out.append(cells)
            continue
        parts: list[Part] = []
        above = None
        for (row,) in group:
            line = lines[row.piece.row]
            if (above is not None and not centred and line.starts is not True and line.kind == lines[above.piece.row].kind == 'text'
                    and (line.starts is False or not _ITEM.match(line.text) and goes_on(above.box, row.box, low, high))):
                parts[-1].pieces.append(row.piece)
                parts[-1].align = 'both'
            else:
                parts.append(Part([row.piece], 'center' if centred else side(row.box, low, high)))
            above = row
        if not centred:
            _in_the_text(parts, {row.piece: row.box for row, in group}, lines, high - low)
        out.append([parts])
    return out


def sides(lines, rows) -> dict[int, str] | None:
    """For a frame marked by hand "as printed": the side of each row, by the places of the rows alone."""
    if len(rows) == 1:  # it stands in the middle of the page's text, or it does not
        body = [line.box for line in lines if line.box and line.kind == 'text']
        box = lines[rows[0]].box
        if not box or len(body) < 3:
            return None
        left, right = median(own[0] for own in body), median(own[2] for own in body)
        if right - left < .2:
            return None
        return {rows[0]: 'start' if box[2] - box[0] > .8 * (right - left) else side(box, left, right)}
    if (found := layout(lines, rows)) is None:
        return None
    return {piece.row: part.align for cells in found for cell in cells for part in cell for piece in part.pieces}
