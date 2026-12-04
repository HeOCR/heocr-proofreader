"""Preserve the traversal of two sustained columns of Hebrew prose."""

from itertools import combinations
from statistics import median


def _side(line, cut):
    left, _, right, _ = line.box
    slack = min(.012, .10 * (right - left))
    if right <= cut + slack:
        return -1
    if left >= cut - slack:
        return 1
    return 0


def _steady_right(lines):
    edge = median(line.box[2] for line in lines)
    return sum(abs(line.box[2] - edge) <= .016 for line in lines) * 2 >= len(lines)


def _three_columns(lines):
    groups = []
    for line in sorted(lines, key=lambda line: line.box[2]):
        if not groups or line.box[2] - groups[-1][0].box[2] > .025:
            groups.append([])
        groups[-1].append(line)
    bounds = [(median(l.box[0] for l in group), min(l.box[1] for l in group),
               median(l.box[2] for l in group), max(l.box[3] for l in group))
              for group in groups if len(group) >= 8]
    return any(a[2] <= b[0] + .01 and b[2] <= c[0] + .01
               and min(a[3], b[3], c[3]) - max(a[1], b[1], c[1]) >= .20
               for a, b, c in combinations(bounds, 3))


def _column_sections(lines, cut, top, bottom):
    section = []
    for line in sorted(lines, key=lambda line: (line.box[1] + line.box[3], -line.box[2])):
        y = (line.box[1] + line.box[3]) / 2
        if not top <= y <= bottom or (not _side(line, cut) and line.words):
            yield section
            yield [line]
            section = []
        else:
            section.append(line)
    yield section


def _jumps(lines, cut):
    sides = [side for line in lines if line.words and (side := _side(line, cut))]
    return sum(a != b for a, b in zip(sides, sides[1:]))


def order_columns(lines):
    """Repair a clear column jump without changing words or paired verse rows."""
    support = [line for line in lines if line.box and line.kind == 'text'
               and line.box[2] - line.box[0] >= .16 and len(line.words) >= 4]
    if len(support) < 16 or _three_columns(support):
        return
    cuts = {x for line in support for x in (line.box[0] - .003, line.box[2] + .003)
            if .28 <= x <= .72}
    for cut in sorted(cuts, key=lambda x: abs(x - .5)):
        left = [line for line in support if line.box[2] <= cut - .002]
        right = [line for line in support if line.box[0] >= cut + .002]
        if min(len(left), len(right)) < 8:
            continue
        tops = [min(line.box[1] for line in group) for group in (left, right)]
        bottoms = [max(line.box[3] for line in group) for group in (left, right)]
        if min(bottoms) - max(tops) < .20 or not all(_steady_right(group) for group in (left, right)):
            continue
        top, bottom = min(tops), max(bottoms)
        if any(not line.box or line.kind == 'verse' and top <= line.box[1] <= bottom for line in lines):
            return
        # A missing box can straddle the seam. It must stay visible, but it
        # does not establish a full-width printed row or break both columns.
        # Actual spanning text divides successive column sections.
        result = []
        for section in _column_sections(lines, cut, top, bottom):
            sides = {_side(line, cut) for line in section if line.words}
            if {-1, 1} <= sides:
                section.sort(key=lambda line: (-_side(line, cut), line.box[1]))
            result.extend(section)
        if _jumps(result, cut) <= _jumps(lines, cut):
            lines[:] = result
            return
