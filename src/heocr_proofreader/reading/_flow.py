"""The order in which printed columns of Hebrew prose are read."""

from difflib import SequenceMatcher
from itertools import groupby
from statistics import median, quantiles

from heocr_proofreader.model import Line, Word

from ._titled import order_titled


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


def _boxed_in(line, lines, height):
    """The columns go on at both sides of it: a row of a box of text, or of a caption, that stands between them."""
    return len({other.box[0] > line.box[0] for other in lines if len(other.words) >= 2 and _next_to(line, other, height)}) == 2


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


def join_pieces(lines):
    """Join the pieces of a row in one of two columns of prose set to both margins. In a row with few words the spaces are wide, and the
    reader took it for two rows or more. Together the pieces have to fill the column from edge to edge, as most of its rows do; the first row of a
    paragraph can begin a little further in."""
    if not (found := _gutter(lines)):
        return
    _, left, right = found
    for column in (left, right):
        height = median(box[3] - box[1] for box in column)
        start, end = median(box[0] for box in column), median(box[2] for box in column)
        full = [box for box in column if abs(box[0] - start) <= .012 and abs(box[2] - end) <= .012]
        if len(full) < max(8, .6 * len(column)):
            continue
        pieces = sorted((line for line in lines if line.box and line.words and line.kind == 'text' and line.box[0] >= start - .012
                         and line.box[2] <= end + .012 and line.box[2] - line.box[0] < .85 * (end - start)
                         and line.box[3] - line.box[1] < 1.5 * height),  # not a large first letter
                        key=lambda line: -line.box[2])
        rows = []
        for line in pieces:
            row = next((row for row in rows if abs(sum(line.box[1::2]) - sum(row[0].box[1::2])) < height), None)
            if row is None:
                rows.append([line])
            else:
                row.append(line)
        joined = [row for row in rows if 2 <= len(row) <= 6 and -.012 <= end - row[0].box[2] <= .12 * (end - start) and abs(row[-1].box[0] - start) <= .012
                  and all(-.002 <= a.box[0] - b.box[2] <= .15 * (end - start) for a, b in zip(row, row[1:]))]
        if len(joined) > len(full):
            continue  # a list or a table in the column
        for row in joined:
            boxes = [line.box for line in row]
            whole = Line([word for line in row for word in line.words],
                         box=(boxes[-1][0], min(box[1] for box in boxes), boxes[0][2], max(box[3] for box in boxes)))
            at = min(i for i, line in enumerate(lines) if any(line is part for part in row))
            lines[:] = [*(line for line in lines[:at]), whole, *(line for line in lines[at:] if not any(line is part for part in row))]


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


def column_cut(lines):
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
    # A box of text between the columns has a column at each side. It crosses the strip, but says less against it than a full row.
    height = median(line.box[3] - line.box[1] for line in support)
    weight = [.5 if _boxed_in(line, lines, height) else 1 for line in support]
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
        across = sum(each for side, line, each in zip(sides, support, weight) if not side and top <= line.box[1] <= bottom)
        if across * 3 > len(pairs):
            continue
        # Beside a picture the columns are narrower, and a strip there has no line across it. But the full rows above and below the
        # picture do cross it, so all rows of the page are counted: the strip between the columns runs on through them.
        # Of the cuts that are as good, the one in the clear of the strip: a short last row that reaches over the cut has no side.
        over = sum(min(line.box[2] - cut, cut - line.box[0]) for line in support if line.box[0] < cut < line.box[2])
        rank = sum(each for side, each in zip(sides, weight) if not side), -len(pairs), round(over, 3), abs(cut - .5)
        if best is None or rank < best[0]:
            best = rank, cut, pairs, near_left, near_right
    if best is None:
        return None
    _, cut, pairs, left, right = best
    # Read by rows, only full rows of prose show that these are columns. A reader that jumped between them saw them itself.
    return cut if not _by_rows(pairs, place) or _is_full(left) or _is_full(right) else None


def prose_columns(lines) -> bool:
    """Whether the page has two columns of prose beside each other, by the places of its lines alone."""
    cut = column_cut(lines)
    return cut is not None and any(_is_full(own) for side in (-1, 1)
                                   if len(own := [line for line in _body(lines) if _side(line, cut) == side]) >= 8)


