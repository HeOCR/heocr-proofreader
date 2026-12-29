"""The rows of a poem in two halves: one white strip runs down through all of them.

Such rows can fill the whole width, like prose, and a reader gives each as one row. In prose the white between two words stands
elsewhere in every row, so four rows in a run hardly ever share a strip as wide as a letter is high. When the strip is wide, a reader
takes the halves for two columns. Those of prose are set close; the few words of half a row of verse stand far from each other.

In other books the left half begins where the right one ends, after a white that is as wide in every row. It then stands elsewhere
in every row, but no other white of the row is nearly as wide."""
from __future__ import annotations

import re
from statistics import median

ROWS = 4  # fewer can be chance
_SAME = .01  # of the page's width


def _whites(line, gray, least):
    """The places inside a row with no ink from its top to its foot, as wide as ``least`` or wider: 0 to 1 of the page."""
    import numpy as np

    left, top, right, bottom = line.box
    trim = .08 * (bottom - top)
    box = (round(left * gray.width), round((top + trim) * gray.height), round(right * gray.width), round((bottom - trim) * gray.height))
    if box[2] - box[0] < 20 or box[3] - box[1] < 5:
        return []
    with gray.crop(box) as crop:
        row = np.asarray(crop, dtype=np.int16)
    paper, dark = np.percentile(row, 98), row.min()
    inked = np.flatnonzero((row < (paper + dark) / 2).sum(axis=0) > 1)
    if paper - dark < 40 or not len(inked):
        return []
    return [(float(box[0] + a + 1) / gray.width, float(box[0] + b) / gray.width) for a, b in zip(inked, inked[1:]) if (b - a - 1) / gray.width >= least]


def _parts(line, strip):
    """How many words stand on the side of the strip that has fewer."""
    if isinstance(line, tuple):  # two halves
        return min(len(half.words) for half in line)
    middle = (strip[0] + strip[1]) / 2
    right = sum((word.box[0] + word.box[2]) / 2 > middle for word in line.words if word.box)
    return min(right, len(line.words) - right)


def _like(strip, whites, least):
    """The white of another row where this strip is: the left half begins at the same place, and the strip is as white there."""
    return next(((a, b) for a, b in whites if abs(a - strip[0]) <= _SAME and min(b, strip[1]) - max(a, strip[0]) >= least), None)


def _run(whites, rows, start, strip, least, spacing):
    """The rows from ``start`` on that part at the strip, with the white of each."""
    own = [strip]
    for before, line, row in zip(rows[start:], rows[start + 1:], whites[start + 1:]):
        white = _like(strip, row, least) if line.box[1] - before.box[1] <= 2.5 * spacing else None
        if white is None:
            break
        own.append(white)
    return own


def _widest(line, gray, least):
    """The white of a row that is much wider than all its others."""
    whites = sorted(_whites(line, gray, .25 * least), key=lambda white: white[0] - white[1])
    if not whites or whites[0][1] - whites[0][0] < least:
        return None
    return whites[0] if len(whites) == 1 or whites[0][1] - whites[0][0] >= 1.8 * (whites[1][1] - whites[1][0]) else None


def _moving(widest, rows, start, spacing):
    """The rows from ``start`` on whose widest white is as wide as in the first of them, wherever it stands."""
    own = []
    for n in range(start, len(rows)):
        white = widest[n]
        if white is None or own and (rows[n].box[1] - rows[n - 1].box[1] > 2.5 * spacing
                                     or abs((white[1] - white[0]) - (own[0][1] - own[0][0])) > _SAME):
            break
        own.append(white)
    return own


def _to_and_fro(strips) -> bool:
    return max(a for a, _ in strips) - min(a for a, _ in strips) > 4 * _SAME


def _in_the_middle(strips, edges) -> bool:
    """The whites stand near the middle: of the poem, or each of its own row, whose left and right edges are given."""
    if not _to_and_fro(strips):
        edges = [(min(a for a, _ in edges), max(b for _, b in edges))] * len(strips)
    return .35 < median((sum(strip) / 2 - a) / (b - a) for strip, (a, b) in zip(strips, edges)) < .65


