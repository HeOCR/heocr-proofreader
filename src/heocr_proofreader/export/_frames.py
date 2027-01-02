"""Find simple closed frames around runs of ordinary text in the library Word export."""
from __future__ import annotations

from itertools import groupby


def marked_rows(lines):
    """Consecutive rows only. Separate marks can sit next to one another."""
    return [[i for i, _ in group] for frame, group in groupby(enumerate(lines), lambda item: item[1].frame) if frame]


def covers(figure, line) -> bool:
    return bool(line.box and figure.x[0] <= (line.box[0] + line.box[2]) / 2 <= figure.x[1]
                and figure.y <= (line.box[1] + line.box[3]) / 2 <= figure.end)


def covers_marked_text(figure, lines):
    return any(line.frame and covers(figure, line) for line in lines)


def marked_cells(lines, rows):
    """A frame marked by hand: a paragraph for each line, on the side that the proofreader chose. Justified rows that run on are one
    paragraph, and a list in two columns stands side by side as in print."""
    from heocr_proofreader.framed import Part, Piece, layout

    def chosen(row):
        align = lines[row].frame_align
        return align if align in ('center', 'both', 'end') else 'start'

    own = [Part([Piece(row)], chosen(row)) for row in rows]
    printed = layout(lines, rows)
    if printed is None:
        return [[own]]
    out = []
    for cells in printed:
        out.append([])
        for cell in cells:
            out[-1].append([])
            for part in cell:
                if len(part.pieces) > 1 and all(chosen(piece.row) == 'both' for piece in part.pieces):
                    out[-1][-1].append(part)
                else:
                    out[-1][-1] += [Part([piece], chosen(piece.row)) for piece in part.pieces]
    return out


def _alignment(boxes, left, right):
    """Measure line ends relative to the frame. A single full-width line is ambiguous."""
    width = right - left
    margins = [((a - left) / width, (right - b) / width) for a, _, b, _ in boxes]
    if all(abs(a - b) <= .07 for a, b in margins) and any(min(a, b) > .12 for a, b in margins):
        return 'center'
    if max(b for _, b in margins) > .12 or max(b for _, b in margins) - min(b for _, b in margins) > .04:
        return ''
    if len(margins) >= 2 and all(a <= .12 for a, _ in margins[:-1]):
        return 'both'
    # Word's start edge of a bidi paragraph is the physical right. 'right' is reversed by RTL importers.
    return 'start' if any(a > .2 for a, _ in margins) else ''


def _rules_alone(gray, frame, lines) -> set[int]:
    """The rows that were read from the frame's upper or lower rule: they lie on it, and the scan shows nothing else there. What the
    proofreader wrote or confirmed is text, and so is a row that any other ink touches."""
    import numpy as np

    h, w = gray.shape
    x, y, r, b = frame
    dark = gray < np.median(gray[y:b + 1, x:r + 1]) - 30
    rest = dark.copy()

    def clear(at, along, marks):
        """Take away the rule in the three rows ``at``, with the row of soft ink at each side of it."""
        first = last = max(at, key=along)
        while first > 0 and along(first - 1) > .5:
            first -= 1
        while last + 1 < len(marks) and along(last + 1) > .5:
            last += 1
        marks[max(0, first - 1):last + 2] = False

    for edge in (range(y, y + 3), range(b - 2, b + 1)):
        clear(edge, lambda i: dark[i, x:r + 1].mean(), rest)
    for edge in (range(x, x + 3), range(r - 2, r + 1)):
        clear(edge, lambda i: dark[y:b + 1, i].mean(), rest.T)
    found = set()
    for i, line in enumerate(lines):
        if not line.box or any(token.by == 'user' for token in line.tokens):
            continue
        left, top, right, bottom = line.box[0] * w, line.box[1] * h, line.box[2] * w, line.box[3] * h
        if left < x - 3 or right > r + 3 or not any(top - 2 <= edge <= bottom + 2 for edge in (y, b)):
            continue
        if not rest[max(0, int(top) - 2):int(bottom) + 3, max(0, int(left) - 1):int(right) + 2].any():
            found.add(i)
    return found


