"""Keep separate runs of short columns when the rest of the page spans them."""

import re
from dataclasses import replace


def crosses_columns(boxes, bands):
    """At least three rows span two runs already read down the page, right then left.

    Single-column OCR can also give several pieces on one baseline. Those pieces
    are read together, without returning to the top of a second column.
    """
    if not any(b[3] < a[1] for a, b in zip(boxes, boxes[1:])):
        return False
    pairs = []
    for left, top, right, bottom in bands:
        # A piece a little past the row's ends counts, and so does a wider one whose first
        # letters stand further out in the margin.
        row = [(i, a, c) for i, (a, b, c, d) in enumerate(boxes)
               if top <= (b + d) / 2 <= bottom and c - a >= .12
               and (a >= left - .03 and c <= right + .03
                    or min(c, right) - max(a, left) >= .8 * (c - a))]
        if len(row) >= 2:
            i, start, _ = max(row, key=lambda part: part[2])
            j, _, end = min(row, key=lambda part: part[1])
            if j >= i + 3 and end <= start:
                pairs.append((i, j, end, start))
    # The same clear strip must separate the same two runs on different rows.
    for three in zip(pairs, pairs[1:], pairs[2:]):
        right, left, ends, starts = zip(*three)
        if len(set(right)) == len(set(left)) == 3 and max(right) < min(left) and max(ends) <= min(starts):
            return True
    return False


def _cells(line):
    """Three chunks with two wide gaps, sometimes supplied as the opening rows of a table."""
    if line.kind != 'text' or not line.box or len(line.words) < 6 or not all(w.box for w in line.words):
        return []
    cuts = [i for i, (a, b) in enumerate(zip(line.words, line.words[1:]), 1) if a.box[0] - b.box[2] > .04]
    if len(cuts) != 2:
        return []
    cells = []
    for start, end in zip([0, *cuts], [*cuts, len(line.words)]):
        words = line.words[start:end]
        if len(words) < 2:
            return []
        box = min(w.box[0] for w in words), line.box[1], max(w.box[2] for w in words), line.box[3]
        cells.append(replace(line, words=words, box=box))
    return cells


def _continued(lines, at, rows):
    """Each column has to carry on below, at the same margin and in reading order."""
    columns = []
    for cells in zip(*rows):
        edge = cells[0].box[2]
        if any(abs(cell.box[2] - edge) > .025 for cell in cells):
            return []
        column = list(cells)
        for line in lines[at:]:
            if (line.kind != 'text' or not line.box or abs(line.box[2] - edge) > .025
                    or line.box[2] - line.box[0] > .35 or line.box[1] <= column[-1].box[1]):
                break
            column.append(line)
            at += 1
        if len(column) < len(rows) + 2:
            return []
        columns.append(column)
    return columns


def _table_top(reading, follows):
    """Undo a partial table only when the file independently joins each column to its continuation."""
    lines = reading.lines
    rows = []
    for i, line in enumerate(lines):
        cells = _cells(line)
        if cells:
            rows.append(cells)
            continue
        if len(rows) >= 3:
            columns = _continued(lines, i, rows)
            if (columns and all(follows(c[len(rows) - 1], c[len(rows)]) for c in columns)
                    and not any(follows(row[0], row[1]) for row in rows)):
                ordered = [part for col in columns for part in col]
                end = i + len(ordered) - len(rows) * len(columns)
                return replace(reading, lines=lines[:i - len(rows)] + ordered + lines[end:])
        rows = []
    return reading


def _latin_row(row, follows, matches):
    """A single Latin line read in pieces, rightmost first. The whole line
    must occur once in the file, with two or more unambiguous joins."""
    if len(row) < 3 or any(line.kind != "text" or len(line.words) < 2 for line in row):
        return False
    if not all(re.fullmatch(r"[A-Za-z][A-Za-z.,'’-]*", w.text) for line in row for w in line.words):
        return False
    boxes = [line.box for line in row]
    height = min(b[3] for b in boxes) - max(b[1] for b in boxes)
    if height <= 0 or height < .7 * max(b[3] - b[1] for b in boxes):
        return False
    if any(b[0] >= b[2] for b in boxes) or any(not 0 <= a[0] - b[2] <= .04 for a, b in zip(boxes, boxes[1:])):
        return False
    return matches(row[::-1]) and all(follows(left, right) and not follows(right, left, unique=False)
                                     for right, left in zip(row, row[1:]))


def latin_rows(reading, follows, matches):
    lines = reading.lines
    start = 0
    while start < len(lines):
        first = lines[start].box
        end = start + 1
        while first and end < len(lines) and (box := lines[end].box) and min(first[3], box[3]) > max(first[1], box[1]):
            end += 1
        row = lines[start:end]
        if _latin_row(row, follows, matches):
            # A separate column may have a piece on this row much later in the reading.
            centre = (max(line.box[1] for line in row) + min(line.box[3] for line in row)) / 2
            if not any(other.box and other.box[1] <= centre <= other.box[3] for other in lines[:start] + lines[end:]):
                # Paragraph breaks belong to positions, including the join to the next row.
                ordered = [replace(part, paragraph=slot.paragraph) for part, slot in zip(reversed(row), row)]
                lines = lines[:start] + ordered + lines[end:]
        start = end
    return reading if lines is reading.lines else replace(reading, lines=lines)


def in_file_order(reading, follows):
    """A short heading below both columns can be read at the foot of the right one.

    Only move it past the left column if the file confirms both new joins.
    """
    reading = _table_top(reading, follows)
    lines = reading.lines
    for i, left in enumerate(lines):
        if i < 4 or not left.box or not lines[i - 1].box or left.box[3] >= lines[i - 1].box[1]:
            continue
        end = i
        while end < len(lines) and lines[end].box and abs(lines[end].box[2] - left.box[2]) < .025:
            end += 1
        if end - i < 3:
            continue
        start = i
        while start and lines[start - 1].box and lines[start - 1].box[1] > lines[end - 1].box[3]:
            start -= 1
        if not (start >= 3 and 1 <= i - start <= 3):
            continue
        prior = lines[start - 1]
        if (prior.box and prior.box[3] < lines[end - 1].box[3]
                and all(row.box and row.box[0] > left.box[2] and row.kind in ('text', 'heading')
                        for row in lines[start - 3:start])
                and all(row.kind in ("text", "heading") for row in lines[start:i])
                and follows(prior, left) and follows(lines[end - 1], lines[start]) and not follows(prior, lines[start])):
            return replace(reading, lines=lines[:start] + lines[i:end] + lines[start:i] + lines[end:])
    return reading