def _down(lines):
    """One column from the top down. Where the lines do not stand under each other it is not one, and the reader's order stays. A row that
    was read in two pieces is read from right to left."""
    rows = []
    for line in sorted(lines, key=lambda line: line.box[1] + line.box[3]):
        if rows and all(_beside(line, other) and (line.box[2] <= other.box[0] or line.box[0] >= other.box[2]) for other in rows[-1]):
            rows[-1].append(line)
        else:
            rows.append([line])
    if sum(len(row) > 1 for row in rows) * 10 > len(rows):
        return list(lines)
    spans = [(min(line.box[0] for line in row), max(line.box[2] for line in row)) for row in rows]
    apart = sum(min(a[1], b[1]) - max(a[0], b[0]) < .5 * min(a[1] - a[0], b[1] - b[0]) for a, b in zip(spans, spans[1:]))
    return [line for row in rows for line in sorted(row, key=lambda line: -line.box[2])] if apart * 20 <= len(lines) else list(lines)


def _aside(line, own, height):
    """A caption, a quotation set upright, or a label of a drawing in the same row as the text of the column but well apart from it.
    It does not belong in the middle of a sentence."""
    if line.box[3] - line.box[1] > 6 * height and line.box[2] - line.box[0] < .1:
        return True
    tall = line.box[3] - line.box[1]
    if tall > 1.6 * height and line.words and any(other.words and other.box[3] - other.box[1] < 1.3 * height and _next_to(line, other, height)
                                                  for other in own):
        return True  # a quotation in large type, with the rows of the column beside it
    if line.kind == 'caption' or not line.words or len(line.words) > 2:
        return line.kind == 'caption'
    apart, middle = 1.5 * min(tall, height), (line.box[0] + line.box[2]) / 2
    if any(other.kind != 'caption' and height / 2 < abs(other.box[1] - line.box[1]) < 3 * height
           and (len(other.words) > 2 and other.box[0] < middle < other.box[2] or abs(other.box[2] - line.box[2]) < .3 * height)
           for other in own):
        return False  # the rows over it or under it reach there, or begin there: it is a row of the text, or the end of one
    return any(other.kind != 'caption' and len(other.words) > len(line.words) and _next_to(line, other, height)
               and max(other.box[0] - line.box[2], line.box[0] - other.box[2]) > apart for other in own)


