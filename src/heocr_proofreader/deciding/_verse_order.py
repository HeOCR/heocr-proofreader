"""Put locally measured verse fragments back into their printed rows."""

from itertools import groupby, pairwise
import re
from statistics import median


BODY = {'text', 'verse'}
MARGIN = {'page_number', 'running_head', 'heading'}
_NUMERAL = re.compile(r'[קרשת]{0,2}(?:ט[וז]|[יכלמנסעפצ]?[אבגדהוזחט]?)')
_ORDINAL_SIGNS = str.maketrans('', '', '.׳״\'"')
_ORDINAL_VALUES = dict(zip('אבגדהוזחטיכלמנסעפצקרשת', (
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400,
)))


def _height(line):
    return line.box[3] - line.box[1]


def _baseline(line):
    top, bottom = line.box[1], line.box[3]
    return (top + 2 * bottom) / 3


def _width(line):
    return line.box[2] - line.box[0]


def _bands(lines):
    rows = []
    for line in sorted(lines, key=_baseline):
        first = rows[-1][0] if rows else None
        if first and abs(_baseline(line) - _baseline(first)) <= .55 * max(_height(first), _height(line)):
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(row, key=lambda line: -line.box[2]) for row in rows]


def _pair(row):
    if len(row) != 2:
        return None
    right, left = row
    gap = right.box[0] - left.box[2]
    if (-.028 <= gap <= .14 and .30 <= (right.box[0] + left.box[2]) / 2 <= .70
            and min(_height(right), _height(left)) >= .65 * max(_height(right), _height(left))
            and min(_width(right), _width(left)) >= .46 * max(_width(right), _width(left))):
        return right, left
    return None


def _order_commentary(lines):
    rows = _bands(lines)
    result = []
    # A real two-column section keeps its gutter. Full-width lines divide
    # sections, and a few fragments on either side of a seam stay on their row.
    cut = .5
    if pairs := [pair for row in rows if (pair := _pair(row))]:
        cut = median((right.box[0] + left.box[2]) / 2 for right, left in pairs)

    def side(line):
        if line.box[2] <= cut - .006:
            return -1
        if line.box[0] >= cut + .006:
            return 1
        return 0

    for bounded, group in groupby(rows, key=lambda row: all(side(line) for line in row)):
        block = [line for row in group for line in row]
        if bounded:
            left = [line for line in block if side(line) == -1]
            right = [line for line in block if side(line) == 1]
            if (min(len(left), len(right)) >= 3
                    and min(max(_baseline(line) for line in part) for part in (left, right))
                    > max(min(_baseline(line) for line in part) for part in (left, right))):
                block = sorted(right, key=_baseline) + sorted(left, key=_baseline)
        result.extend(block)
    return result


