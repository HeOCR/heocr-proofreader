"""Preserve the traversal of two sustained columns of Hebrew prose."""

from difflib import SequenceMatcher
from itertools import combinations, groupby
from statistics import median, quantiles

from heocr_proofreader.model import Line, Word


def _side(line, cut):
    left, _, right, _ = line.box
    slack = min(.025, .10 * (right - left))  # Boxes of a tilted column reach a little over the cut.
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


def _gutter(lines):
    """The white strip between two columns of prose: its left and its right edge."""
    support = [line.box for line in lines if line.box and line.kind == 'text'
               and .16 <= line.box[2] - line.box[0] <= .55 and len(line.words) >= 4]
    for cut in sorted({box[0] - .003 for box in support if .28 <= box[0] <= .72}, key=lambda x: abs(x - .5)):
        left = [box for box in support if box[2] <= cut + .002]
        right = [box for box in support if box[0] >= cut - .002]
        if min(len(left), len(right)) < 8 or len(left) + len(right) < .8 * len(support):
            continue
        edges = quantiles((box[2] for box in left), n=10)[-1], quantiles((box[0] for box in right), n=10)[0]
        if .004 <= edges[1] - edges[0] <= .08:
            return edges, left, right
    return None


def split_rows(lines, gray, read):
    """Part the rows that were read straight across the white strip between two columns.

    One such row is enough to make the reading jump from the middle of one column to the other."""
    if not (found := _gutter(lines)):
        return
    (start, end), left, right = found
    pitch = median(box[3] - box[1] for box in left + right)
    for line in list(lines):
        if not line.box or line.kind != 'text' or len(line.words) < 4:
            continue
        x0, y0, x1, y1 = line.box
        if x0 > start - .08 or x1 < end + .08 or y1 - y0 > 2 * pitch:
            continue
        if any(sum(abs(box[1] - y0) <= 5 * pitch for box in column) < 2 for column in (left, right)):
            continue
        slack = .5 * (end - start)
        inner = round((start - slack) * gray.width), round((y0 + .1 * (y1 - y0)) * gray.height), \
            round((end + slack) * gray.width), round((y1 - .1 * (y1 - y0)) * gray.height)
        with gray.crop(inner) as crop, crop.point([255 if value < 135 else 0 for value in range(256)], '1') as ink:
            blank = max((len(list(run)) for dark, run in groupby(ink.getprojection()[0]) if not dark), default=0)
        if blank < max(.005 * gray.width, .7 * (end - start) * gray.width):
            continue
        answers = read([(end - .002, y0, x1, y1), (x0, y0, start + .002, y1)])
        if len(answers) != 2 or not all(answers):
            continue
        words = line.text.split()
        at = max(range(1, len(words)), key=lambda i: sum(
            SequenceMatcher(None, ' '.join(part), answer, autojunk=False).ratio()
            for part, answer in zip((words[:i], words[i:]), answers)))
        if SequenceMatcher(None, ' '.join(answers), line.text, autojunk=False).ratio() < .6:
            continue
        i = next(i for i, other in enumerate(lines) if other is line)
        lines[i:i+1] = [Line([Word(word) for word in words[:at]], box=(end - .002, y0, x1, y1)),
                        Line([Word(word) for word in words[at:]], box=(x0, y0, start + .002, y1))]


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