def _arranged(lines, column, columns):
    """The lines of a page, or of one of its columns, in the order they are read. ``columns`` gets the column of each."""
    columns.update((id(line), column) for line in lines)
    cut = column_cut(lines)
    if cut is None:
        return None
    body = _body(lines)
    height = median(line.box[3] - line.box[1] for line in body)

    def inset(line):
        """The columns go on beside it: a caption between them, not a title above them."""
        if _boxed_in(line, lines, height):
            return True
        if line.kind not in ('text', 'caption') or line.box[3] - line.box[1] > 1.2 * height:
            return False
        return any(any(0 < line.box[1] - other.box[1] < 3 * height for other in own)
                   and any(_beside(line, other) or _next_to(line, other, height) for other in own)
                   and any(0 < other.box[1] - line.box[1] < 3 * height for other in own)
                   for side in (1, -1) if (own := [other for other in body if _side(other, cut) == side]))

    def side_of(line):
        """A quotation in large type can reach a little over the strip, into the room that the rows of the other column leave it."""
        side = _side(line, cut)
        if side or not line.words or not line.box[0] < cut < line.box[2]:
            return side
        over = min(cut - line.box[0], line.box[2] - cut) / (line.box[2] - line.box[0])
        own = -1 if cut - line.box[0] > line.box[2] - cut else 1
        beside = {other.box[0] > line.box[0] for other in body if other is not line and _next_to(line, other, height)}
        return own if over < .15 and beside == {own < 0} else 0

    first, last = min(line.box[1] for line in body), max(line.box[3] for line in body)
    sections = [[]]
    for line in sorted(lines, key=lambda line: (line.box[1] + line.box[3], -line.box[2])):
        y = (line.box[1] + line.box[3]) / 2
        if (line.kind not in ('page_number', 'running_head') and first <= y <= last
                and (side_of(line) or not line.words or inset(line))):
            sections[-1].append(line)  # A missing row can straddle the strip. It must stay visible, but it breaks no column.
        else:
            sections += [[line], []]
    place = {id(line): i for i, line in enumerate(lines)}
    result, whole = [], []  # ``whole``: what is not printed in two columns, in the order it was read
    for section in [*sections, None]:
        sides = {side: sorted((line for line in section or () if side_of(line) == side), key=lambda line: place[id(line)])
                 for side in (1, 0, -1)}
        if section is not None and not (sides[1] and sides[-1]):
            whole += section
            continue
        for side, own in groupby(sorted(whole, key=lambda line: place[id(line)]), key=side_of):
            result += _down(list(own)) if side else own
        whole = []
        # The text goes on in the next column. A box of text between the columns would cut a sentence in two, so it comes after them.
        box = [line for line in sides[0] if line.words and _boxed_in(line, lines, height)]
        if len(box) >= 4:  # it has margins and paragraphs of its own
            columns.update((id(line), (*column, 0)) for line in box)
        box = box if len(box) >= 4 else [line for line in sides[0] if line.kind == 'caption']
        for side in (1, 0, -1):
            aside = box if side == 0 else [line for line in sides[side] if _aside(line, sides[side], height)]
            own = [line for line in sides[side] if not any(line is other for other in aside)]
            result += (_arranged(own, (*column, side), columns) or _down(own)) if side else own
            if side:
                columns.update((id(line), (*column, side)) for line in aside)
                result += sorted(aside, key=lambda line: line.box[1])
        result += _down(box)
    rows = {id(line) for line in body}
    if _jumps([line for line in result if id(line) in rows], cut) > _jumps([line for line in lines if id(line) in rows], cut):
        return list(lines)
    return result


def order_columns(lines):
    """Put a page of printed columns in the order it is read: down the right column, then the one to its left. The words do not
    change, and pages without columns stay as they are. Returns the column of each line, by its ``id``."""
    columns, after, last = {}, {}, None
    if order_titled(lines, columns):
        return columns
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


def _to_the_margin(run) -> bool:
    """A few rows of prose over the width of the page: some of them end at the same place at the left, and none goes further. Of 6000
    runs of 5 to 12 rows of poems, by the lengths of their lines, 4 were so in ordinary type and 9 in very large."""
    ends = [line.box[0] for line in run]
    full = [line for line in run if line.box[0] - min(ends) <= .006]
    return len(full) >= max(3, .3 * len(run)) and max(line.box[2] - line.box[0] for line in full) >= .6


def wide_prose(lines) -> bool:
    """The same for prose over the width of the page, as in a letter or a report: its rows are wider than most verse, and nearly every
    row is full, ends a paragraph or is the title of one. Of 3000 pages of poems, by the lengths of their lines, 3 were so in ordinary
    type and 7 in large. True for dialogue: there only the short rows tell where a paragraph ends."""
    rows = [line for line in lines if line.box and line.words]
    runs = [list(group) for verse, group in groupby(rows, key=lambda line: line.kind == 'verse') if verse]
    for run in runs:
        if _to_the_margin(run):
            for line in run:
                line.kind = 'text'
    runs = [run for run in runs if run[0].kind == 'verse' and max(line.box[2] - line.box[0] for line in run) >= .55]
    pairs = [pair for run in runs for pair in zip(run, run[1:]) if pair[1].box[1] > pair[0].box[1]]
    if len(pairs) < 4:
        return False
    edge = quantiles((line.box[0] for run in runs for line in run), n=10)[0]
    step = 1.25 * median(after.box[1] - line.box[1] for line, after in pairs)
    widest = max(line.box[2] - line.box[0] for run in runs for line in run)
    above = {id(after): after.box[1] - line.box[1] for line, after in zip(rows, rows[1:])}
    full = early = titles = 0
    for line, after in pairs:
        if _no_room(line, after, edge):
            full += 1
        elif not 0 < above.get(id(line), 0) <= step and line.box[2] - line.box[0] < .55 * widest:
            titles += 1  # over a paragraph, after white
        elif after.box[1] - line.box[1] <= step and not line.text.rstrip('"”\'’״) ').endswith(('.', '?', '!', ':', ';')):
            early += 1
    below = sum(abs(line.box[2] - after.box[2]) <= .02 for line, after in pairs)  # not rows set in the middle
    # Dialogue has few full rows, but there every row that stops early ends a sentence. Hardly a poem is so.
    talk = len(pairs) >= 12 and full >= max(4, .15 * len(pairs)) and early <= .03 * len(pairs)
    if (talk or full >= .5 * (len(pairs) - titles) and early <= .1 * len(pairs)) and below >= .6 * len(pairs):
        for run in runs:
            for line in run:
                line.kind = 'text'
        return talk
    return False


