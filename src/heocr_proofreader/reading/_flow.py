"""The order in which printed columns of Hebrew prose are read."""

from difflib import SequenceMatcher
from itertools import groupby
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
    """The rows begin at one edge, or at two: beside a picture at its right a column is narrower."""
    edges = [line.box[2] for line in lines]
    common = max(edges, key=lambda edge: sum(abs(other - edge) <= .016 for other in edges))
    others = [edge for edge in edges if abs(edge - common) > .016]
    if len(others) * 2 <= len(edges):
        return True
    second = max(others, key=lambda edge: sum(abs(other - edge) <= .016 for other in others))
    return sum(abs(edge - second) > .016 for edge in others) * 4 <= len(edges)


def _beside(a, b):
    """The two lines are printed in one row."""
    return min(a.box[3], b.box[3]) - max(a.box[1], b.box[1]) > .5 * min(a.box[3] - a.box[1], b.box[3] - b.box[1])


def _next_to(line, other, height):
    """Rows of two blocks side by side: small type beside larger type is seldom in the same row, but no row stands over the other."""
    clear = other.box[0] >= line.box[2] or other.box[2] <= line.box[0]
    return clear and abs((line.box[1] + line.box[3]) - (other.box[1] + other.box[3])) / 2 < height


def _jumps(lines, cut):
    sides = [side for line in lines if (side := _side(line, cut))]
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


def _body(lines):
    """Rows that can be a column's prose. Shorter ones can be verse in two halves, word lists or notes in the margin."""
    return [line for line in lines if line.kind in ('text', 'verse', 'footnote') and line.box[2] - line.box[0] >= .12 and len(line.words) >= 4]


def _no_room(line, after, edge):
    """The first word of the next row had no room left in this one: the row is full, as in prose."""
    word = after.text.split()[0]
    return line.box[0] - edge < (after.box[2] - after.box[0]) * (len(word) + 1) / len(after.text)


def _is_full(lines):
    """Most rows of the column are full."""
    rows = sorted(lines, key=lambda line: line.box[1])
    edge = quantiles((line.box[0] for line in rows), n=10)[0]
    full = [_no_room(a, b, edge) for a, b in zip(rows, rows[1:])]
    if sum(full) >= .7 * len(full):
        return True
    # Short paragraphs, as in an interview, have many short last rows. Those end a sentence, which the halves of a verse seldom do.
    ended = sum(not room and row.text.rstrip('"”״\'’)').endswith(('.', '?', '!', ':')) for room, row in zip(full, rows))
    return sum(full) >= .4 * len(full) and sum(full) + ended >= .85 * len(full)


def _by_rows(pairs, place):
    """The reader went from the right row to the left one beside it, all the way down: so it reads verse in halves and lists."""
    return sum(place[id(left)] == place[id(right)] + 1 for right, left in pairs) * 2 > len(pairs)


def _column_cut(lines):
    """Where the white strip between two columns of prose runs, or None. With more columns: the strip that the fewest lines cross."""
    place = {id(line): at for at, line in enumerate(lines)}
    support = sorted(_body(lines), key=lambda line: line.box[1])
    if len(support) < 16:
        return None
    tallest = max(line.box[3] - line.box[1] for line in support)
    beside = []  # of each row, the ones printed in the same row: looked for once, a newspaper page has hundreds of rows
    for i, a in enumerate(support):
        for j in range(i + 1, len(support)):
            if support[j].box[1] > a.box[3] or support[j].box[1] > a.box[1] + tallest:
                break
            if _beside(a, support[j]):
                beside.append((i, j) if a.box[0] < support[j].box[0] else (j, i))  # the left one first
    best = None
    cuts = {round(x / .003): x for line in support for x in (line.box[0] - .003, line.box[2] + .003)}
    for cut in sorted(cuts.values()):
        sides = [_side(line, cut) for line in support]
        if min(sides.count(-1), sides.count(1)) < 8:
            continue
        # Of each side, the lines next to the strip: the side can have more than one column.
        behind = {i if sides[i] < 0 else j for i, j in beside
                  if sides[i] == sides[j] != 0 and support[i].box[2] <= support[j].box[0]}
        near = [i for i, side in enumerate(sides) if side and i not in behind]
        near_left = [support[i] for i in near if sides[i] < 0]
        near_right = [support[i] for i in near if sides[i] > 0]
        if min(len(near_left), len(near_right)) < 8:
            continue
        # The right row first, then the left one beside it.
        pairs = [(support[j], support[i]) for i, j in beside if sides[i] < 0 < sides[j] and i not in behind and j not in behind]
        if len(pairs) < 6 or not (_steady_right(near_left) and _steady_right(near_right)):
            continue
        if sum(a.kind == b.kind == 'verse' for a, b in pairs) >= 3:
            continue  # verse in two halves, or two poems beside each other: left as it was read
        top, bottom = min(a.box[1] for a, _ in pairs), max(a.box[3] for a, _ in pairs)
        across = sum(not side and top <= line.box[1] <= bottom for side, line in zip(sides, support))
        if across * 3 > len(pairs):
            continue
        # Beside a picture the columns are narrower, and a strip there has no line across it. But the full rows above and below the
        # picture do cross it, so all rows of the page are counted: the strip between the columns runs on through them.
        rank = sides.count(0), -len(pairs), abs(cut - .5)
        if best is None or rank < best[0]:
            best = rank, cut, pairs, near_left, near_right
    if best is None:
        return None
    _, cut, pairs, left, right = best
    # Read by rows, only full rows of prose show that these are columns. A reader that jumped between them saw them itself.
    return cut if not _by_rows(pairs, place) or _is_full(left) or _is_full(right) else None


