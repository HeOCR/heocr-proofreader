"""The rows of a poem in two halves: one white strip runs down through all of them.

Such rows can fill the whole width, like prose, and a reader gives each as one row. In prose the white between two words stands
elsewhere in every row, so four rows in a run hardly ever share a strip as wide as a letter is high. When the strip is wide, a reader
takes the halves for two columns. Those of prose are set close; the few words of half a row of verse stand far from each other."""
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
    for words, box in zip((line.words[:count], line.words[count:]), halves):
        _spread(words, box, gray)


def _figures(rows) -> bool:
    """Rows of a form or a table: many of them have digits or Latin letters. Verse has hardly any."""
    return sum(any(re.search('[0-9A-Za-z₪%]', word.text) for word in line.words) for line in rows) > .25 * len(rows)


def _straight(run):
    """The right halves end at one place too."""
    end = median(b for _, b in run)
    return sum(abs(b - end) <= _SAME for _, b in run) >= .7 * len(run)


def halved(lines, gray, normal, spacing):
    """The runs of rows that part at one place in the middle, and at that place only: each row with its strip."""
    least = .8 * normal * gray.height / gray.width
    rows = sorted((line for line in lines if line.kind in ('text', 'heading') and line.box and len(line.words) >= 4), key=lambda line: line.box[1])
    whites = [_whites(line, gray, least) for line in rows]
    found, start = [], 0
    while start <= len(rows) - ROWS:
        runs = [run for strip in whites[start] if len(run := _run(whites, rows, start, strip, least, spacing)) >= ROWS]
        if len(runs) > 1:  # where words stand far apart, other whites can meet too: only one strip has two straight edges
            runs = [run for run in runs if _straight(run)]
        if len(runs) == 1:
            run, end = runs[0], median(b for _, b in runs[0])
            if _straight(run):  # both halves are set to their margins: a row of prose
                while run and abs(run[-1][1] - end) > _SAME:  # before or after them is not
                    run.pop()
                if abs(run[0][1] - end) > _SAME:
                    start += 1
                    continue
            own = rows[start:start + len(run)]
            left, right = min(line.box[0] for line in own), max(line.box[2] for line in own)
            if (len(run) >= ROWS and not _figures(own) and .35 < (sum(run[0]) / 2 - left) / (right - left) < .65
                    and sum(_parts(line, white) >= 2 for line, white in zip(own, run)) >= .8 * len(run)):
                found.append(list(zip(own, run)))
                start += len(run)
                continue
        start += 1
    return found


def paired(lines, gray, normal, spacing):
    """The runs of rows whose halves were read apart: the right and the left half of each row, with the strip between them."""
    least = .8 * normal * gray.height / gray.width
    rows = []
    for line in sorted((line for line in lines if line.kind in ('text', 'heading') and line.box and line.words), key=lambda line: sum(line.box[1::2])):
        if rows and abs(sum(line.box[1::2]) - sum(rows[-1][0].box[1::2])) < normal:
            rows[-1].append(line)
        else:
            rows.append([line])

    def halves(row):
        if len(row) != 2:
            return None
        right, left = sorted(row, key=lambda line: -line.box[2])
        strip = left.box[2], right.box[0]
        return (right, left, strip) if min(len(right.words), len(left.words)) >= 2 and strip[1] - strip[0] >= least else None

    def loose(half):
        """Most of its words stand a letter's height apart."""
        return len(_whites(half, gray, .9 * least / .8)) >= .6 * (len(half.words) - 1)

    found, run = [], []
    for row in [*rows, []]:
        own = halves(row)
        if run and (own is None or abs(own[2][0] - run[-1][2][0]) > _SAME or own[0].box[1] - run[-1][0].box[1] > 2.5 * spacing):
            left, right = min(half.box[0] for _, half, _ in run), max(half.box[2] for half, _, _ in run)
            if (len(run) >= ROWS and not _figures([half for one in run for half in one[:2]]) and .35 < (sum(run[0][2]) / 2 - left) / (right - left) < .65
                    and sum(loose(half) for one in run for half in one[:2]) >= len(run)):
                found.append(run)
            run = []
        if own:
            run.append(own)
    return found


def without_poems(lines, tables, gray):
    """heocr can take the rows of a poem in two halves for tables with no rules, a few rows in each. They go back among the lines;
    the other tables stay. The columns of a real table hardly ever have straight edges on both sides of the white."""
    loose = [table for table in tables if not table.ruled and table.lines and all(line.box and line.words for line in table.lines)]
    if not loose:
        return tables
    rows = sorted((line for line in [*lines, *(line for table in loose for line in table.lines)] if line.box and line.words), key=lambda line: line.box[1])
    normal = median(line.box[3] - line.box[1] for line in rows)
    spacing = median([b.box[1] - a.box[1] for a, b in zip(rows, rows[1:]) if b.box[1] - a.box[1] >= .8 * normal] or [1.2 * normal])
    verse = {id(line) for run in halved(rows, gray, normal, spacing) if _straight([strip for _, strip in run]) for line, _ in run}
    gone = [table for table in loose if all(id(line) in verse for line in table.lines)]
    for table in gone:
        top = min(line.box[1] for line in table.lines)
        at = next((i for i, line in enumerate(lines) if line.box and line.box[1] > top), len(lines))
        for line in table.lines:
            line.paragraph = 0
        lines[at:at] = table.lines
    return [table for table in tables if not any(table is own for own in gone)]


def verse_in_halves(lines, gray, normal, spacing) -> None:
    """Make every printed row of such a poem one row of verse, whose words leave the white between the halves free."""
    for run in paired(lines, gray, normal, spacing):
        first = min(next(i for i, line in enumerate(lines) if line is half) for one in run for half in one[:2])
        for right, left, _ in run:
            right.words = [*right.words, *left.words]
            right.box = left.box[0], min(right.box[1], left.box[1]), right.box[2], max(right.box[3], left.box[3])
            right.kind = 'verse'
        gone = {id(half) for one in run for half in one[:2]}
        before = sum(id(line) not in gone for line in lines[:first])
        lines[:] = [line for line in lines if id(line) not in gone]
        lines[before:before] = [right for right, _, _ in run]
    for run in halved(lines, gray, normal, spacing):
        for line, strip in run:
            line.kind = 'verse'
            part(line, strip, gray)