def _spread(words, box, gray):
    """Lay the words over the ink of a box, each as wide as its letters are many."""
    import numpy as np

    left, top, right, bottom = (round(edge * size) for edge, size in zip(box, gray.size * 2))
    with gray.crop((left, top, right, bottom)) as crop:
        row = np.asarray(crop, dtype=np.int16)
    inked = np.flatnonzero((row < (np.percentile(row, 98) + row.min()) / 2).sum(axis=0) > 1)
    if not len(inked) or not words:
        return
    letters = np.cumsum([0] + [max(1, len(word.text)) for word in words]) / sum(max(1, len(word.text)) for word in words)
    at = [int(inked[::-1][min(len(inked) - 1, round(share * (len(inked) - 1)))]) for share in letters]  # Hebrew runs from the right
    for word, a, b in zip(words, at, at[1:]):
        word.box = (float(left + b) / gray.width, box[1], float(left + a) / gray.width, box[3])


def part(line, strip, gray):
    """Give the words of a row their half: as many letters stand right of the strip as the ink there says."""
    import numpy as np

    left, top, right, bottom = line.box
    halves = (strip[1], top, right, bottom), (left, top, strip[0], bottom)
    ink = []
    for box in halves:
        with gray.crop([round(edge * size) for edge, size in zip(box, gray.size * 2)]) as crop:
            row = np.asarray(crop, dtype=np.int16)
        ink.append(int(((row < (np.percentile(row, 98) + row.min()) / 2).sum(axis=0) > 1).sum()) if row.size else 0)
    letters = np.cumsum([max(1, len(word.text)) for word in line.words])
    count = 1 + int(np.argmin(abs(letters[:-1] / letters[-1] - ink[0] / max(1, sum(ink)))))
    whites = _whites(line, gray, .2 * (bottom - top) * gray.height / gray.width)
    if len(whites) == len(line.words) - 1:  # every white between two words is seen, and no other
        count = sum(a >= strip[0] - 1e-6 for a, _ in whites)
    for words, box in zip((line.words[:count], line.words[count:]), halves):
        _spread(words, box, gray)


def _figures(rows) -> bool:
    """Rows of a form or a table: many of them have digits or Latin letters. Verse has hardly any."""
    return sum(any(re.search('[0-9A-Za-z₪%]', word.text) for word in line.words) for line in rows) > .25 * len(rows)


def _no_table(run) -> bool:
    """The columns of a real table hardly ever have straight edges on both sides of the white, or a white that goes to and fro. Where
    the left halves only begin at one place, there must be more rows, with more words on each side."""
    strips = [strip for _, strip in run]
    if _straight(strips) or _to_and_fro(strips):
        return True
    return len(run) >= 6 and sum(_parts(line, strip) >= 3 for line, strip in run) >= .8 * len(run)


def _straight(run):
    """The right halves end at one place too."""
    end = median(b for _, b in run)
    return sum(abs(b - end) <= _SAME for _, b in run) >= .7 * len(run)