def prose_in_columns(lines, columns, below_rule=()):
    """Beside a picture the rows of a column are short, like verse, and can look like notes under it. Verse has white over it or under
    it. Rows that go on from the text of their column, at the same distance, are text; the ids in ``below_rule`` are notes for sure."""
    for column in {place for place in columns.values() if place}:
        own = sorted((line for line in lines if columns.get(id(line)) == column and line.box and line.words
                      and line.kind in ('text', 'verse', 'footnote')), key=lambda line: line.box[1])
        gaps = [b.box[1] - a.box[1] for a, b in zip(own, own[1:])]
        if len(own) < 8:
            continue
        pitch = median(gaps)
        runs = [list(run) for _, run in groupby(own, key=lambda line: line.kind)]
        for i, run in enumerate(runs):
            if run[0].kind == 'text' or len(run) == len(own) or any(id(line) in below_rule for line in run):
                continue
            over = run[0].box[1] - runs[i-1][-1].box[1] if i else None
            under = runs[i+1][0].box[1] - run[-1].box[1] if i + 1 < len(runs) else None
            if run[0].kind == 'footnote':
                # Notes are set in small type, with their rows closer to each other. These are the rows under a picture.
                rows = [b.box[1] - a.box[1] for a, b in zip(run, run[1:])]
                if len(rows) >= 2 and all(abs(row - pitch) <= .06 * pitch for row in rows) and (
                        median(line.box[3] - line.box[1] for line in run) >= .93 * median(line.box[3] - line.box[1] for line in own)):
                    for line in run:
                        line.kind, line.note = 'text', None
            elif all(gap is None or gap <= 1.3 * pitch for gap in (over, under)):
                for line in run:
                    line.kind = 'text'


def prose_round_a_picture(lines):
    """The rows of prose that follow the edge of a drawing get shorter and longer little by little, and look like verse. Each of them is as
    full as the rows next to it, and few end with a sign of punctuation. For a page with a picture only. Returns the ids of the rows that are prose."""
    found = set()
    for verse, group in groupby([line for line in lines if line.box and line.words], key=lambda line: line.kind == 'verse'):
        group = list(group)
        if not verse or len(group) < 12:
            continue
        lefts = [line.box[0] for line in group]
        full = sum(_no_room(a, b, min(lefts[max(0, i - 2):i + 3])) for i, (a, b) in enumerate(zip(group, group[1:])))
        ends = sum(line.text.rstrip('"”״')[-1:] in '.,;:!?' for line in group)
        if full >= .9 * (len(group) - 1) and ends <= .4 * len(group):
            for line in group:
                line.kind = 'text'
                found.add(id(line))
    return found


def ends_short(lines, index, columns, edge=None):
    """The row ends a sentence, and the first word of the next row had room left in it: the last row of a paragraph. ``edge`` is
    where full rows end; without it, the rows near this one tell."""
    line = lines[index]
    after = next((other for other in lines[index + 1:] if other.box and other.words), None)
    if after is None or not line.text.rstrip('"”״\'’)').endswith(('.', '?', '!', ':')):
        return False
    if edge is not None:
        return not _no_room(line, after, edge + .02)
    near = [other.box[0] for other in lines[max(0, index - 3):index + 4] if other.box and other.words and other.kind == line.kind
            and columns.get(id(other)) == columns.get(id(line)) and abs(other.box[1] - line.box[1]) < 5 * (line.box[3] - line.box[1])]
    return not _no_room(line, after, min(near) + .02)
