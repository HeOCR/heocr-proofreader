"""The rows of a ruled table as lines. heocr gives the words of its cells but no places; those come from the rules on the scan."""
from __future__ import annotations

from dataclasses import dataclass
from difflib import get_close_matches

from .. import tables
from ..model import Line


@dataclass
class Rows:
    table: tables.Table
    lines: list[Line]
    ruled: bool = True  # whether its rules are on the scan


def table_rows(document, image, spread, recognize) -> list[Rows]:
    """For each table of the page its lines, from the top down. A table's row is one line, its words in their cells. When a cell of
    the row has more than one printed line, every cell has lines of its own, and a cell over several rows always has. ``paragraph``
    tells them apart: one for a row or a cell.
    ``spread`` puts the words of a text into a box. ``recognize`` reads the cells that heocr left empty though there is print in them,
    and those it does not know, as in a column that is open at the side."""
    blocks = [block for block in document.blocks if getattr(block, 'kind', '') == 'table' and block.cells]
    if not blocks:
        return []
    try:
        return _tables(blocks, document, image, spread, recognize)
    except Exception:  # without its table the page is still read, as it was before tables were known
        return []


def _tables(blocks, document, image, spread, recognize) -> list[Rows]:
    size = {page.index: (page.width, page.height) for page in document.pages}
    found, out = tables.find(image), []
    with image.convert('L') as gray:
        for block in blocks:
            w, h = size.get(block.page or 0, (1, 1))
            box = tuple(float(value) / by for value, by in zip(block.bbox or (0, 0, w, h), (w, h, w, h)))
            rows = _lines(block, box, found, gray, spread, lambda places: _read(image, places, recognize))
            if rows.lines:
                out.append(rows)
    return out


def _lines(block, box, found, gray, spread, read) -> Rows:
    width = max(sum(cell.colspan for cell in row) for row in block.cells)
    table, first_row, first_col = _places(box, found, len(block.cells), width)
    lines, number = [], 0
    for r in range(table.rows):
        row = block.cells[r - first_row] if 0 <= r - first_row < len(block.cells) else ()
        cells, known, at, tall = [], set(), 0, set()
        for cell in row:
            left = at if block.direction == 'ltr' else width - at - cell.colspan
            at += cell.colspan
            texts = [text for text in cell.text.split('\n') if text.strip()]
            if texts and left >= 0:
                known.update(range(first_col + left, first_col + left + cell.colspan))
                place = _ink(gray, _wide_box(table, r, first_col + left, first_col + left + cell.colspan - 1)) or _within(
                    table.cell_box(r, first_col + left))
                step = (place[3] - place[1]) / len(texts)
                cells.append([(text, (place[0], place[1] + n * step, place[2], place[1] + (n + 1) * step)) for n, text in enumerate(texts)])
                if _over_rows(table, r, first_col + left):
                    tall.add(id(cells[-1]))
        empty = set(range(table.cols)) - known
        for first, last in table.pieces(r):
            top, foot = table.spans[r, first]
            if r == top and empty.issuperset(range(first, last + 1)):
                box = _around((table.cell_box(top, first), table.cell_box(foot, last)))
                if cell := [(text, place) for place, text in read(_printed_rows(gray, box))]:
                    cells.append(cell)
                    if foot > top:
                        tall.add(id(cell))
        cells.sort(key=lambda cell: cell[0][1][0], reverse=block.direction != 'ltr')
        if all(len(cell) == 1 for cell in cells if id(cell) not in tall):
            groups: list[list] = []  # the cells between two that go over several rows are one line
            for cell in cells:
                if groups and id(cell) not in tall and id(groups[-1][-1]) not in tall:
                    groups[-1].append(cell)
                else:
                    groups.append([cell])
            for group in groups:
                if id(group[0]) in tall:
                    lines += [Line(spread(text, place), box=place, paragraph=number) for text, place in group[0]]
                    number += 1
                elif words := [word for (text, place), in group for word in spread(text, place)]:
                    lines.append(Line(words, box=_around(word.box for word in words), paragraph=number))
                    number += 1
            continue
        for cell in cells:
            lines += [Line(spread(text, place), box=place, paragraph=number) for text, place in cell]
            number += 1
    return Rows(table, lines, any(table is own for own in found))