def halved(lines, gray, normal, spacing):
    """The runs of rows that part in the middle, at one place and at that place only or by whites as wide: each row with its strip."""
    least = .8 * normal * gray.height / gray.width
    rows = sorted((line for line in lines if line.kind in ('text', 'heading') and line.box and len(line.words) >= 4), key=lambda line: line.box[1])
    whites = [_whites(line, gray, least) for line in rows]
    widest = [_widest(line, gray, least) for line in rows]
    found, start = [], 0
    while start <= len(rows) - ROWS:
        runs = [run for strip in whites[start] if len(run := _run(whites, rows, start, strip, least, spacing)) >= ROWS]
        if len(runs) > 1:  # where words stand far apart, other whites can meet too: only one strip has two straight edges
            runs = [run for run in runs if _straight(run)]
        run = _moving(widest, rows, start, spacing)
        if len(run) >= ROWS and (len(runs) != 1 or len(run) > len(runs[0])):  # some rows of these part at one place by chance
            runs = [run]
        if len(runs) == 1:
            run, end = runs[0], median(b for _, b in runs[0])
            if _straight(run):  # both halves are set to their margins: a row of prose
                while run and abs(run[-1][1] - end) > _SAME:  # before or after them is not
                    run.pop()
                if abs(run[0][1] - end) > _SAME:
                    start += 1
                    continue
            own = rows[start:start + len(run)]
            if (len(run) >= ROWS and not _figures(own) and _in_the_middle(run, [line.box[::2] for line in own])
                    and sum(_parts(line, white) >= 2 for line, white in zip(own, run)) >= .8 * len(run)):
                found.append(list(zip(own, run)))
                start += len(run)
                continue
        start += 1
    return found


def _printed(lines, normal):
    """The lines that stand on one printed row together, from the top."""
    rows = []
    for line in sorted((line for line in lines if line.kind in ('text', 'heading') and line.box and line.words), key=lambda line: sum(line.box[1::2])):
        if rows and abs(sum(line.box[1::2]) - sum(rows[-1][0].box[1::2])) < normal:
            rows[-1].append(line)
        else:
            rows.append([line])
    return rows


def _two(row, least):
    """The right half, the left one and the strip between them."""
    if len(row) != 2:
        return None
    right, left = sorted(row, key=lambda line: -line.box[2])
    strip = left.box[2], right.box[0]
    return (right, left, strip) if min(len(right.words), len(left.words)) >= 2 and strip[1] - strip[0] >= least else None


def _loose(half, gray, least):
    """Most of its words stand a letter's height apart."""
    return len(_whites(half, gray, .9 * least / .8)) >= .6 * (len(half.words) - 1)