def _down(lines):
    """One column from the top down. Where the lines do not stand under each other it is not one, and the reader's order stays."""
    down = sorted(lines, key=lambda line: line.box[1])
    apart = sum(min(a.box[2], b.box[2]) - max(a.box[0], b.box[0]) < .5 * min(a.box[2] - a.box[0], b.box[2] - b.box[0])
                for a, b in zip(down, down[1:]))
    return down if apart * 20 <= len(lines) else list(lines)


def _arranged(lines, column, columns):
    """The lines of a page, or of one of its columns, in the order they are read. ``columns`` gets the column of each."""
    columns.update((id(line), column) for line in lines)
    cut = _column_cut(lines)
    if cut is None:
        return None
    body = _body(lines)
    height = median(line.box[3] - line.box[1] for line in body)

    def inset(line):
        """The columns go on beside it: a caption between them, not a title above them."""
        if line.kind != 'text' or line.box[3] - line.box[1] > 1.2 * height:
            return False
        return any(any(0 < line.box[1] - other.box[1] < 3 * height for other in own)
                   and any(_beside(line, other) or _next_to(line, other, height) for other in own)
                   and any(0 < other.box[1] - line.box[1] < 3 * height for other in own)
                   for side in (1, -1) if (own := [other for other in body if _side(other, cut) == side]))

    first, last = min(line.box[1] for line in body), max(line.box[3] for line in body)
    sections = [[]]
    for line in sorted(lines, key=lambda line: (line.box[1] + line.box[3], -line.box[2])):
        y = (line.box[1] + line.box[3]) / 2
        if (line.kind not in ('page_number', 'running_head') and first <= y <= last
                and (_side(line, cut) or not line.words or inset(line))):
            sections[-1].append(line)  # A missing row can straddle the strip. It must stay visible, but it breaks no column.
        else:
            sections += [[line], []]
    place = {id(line): i for i, line in enumerate(lines)}
    result, whole = [], []  # ``whole``: what is not printed in two columns, in the order it was read
    for section in [*sections, None]:
        sides = {side: sorted((line for line in section or () if _side(line, cut) == side), key=lambda line: place[id(line)])
                 for side in (1, 0, -1)}
        if section is not None and not (sides[1] and sides[-1]):
            whole += section
            continue
        result += sorted(whole, key=lambda line: place[id(line)])
        whole = []
        for side in (1, 0, -1):
            result += (_arranged(sides[side], (*column, side), columns) or _down(sides[side])) if side else sides[side]
    rows = {id(line) for line in body}
    if _jumps([line for line in result if id(line) in rows], cut) > _jumps([line for line in lines if id(line) in rows], cut):
        return list(lines)
    return result


def order_columns(lines):
    """Put a page of printed columns in the order it is read: down the right column, then the one to its left. The words do not
    change, and pages without columns stay as they are. Returns the column of each line, by its ``id``."""
    columns, after, last = {}, {}, None
    for line in lines:  # A line without a place goes where the line before it goes.
        if line.box:
            last = id(line)
        else:
            after.setdefault(last, []).append(line)
    if found := _arranged([line for line in lines if line.box], (), columns):
        lines[:] = [*after.get(None, ()), *(each for line in found for each in (line, *after.get(id(line), ())))]
    return columns


def ragged_prose(lines, columns):
    """Prose set with an uneven left edge in a narrow column looks like verse. It is prose when the rows are full: the first word
    of the next row had no room left. The rows of a poem end sooner."""
    for column in {place for place in columns.values() if place}:
        own = [line for line in lines if columns.get(id(line)) == column and line.box and line.words]
        sure = [line.box[0] for line in own if line.kind == 'text' and line.box[2] - line.box[0] >= .12]
        if len(sure) < 6:
            continue
        edge = quantiles(sure, n=10)[0]
        for verse, group in groupby(own, key=lambda line: line.kind == 'verse'):
            group = list(group)
            if not verse or len(group) < 3:
                continue
            full = 0
            for line, after in zip(group, group[1:]):
                full += _no_room(line, after, edge)
            if full >= .9 * (len(group) - 1):
                for line in group:
                    line.kind = 'text'