def _places(box, found, rows: int, cols: int):
    """The rules that heocr's table stands between, and its first row and column there. When they do not agree with heocr's count of
    rows and columns, all rows have the same height and all columns the same width."""
    x0, y0, x1, y1 = box
    for table in found:  # heocr's box goes round the words, and in a wide column these can stand at one side
        if (table.rows, table.cols) == (rows, cols) and table.cell((x0 + x1) / 2, (y0 + y1) / 2):
            return table, 0, 0
    for table in found:
        own_rows = [row for row in range(table.rows) if y0 < _middle(table.cell_box(row, table.cols // 2), 1) < y1]
        own_cols = [col for col in range(table.cols) if x0 < _middle(table.cell_box(table.rows // 2, col), 0) < x1]
        if len(own_rows) == rows and len(own_cols) == cols:
            return table, own_rows[0], own_cols[0]
    across = [(y0 + (y1 - y0) * n / rows,) * 2 for n in range(rows + 1)]
    down = [(x0 + (x1 - x0) * n / cols,) * 2 for n in range(cols + 1)]
    return tables.Table(across, down), 0, 0


def _middle(box, side: int) -> float:
    return (box[side] + box[side + 2]) / 2


def _over_rows(table, row: int, col: int) -> bool:
    first = next(first for first, last in table.pieces(row) if first <= col <= last)
    top, foot = table.spans[row, first]
    return foot > top


def _wide_box(table, row: int, first: int, last: int):
    """The box of a cell with the ones it goes on into."""
    while first > 0 and (row, first - 1) in table.joined:
        first -= 1
    while (row, last) in table.joined:
        last += 1
    top, foot = table.spans.get((row, first), (row, row))
    return _around((table.cell_box(top, first), table.cell_box(foot, last)))


def _within(box):
    x0, y0, x1, y1 = box
    return x0 + .1 * (x1 - x0), y0 + .15 * (y1 - y0), x1 - .1 * (x1 - x0), y1 - .15 * (y1 - y0)


def _read(image, places, recognize):
    """The places with print that can be read, and what it says."""
    width, height = image.size
    crops = []
    for x0, y0, x1, y1 in places:
        crops.append(image.crop((max(0, round(x0 * width) - 6), max(0, round(y0 * height) - 4),
                                 min(width, round(x1 * width) + 6), min(height, round(y1 * height) + 4))).convert('RGB'))
    return [(place, text) for place, text in zip(places, recognize(crops) if crops else ()) if text and text.strip()]


def _printed_rows(gray, box):
    """The printed lines in a cell, from the top down."""
    import numpy as np

    dark, left, top = _dark(gray, box)
    cols = np.nonzero(dark.sum(axis=0) >= 2)[0]
    edges = np.diff((dark.sum(axis=1) >= 2).astype(int), prepend=0, append=0)
    rows = [[int(a), int(b)] for a, b in zip(np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0])]
    if not rows or not len(cols):
        return []
    tall = max(b - a for a, b in rows)
    joined: list[list[int]] = []
    for row in rows:  # points under and over the letters are not lines of their own
        if joined and (row[1] - row[0] < .4 * tall or joined[-1][1] - joined[-1][0] < .4 * tall) and row[0] - joined[-1][1] < .3 * tall:
            joined[-1][1] = row[1]
        else:
            joined.append(row)
    width, height = gray.size
    return [((left + int(cols[0])) / width, (top + a) / height, (left + int(cols[-1]) + 1) / width, (top + b) / height)
            for a, b in joined if b - a >= max(5, .4 * tall)]


def _ink(gray, box):
    """The part of a cell with print in it; None when it is empty."""
    import numpy as np

    dark, left, top = _dark(gray, box)
    rows, cols = np.nonzero(dark.sum(axis=1) >= 2)[0], np.nonzero(dark.sum(axis=0) >= 2)[0]
    if not len(rows) or not len(cols):
        return None
    width, height = gray.size
    return ((left + int(cols[0])) / width, (top + int(rows[0])) / height, (left + int(cols[-1]) + 1) / width, (top + int(rows[-1]) + 1) / height)


def _dark(gray, box):
    """Where the inside of a cell is dark, without the rules around it, and where on the page it begins (pixels)."""
    import numpy as np

    width, height = gray.size
    x0, y0, x1, y1 = box
    inset = max(2, round(.004 * width))
    left, top = max(0, round(x0 * width) + inset), max(0, round(y0 * height) + inset)
    pixels = np.asarray(gray.crop((left, top, max(left + 1, round(x1 * width) - inset), max(top + 1, round(y1 * height) - inset))), dtype=np.int16)
    return pixels < np.median(pixels) - 60, left, top


def covered(image, found: list[Rows]):
    """The page without its tables, for the search for print that was not read: a new picture, or the same one."""
    from PIL import ImageDraw

    if not found:
        return image
    page = image.convert('RGB')
    draw, (width, height), more = ImageDraw.Draw(page), image.size, 4
    for rows in found:
        table = rows.table
        first, last = table.cell_box(0, 0), table.cell_box(table.rows - 1, table.cols - 1)
        low, high = table.cell_box(table.rows - 1, 0), table.cell_box(0, table.cols - 1)
        corners = (first[0], first[1], -1, -1), (high[2], high[1], 1, -1), (last[2], last[3], 1, 1), (low[0], low[3], -1, 1)
        draw.polygon([(x * width + more * a, y * height + more * b) for x, y, a, b in corners], fill='white')
    return page


def without_doubles(lines: list[Line], found: list[Rows]) -> list[Line]:
    """heocr can read the open side of a table as text of its own. What the tables' lines have already is left out: a line that lies on
    their rows and says about the same as they do. Two columns can be taken for a table: what is printed between them, as a large
    quotation, lies on its rows too, but is read nowhere else. Where in a wide cell its words stand is not known, so the words decide."""
    def shared(a, b):
        return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

    def double(line):
        on = [own for rows in found for own in rows.lines if own.box and shared(line.box, own.box)]
        if sum(shared(line.box, own.box) for own in on) < .5 * (line.box[2] - line.box[0]) * (line.box[3] - line.box[1]):
            return False
        words, told = {word for own in on for word in own.text.split()}, line.text.split()
        return not told or 2 * sum(bool(get_close_matches(word, words, 1, .7)) for word in told) > len(told)

    return [line for line in lines if not line.box or not found or not double(line)]


def _around(boxes):
    boxes = list(boxes)
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def put_back(lines: list[Line], found: list[Rows]) -> None:
    """The tables' lines at their places among the others, which are in reading order with their paragraphs. A line that was found
    inside a table later on goes with the row it is at."""
    for rows in (table.lines for table in found):
        x0, y0, x1, y1 = _around(line.box for line in rows)
        inside = [line for line in lines if line.box and x0 < _middle(line.box, 0) < x1 and y0 < _middle(line.box, 1) < y1]
        last = max(line.paragraph for line in rows)
        for n, line in enumerate(inside, 1):
            line.kind, line.paragraph = 'text', last + n
            before = [i for i, row in enumerate(rows) if row.box and _middle(row.box, 1) <= _middle(line.box, 1)]
            rows.insert(before[-1] + 1 if before else 0, line)
        others = [line for line in lines if not any(line is own for own in inside)]
        above = [i for i, line in enumerate(others) if line.box and _middle(line.box, 1) < y0 and min(line.box[2], x1) > max(line.box[0], x0)]
        at = above[-1] + 1 if above else 0
        lines[:] = _numbered([others[:at], rows, others[at:]])


def _numbered(parts: list[list[Line]]) -> list[Line]:
    number, out = -1, []
    for part in parts:
        previous = None
        for line in part:
            number += line.paragraph != previous
            previous, line.paragraph = line.paragraph, number
            out.append(line)
    return out