def _order_half_rows(lines):
    """Repair an alternating half-row layout when the boxes establish a verse block."""
    body = [line for line in lines if line.kind in BODY and len(line.words) >= 2 and _width(line) >= .12]
    bands = _bands(body)
    paired = [(i, pair) for i, row in enumerate(bands) if (pair := _pair(row))]
    if len(paired) < 3:
        return lines

    right_edge = median(right.box[0] for _, (right, _) in paired)
    left_edge = median(left.box[2] for _, (_, left) in paired)
    anchors = [i for i, (right, left) in paired
               if abs(right.box[0] - right_edge) <= .055 and abs(left.box[2] - left_edge) <= .055]
    if len(anchors) < 3:
        return lines
    first, last = anchors[0], anchors[-1]
    size = median(_height(line) for at in anchors for line in bands[at])
    ys = [median(_baseline(line) for line in row) for row in bands]
    gaps = [b-a for a, b in zip(ys[first:last], ys[first+1:last+1]) if b-a >= .5 * size]
    if not gaps:
        return lines
    # A run can begin on a stanza's last row and end on the first row
    # of another stanza. Then the larger gaps outnumber within-stanza gaps.
    spacing = median(sorted(gaps)[:(len(gaps)+1)//2])
    stanza_gaps = sum(gap >= 1.45 * spacing for gap in gaps)

    def spans(row):
        return any(line.box[0] < left_edge - .10 and line.box[2] > right_edge + .10
                   and .70 * size <= _height(line) <= 1.35 * size for line in row)

    def continues(row):
        if spans(row):
            return True
        pair = _pair(row)
        return (pair is not None and abs(pair[0].box[0] - right_edge) <= .09
                and abs(pair[1].box[2] - left_edge) <= .09)

    while first and ys[first] - ys[first-1] <= 2.1 * spacing and continues(bands[first-1]):
        first -= 1
    while last+1 < len(bands) and ys[last+1] - ys[last] <= 2.1 * spacing and continues(bands[last+1]):
        last += 1

    framed = sum(spans(row) for row in bands[first:last+1]) >= 2
    marked = sum(any(line.kind == 'verse' for line in bands[i]) for i in anchors) >= 2
    below = [line for line in lines if line.kind == 'footnote' and _baseline(line) > ys[last] + .45 * size]
    # Ordinary prose can have same-height rows in two columns. Require
    # verse evidence as well as the gutter before changing that traversal.
    if not marked and not (stanza_gaps >= 2 and (framed or len(below) >= 2)):
        return lines

    top, bottom = ys[first] - .5 * spacing, ys[last] + .55 * spacing
    verse = [line for line in lines if line.kind not in MARGIN and top <= _baseline(line) <= bottom]
    notes = []
    if below:
        low = min(map(_baseline, below)) - .4 * size
        high = max(map(_baseline, below)) + .4 * size
        notes = [line for line in lines if line.kind not in MARGIN and _baseline(line) > bottom
                 and low <= _baseline(line) <= high and (line.kind == 'footnote' or _height(line) < .90 * size)]
    in_verse = {id(line) for line in verse}
    in_notes = {id(line) for line in notes}
    outside = [line for line in lines if id(line) not in in_verse and id(line) not in in_notes]
    prefix = [line for line in outside if _baseline(line) < top]
    suffix = [line for line in outside if _baseline(line) >= top]
    ordered = [line for row in _bands(verse) for line in sorted(row, key=lambda line: line.kind == 'footnote')]
    return prefix + ordered + _order_commentary(notes) + suffix


def _stanza_numbers(lines):
    """Join the reading order of a column of numbers to the lines beside them."""
    body = [line for line in lines if line.kind in BODY and len(line.words) >= 2 and _width(line) >= .12]
    neighbors = []
    for label in lines:
        if label.kind not in BODY or len(label.words) != 1 or _width(label) > .055:
            continue
        numeral = label.text.translate(_ORDINAL_SIGNS)
        if not numeral or len(numeral) > 3 or not _NUMERAL.fullmatch(numeral):
            continue
        targets = [line for line in body
                   if .018 <= label.box[0] - line.box[2] <= .145
                   and abs(_baseline(label) - _baseline(line)) <= .55 * _height(line)]
        if targets:
            closest = max(targets, key=lambda line: line.box[2])
            neighbors.append((label, closest, sum(_ORDINAL_VALUES[c] for c in numeral)))
    if len(neighbors) < 3:
        return lines
    margin = median(label.box[0] for label, _, _ in neighbors)
    column = sorted((pair for pair in neighbors if abs(pair[0].box[0] - margin) <= .025),
                    key=lambda pair: _baseline(pair[1]))
    before = {id(line): label for label, line, _ in column}
    steps = [b[2] - a[2] for a, b in pairwise(column)]
    if len(before) != len(column) or len(steps) < 2 or min(steps) <= 0 or len(set(steps)) == len(steps):
        return lines
    moved = {id(label) for label in before.values()}
    rows = []
    for line in lines:
        if id(line) in before:
            rows.append(before[id(line)])
        if id(line) not in moved:
            rows.append(line)
    return rows


def order_boxed_verse(lines):
    if not all(line.box for line in lines):
        return lines
    return _stanza_numbers(_order_half_rows(lines))