def mixed(lines, gray, normal, spacing):
    """The runs of rows of which some were read whole and others in two halves: each row, a line or its two halves, with its strip.
    The halves are joined only where as many rows were read whole, or where the white goes to and fro, as between columns it never does."""
    least = .8 * normal * gray.height / gray.width
    rows = []  # each row, its whites, and the widest of them
    for row in _printed(lines, normal):
        if own := _two(row, least):
            rows.append((own[:2], [own[2]], own[2]))
        else:
            rows += [(line, _whites(line, gray, least), _widest(line, gray, least)) for line in row if len(line.words) >= 4]

    def top(row):
        return min(half.box[1] for half in row) if isinstance(row, tuple) else row.box[1]

    def onward(start, white, following):
        run = [(rows[start][0], white)]
        for before, after in zip(rows[start:], rows[start + 1:]):
            strip = following(after) if top(after[0]) - top(before[0]) <= 2.5 * spacing else None
            if strip is None:
                break
            run.append((after[0], strip))
        return run

    def is_verse(run):
        strips = [strip for _, strip in run]
        halves = [half for row, _ in run if isinstance(row, tuple) for half in row]
        every = [line for row, _ in run for line in (row if isinstance(row, tuple) else (row,))]
        whole = len(run) - len(halves) // 2
        edges = [(row[1].box[0], row[0].box[2]) if isinstance(row, tuple) else row.box[::2] for row, _ in run]
        return (len(run) >= ROWS and halves and (whole >= max(ROWS, len(halves) // 2) or _to_and_fro(strips)
                                                 and max(b - a for a, b in strips) - min(b - a for a, b in strips) <= 2 * _SAME)
                and not _figures(every) and _in_the_middle(strips, edges)
                and sum(_parts(row, strip) >= 2 for row, strip in run) >= .8 * len(run))

    found, start = [], 0
    while start <= len(rows) - ROWS:
        _, whites, widest = rows[start]
        runs = [onward(start, white, lambda after, white=white: _like(white, after[1], least)) for white in whites]
        if widest:
            wide = widest[1] - widest[0]
            runs.append(onward(start, widest, lambda after: after[2] if after[2] and abs(after[2][1] - after[2][0] - wide) <= _SAME else None))
        run = max(runs, key=len, default=[])
        if run and is_verse(run):
            found.append(run)
            start += len(run)
        else:
            start += 1
    return found


def _long(halves):
    """Columns of prose: half a row of verse has some 15 to 25 letters and spaces, a row in one of two columns 30 and more."""
    return median(len(re.sub('[\u0591-\u05bd\u05bf-\u05c7]', '', half.text)) for half in halves) >= 29


def paired(lines, gray, normal, spacing):
    """The runs of rows whose halves were read apart: the right and the left half of each row, with the strip between them."""
    least = .8 * normal * gray.height / gray.width
    found, run = [], []
    for row in [*_printed(lines, normal), []]:
        own = _two(row, least)
        if run and (own is None or abs(own[2][0] - run[-1][2][0]) > _SAME or own[0].box[1] - run[-1][0].box[1] > 2.5 * spacing):
            strips, edges = [one[2] for one in run], [(left.box[0], right.box[2]) for right, left, _ in run]
            halves = [half for one in run for half in one[:2]]
            if (len(run) >= ROWS and not _figures(halves) and not _long(halves) and _in_the_middle(strips, edges)
                    and sum(_loose(half, gray, least) for half in halves) >= len(run)):
                found.append(run)
            run = []
        if own:
            run.append(own)
    return found


def without_poems(lines, tables, gray):
    """heocr can take the rows of a poem in two halves for tables with no rules, a few rows in each. They go back among the lines;
    the other tables stay."""
    loose = [table for table in tables if not table.ruled and table.lines and all(line.box and line.words for line in table.lines)]
    if not loose:
        return tables
    rows = sorted((line for line in [*lines, *(line for table in loose for line in table.lines)] if line.box and line.words), key=lambda line: line.box[1])
    normal = median(line.box[3] - line.box[1] for line in rows)
    spacing = median([b.box[1] - a.box[1] for a, b in zip(rows, rows[1:]) if b.box[1] - a.box[1] >= .8 * normal] or [1.2 * normal])
    verse = {id(line) for run in [*mixed(rows, gray, normal, spacing), *halved(rows, gray, normal, spacing)] if _no_table(run)
             for row, _ in run for line in (row if isinstance(row, tuple) else (row,))}
    gone = [table for table in loose if all(id(line) in verse for line in table.lines)]
    for table in gone:
        top = min(line.box[1] for line in table.lines)
        at = next((i for i, line in enumerate(lines) if line.box and line.box[1] > top), len(lines))
        for line in table.lines:
            line.paragraph = 0
        lines[at:at] = table.lines
    return [table for table in tables if not any(table is own for own in gone)]


def verse_in_halves(lines, gray, normal, spacing) -> bool:
    """Make every printed row of such a poem one row of verse, whose words leave the white between the halves free. Whether there are any."""
    any_found = False
    for find in (mixed, paired):
        for run in find(lines, gray, normal, spacing):
            rows = [row if len(row) == 2 else (row[:2], row[2]) for row in run]
            own = {id(line) for row, _ in rows for line in (row if isinstance(row, tuple) else (row,))}
            first = min(i for i, line in enumerate(lines) if id(line) in own)
            lines[:] = [line for line in lines if id(line) not in own]
            lines[first:first] = [_one_row(row, strip, gray) for row, strip in rows]
            any_found = True
    for run in halved(lines, gray, normal, spacing):
        for line, strip in run:
            _one_row(line, strip, gray)
        any_found = True
    return any_found


def _one_row(row, strip, gray):
    if isinstance(row, tuple):
        line, left = row
        line.words = [*line.words, *left.words]
        line.box = left.box[0], min(line.box[1], left.box[1]), line.box[2], max(line.box[3], left.box[3])
    else:
        line = row
        part(line, strip, gray)
    line.kind = 'verse'
    return line