_WIDTH = 1200  # as the tables are looked at: a thin rule is gone in a smaller picture
_KINDS = {'text', 'verse', 'heading', 'caption'}


def find(scan, lines, figures, tables):
    """The printed frames around ordinary text: of each its rows, their alignment (or, where they differ, how they stand:
    ``framed.layout``), and the rows that are its own rules read as letters."""
    found = _straight(scan, lines, figures, tables)
    taken = {i for rows, _, rules in found for i in (*rows, *rules)}
    try:
        more = _measured(scan, lines, figures, tables) if scan else []
    except (OSError, ValueError):
        more = []
    return sorted(found + [frame for frame in more if taken.isdisjoint((*frame[0], *frame[2]))], key=lambda frame: frame[0][0])


def _sides_of(ink, level, upright, area, width, height):
    """The four rules of a frame as straight lines on the page (top, bottom, left, right), or None when the rules in the area are not
    one frame: a rule is missing, there is one more inside, or a side is open."""
    import numpy as np

    from heocr_proofreader.tables import _at, _rules

    left, top, right, bottom = area
    part = slice(max(0, top), bottom + 1), slice(max(0, left), right + 1)
    across, _, short_across = _rules(level[part], max(0, left), max(0, top), width, height)
    down, _, short_down = _rules(upright[part].T, max(0, top), max(0, left), height, width)
    if len(across) != 2 or len(down) != 2:
        return None
    middle = (left + right) / 2 / width, (top + bottom) / 2 / height
    y0, y1 = (_at(rule, middle[0]) for rule in across)
    x0, x1 = (_at(rule, middle[1]) for rule in down)
    # Both rules of a pair lean alike, as far as the frame goes: it is short, and the rules are known by their places across the page.
    if (abs((across[0][1] - across[0][0]) - (across[1][1] - across[1][0])) * (x1 - x0) > .008
            or abs((down[0][1] - down[0][0]) - (down[1][1] - down[1][0])) * (y1 - y0) > .008):
        return None
    for marks, rules, a, b, along, over in ((ink, across, x0, x1, width, height), (ink.T, down, y0, y1, height, width)):
        start, end = a * along, b * along
        corner = min(.2 * (end - start), 30)  # it can be round
        places = np.arange(round(start + corner), round(end - corner))
        for rule in rules:
            at = np.clip(np.round([_at(rule, n / along) * over for n in places]).astype(int), 4, marks.shape[0] - 5)
            inked = np.any([marks[at + step, places] for step in range(-4, 5)], axis=0)
            if not len(inked) or inked.mean() < .88 or len(inked) >= 40 and not (inked[:len(inked) // 4].mean() > .6 and inked[-(len(inked) // 4):].mean() > .6):
                return None
    return across[0], across[1], down[0], down[1]


def _measured(scan, lines, figures, tables):
    """Frames that ``_straight`` is too strict for: tilted, thick, with a small gap or round corners, and with rows that do not all
    stand alike. Each rule is measured as it runs. Everything inside has to be the text of its rows."""
    import numpy as np
    from PIL import Image, ImageFilter

    from heocr_proofreader import framed
    from heocr_proofreader.tables import _at, _long_runs

    from ._figures import _areas, _grown

    with Image.open(scan) as image:
        gray = image.convert('L')
    if gray.width > _WIDTH:
        gray = gray.resize((_WIDTH, max(1, round(gray.height * _WIDTH / gray.width))), Image.Resampling.BILINEAR)
    width, height = gray.size
    with gray.filter(ImageFilter.BoxBlur(16)) as background:
        ink = np.asarray(background, dtype=np.int16) - np.asarray(gray, dtype=np.int16) > 25
    long = max(20, round(.035 * width))
    level, upright = _long_runs(ink, long), _long_runs(ink.T, long).T
    found = []
    for x, y, r, b in _areas(_grown(level | upright)):
        if not (.15 * width < r - x < .97 * width and .025 * height < b - y < .8 * height):
            continue
        sides = _sides_of(ink, level, upright, (x, y, r, b), width, height)
        if not sides:
            continue
        top, bottom, left, right = sides
        lean = (top[1] - top[0] + bottom[1] - bottom[0]) / 2  # how much lower the right edge of the page is, in heights of the page
        rows, rules, unclear = [], [], False
        for i, line in enumerate(lines):
            if not line.box:
                continue
            x0, y0, x1, y1 = line.box
            centre, middle = (x0 + x1) / 2, (y0 + y1) / 2
            over, under, before, after = _at(top, centre), _at(bottom, centre), _at(left, middle), _at(right, middle)
            if x1 <= before or x0 >= after or middle < over - .01 or middle > under + .01:
                continue
            edge = next((rule for rule in (top, bottom) if abs(_at(rule, centre) - middle) <= max(.004, .5 * (y1 - y0) - .004)), None)
            if edge is not None:
                if over < middle < under or before - .01 < x0 and x1 < after + .01:
                    if any(token.by == 'user' for token in line.tokens) or not _only_rule(ink, edge, line.box, (left, right)):
                        unclear = True
                    else:
                        rules.append(i)
                continue
            if not over < middle < under:
                continue
            if x0 < before - .004 or x1 > after + .004:
                unclear = True
            rows.append(i)
        if unclear or not rows or set(range(rows[0], rows[-1] + 1)) - set(rules) != set(rows):
            continue
        kinds = {lines[i].kind for i in rows}
        if not kinds <= _KINDS or not kinds & {'text', 'verse'} or any(not lines[i].box for i in rows):
            continue
        outside = [line for i, line in enumerate(lines) if i not in rows and i not in rules and line.kind in ('text', 'verse') and line.text.strip()]
        if b - y > .5 * height and not outside:  # a border around the whole page
            continue
        box = min(left), _at(top, .5), max(right), _at(bottom, .5)
        if any(_meets(table.box, box) for table in tables):
            continue
        # A heavy frame is itself found as a picture. Any other picture here is a picture.
        if any(_meets(place, box) and not _same(place, box) for place in ((fig.x[0], fig.y, fig.x[1], fig.end) for fig in figures)):
            continue
        if not _only_text(ink, sides, [lines[i].box for i in (*rows, *rules)]):
            continue
        # With the tilt taken out rows at one height are side by side, and each is as high as its letters.
        flat = {}
        for i in rows:
            x0, y0, x1, y1 = lines[i].box
            slack = min(.35 * (y1 - y0), abs(lean) * (x1 - x0) / 2)
            shift = lean * ((x0 + x1) / 2 - .5)
            flat[i] = x0, y0 + slack - shift, x1, y1 - slack - shift
        middle = (box[1] + box[3]) / 2
        cells = framed.layout(lines, rows, _at(left, middle), _at(right, middle), flat)
        if cells is None or len(rows) == 1 and cells[0][0][0].align != 'center':
            continue  # one row from side to side says nothing
        found.append((rows, cells, sorted(rules)))
    return found


def _meets(a, b) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _same(a, b) -> bool:
    return all(abs(one - other) < .025 for one, other in zip(a, b))


def _only_rule(ink, rule, box, sides) -> bool:
    """A row read from a rule: in its place there is no ink but the rule's. It may reach the corners, where the sides begin."""
    from heocr_proofreader.tables import _at

    height, width = ink.shape
    left, right = (_at(side, (box[1] + box[3]) / 2) * width for side in sides)
    columns = range(max(0, int(box[0] * width), round(left) + 10), min(width, int(box[2] * width) + 1, round(right) - 9))
    for x in columns:
        y = round(_at(rule, x / width) * height)
        column = ink[max(0, int(box[1] * height) - 2):int(box[3] * height) + 3, x].copy()
        at = y - max(0, int(box[1] * height) - 2)
        column[max(0, at - 9):max(0, at + 10)] = False
        if column.any():
            return False
    # Letters that touch the rule make it uneven, and a single one is enough: the row is text then.
    thick = [int(ink[max(0, round(_at(rule, x / width) * height) - 9):round(_at(rule, x / width) * height) + 10, x].sum()) for x in columns]
    return len(thick) > 20 and max(thick) <= sorted(thick)[len(thick) // 2] + 3


def _only_text(ink, sides, boxes) -> bool:
    """Inside the frame there is hardly any ink beside the rows that were read: no picture, and no row that nobody read."""
    from heocr_proofreader.tables import _at

    from ._figures import _areas

    top, bottom, left, right = sides
    height, width = ink.shape
    y0, y1 = (round(_at(rule, .5) * height) for rule in (top, bottom))
    x0, x1 = (round(_at(rule, (y0 + y1) / 2 / height) * width) for rule in (left, right))
    rest = ink.copy()
    for box in boxes:
        rest[max(0, int(box[1] * height) - 5):int(box[3] * height) + 6, max(0, int(box[0] * width) - 8):int(box[2] * width) + 9] = False
    inset = 12 + round(abs(top[1] - top[0]) * height * (x1 - x0) / width / 2), 12 + round(abs(left[1] - left[0]) * width * (y1 - y0) / height / 2)
    inside = rest[y0 + inset[0]:y1 - inset[0], x0 + inset[1]:x1 - inset[1]]
    for rows in (slice(0, 20), slice(-20, None)):  # round corners
        for columns in (slice(0, 20), slice(-20, None)):
            inside[rows, columns] = False
    if not inside.size:
        return True
    marks = [(r - x + 1) * (b - y + 1) for x, y, r, b in _areas(inside) if max(r - x, b - y) >= 6]
    return len(marks) <= 3 and sum(marks) < .004 * inside.size


def _straight(scan, lines, figures, tables):
    """Only a continuous rectangle with no inner rule, crossed line, picture, table or interleaved column. Of each: its rows of text,
    their alignment, and the rows that are its own rules read as letters."""
    import numpy as np
    from PIL import Image

    from ._figures import _areas

    if not scan or not any(line.kind in ('text', 'verse') and line.box for line in lines):
        return []
    try:
        with Image.open(scan) as image:
            gray = image.convert('L')
            gray.thumbnail((800, 1200))
    except (OSError, ValueError, Image.DecompressionBombError):
        return []
    gray = np.asarray(gray)
    ink = gray < 165
    h, w = gray.shape
    obstacles = [table.box for table in tables] + [(b.x[0], b.y, b.x[1], b.end) for b in figures]
    found = []
    for x, y, r, b in _areas(ink):
        if not (max(20, .2 * w) < r - x < .95 * w and max(20, .03 * h) < b - y < .5 * h):
            continue
        area = ink[y:b + 1, x:r + 1]
        if any(side[:3].mean(axis=1).max() < .97 for side in (area, area[::-1], area.T, area.T[::-1])):
            continue
        inner = area[5:-5, 5:-5]
        if any(inner.mean(axis=axis).max() > .7 for axis in (0, 1)):
            continue
        left, top, right, bottom = x / w, y / h, (r + 1) / w, (b + 1) / h

        def overlaps(box):
            return box and box[0] < right and box[2] > left and box[1] < bottom and box[3] > top

        if any(map(overlaps, obstacles)):
            continue
        rules = _rules_alone(gray, (x, y, r, b), lines)
        rows = [i for i, line in enumerate(lines) if overlaps(line.box) and i not in rules]
        if not rows or set(range(rows[0], rows[-1] + 1)) - rules != set(rows):
            continue
        kinds = {lines[i].kind for i in rows}
        if not kinds <= {'text', 'verse'}:
            continue
        boxes = [lines[i].box for i in rows]
        if not all(left < a < c < right and top < t < d < bottom for a, t, c, d in boxes):
            continue
        if any(a[3] > b[1] for a, b in zip(boxes, boxes[1:])):
            continue
        if alignment := _alignment(boxes, left, right):
            # A short centred notice can be read as verse. Never reflow verse into a paragraph.
            if alignment == 'center' or 'verse' not in kinds:
                found.append((rows, alignment, sorted(rules)))
    return found
