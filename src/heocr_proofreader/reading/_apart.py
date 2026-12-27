"""Rows that were read straight across a picture, or across the white between two columns, are parted.

heocr can join what stands at the two sides of a photograph, or in two columns, to one long row. Everything after it then goes wrong:
the order of the page, its paragraphs, and the captions. So this comes first, before missed print is looked for.
"""
from __future__ import annotations

from copy import copy
from difflib import SequenceMatcher
from statistics import median

from PIL import Image, ImageFilter

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._coverage import _components
from heocr_proofreader.reading._flow import column_cut, prose_columns
from heocr_proofreader.reading._type import hue, other_colour

_WIDTH = 400  # pictures are looked for at this width


def pictures(image):
    """Where the page has photographs and other dark areas: a small map of it, True inside them. Print has white between its
    strokes and its rows, so nothing of it stays when only what is dark all around is kept."""
    import numpy as np

    with image.convert('L') as gray, gray.resize((_WIDTH, max(1, round(gray.height * _WIDTH / gray.width))), Image.Resampling.BOX) as small:
        page = np.asarray(small, dtype=np.int16)
        paper = np.percentile(page, 90)
        with Image.fromarray(np.uint8(page < min(205, paper - 35)) * 255) as dark, dark.filter(ImageFilter.MedianFilter(3)) as clean, \
                clean.filter(ImageFilter.MinFilter(9)) as core, core.filter(ImageFilter.MaxFilter(11)) as whole:
            marked = np.asarray(whole) > 0
        if marked.any():
            marked = _without_shadow(marked, small, min(205, paper - 35))
    height, width = marked.shape
    found = np.zeros_like(marked)
    from heocr_proofreader.export._figures import _areas, _grown  # noqa: PLC0415  (the export looks for pictures in its own way)

    joined = _grown(marked)
    for left, top, right, bottom in _areas(joined):
        w, h = right - left - 8, bottom - top - 8
        if w < .10 * width or h < .06 * height or w > .95 * width and h > .95 * height:
            continue
        part = marked[top:bottom + 1, left:right + 1]
        for y in np.flatnonzero(part.any(axis=1)):  # the light places inside a photograph belong to it
            at = np.flatnonzero(part[y])
            found[top + y, left + at[0]:left + at[-1] + 1] = True
    return found


def _without_shadow(marked, small, light):
    """A photo of a page can have a shadow on it as dark as a picture. A picture has an edge; into a shadow the paper darkens little by
    little. So what can be reached from the light paper without a step is paper too."""
    import numpy as np

    def spread(seen, within):
        while True:
            more = seen.copy()
            more[1:] |= seen[:-1]
            more[:-1] |= seen[1:]
            more[:, 1:] |= seen[:, :-1]
            more[:, :-1] |= seen[:, 1:]
            more &= within
            if (more == seen).all():
                return seen
            seen = more

    with small.filter(ImageFilter.MaxFilter(9)) as clear, clear.filter(ImageFilter.BoxBlur(1)) as ground, \
            ground.filter(ImageFilter.MaxFilter(3)) as high, ground.filter(ImageFilter.MinFilter(3)) as low:  # the paper without its print
        paper = np.asarray(ground, dtype=np.int16) >= light
        even = np.asarray(high, dtype=np.int16) - np.asarray(low, dtype=np.int16) <= 9
    sheet, rest = np.zeros_like(marked), paper & even
    while rest.sum() > sheet.sum():  # the largest light place: a light place inside a picture is no way into it
        seed = np.zeros_like(rest)
        seed.flat[np.flatnonzero(rest)[0]] = True
        place = spread(seed, paper & even)
        sheet, rest = max(sheet, place, key=np.sum), rest & ~place
    left = marked & ~spread(sheet, even)
    with Image.fromarray(np.uint8(left) * 255) as core, core.filter(ImageFilter.MaxFilter(11)) as whole:
        return marked & (np.asarray(whole) > 0)  # white goes a little way into every edge


def without_pictures(image, found):
    """The page with its pictures covered: no missed print is looked for in them."""
    if not found.any():
        return image
    with Image.fromarray(found.astype('uint8') * 255) as small, small.resize(image.size, Image.Resampling.NEAREST) as mask:
        page = image.convert('RGB')
        page.paste((255, 255, 255), (0, 0), mask)
    return page


def _print_in(gray, box, art, normal):
    """The marks of print in a row, as (left, top, right, bottom) in pixels, and the spans of its pictures. The box can be a little
    too short, so the row is followed as far as its marks go on."""
    import numpy as np

    width, height = gray.size
    middle = (box[1] + box[3]) / 2 * height
    size = normal * height
    top, bottom = max(0, round(middle - 1.8 * size)), min(height, round(middle + 1.8 * size))
    start, end = box[0] * width, box[2] * width
    left, right = max(0, round(start - 4 * size)), min(width, round(end + 4 * size))
    if right - left < 4 or bottom - top < 4:
        return [], []
    rows = art[int(max(0, middle - .3 * size) / height * art.shape[0]):int((middle + .3 * size) / height * art.shape[0]) + 1]
    inside = rows.mean(axis=0) >= .5 if len(rows) else np.zeros(art.shape[1], bool)
    marks = []
    own_height = (box[3] - box[1]) * height
    tallest = 1.15 * own_height if own_height > 1.6 * size else 1.9 * size  # a row of large type has tall letters
    with gray.crop((left, top, right, bottom)) as crop:
        for (a, b, c, d), ink in _components(crop):
            a, b, c, d = a + left, b + top, c + left, d + top
            if d - b > tallest or ink < 3 or c - a > 6 * size:
                continue  # the lines of a drawing, a rule
            if inside[min(len(inside) - 1, int((a + c) / 2 / width * len(inside)))]:
                continue
            if abs((b + d) / 2 - middle) <= .75 * size:
                marks.append((a, b, c, d))
    marks.sort()
    own = [mark for mark in marks if mark[2] >= start - 2 and mark[0] <= end + 2]
    for mark in reversed(marks):
        if own and mark[2] < own[0][0] and own[0][0] - mark[2] < .5 * size:
            own.insert(0, mark)
    for mark in marks:
        if own and mark[0] > max(each[2] for each in own[-6:]) and mark[0] - max(each[2] for each in own[-6:]) < .5 * size:
            own.append(mark)
    edges = np.flatnonzero(np.diff(inside, prepend=False, append=False))
    spans = [(a / len(inside) * width, b / len(inside) * width) for a, b in zip(edges[::2], edges[1::2])]
    return own, [(max(a, start), min(b, end)) for a, b in spans if min(b, end) - max(a, start) > 0]


def _gaps(marks, least):
    """Where a row has white, or no print, for longer than ``least``: (left, right) in pixels."""
    found, end = [], None
    for a, _, c, _ in marks:
        if end is not None and a - end > least:
            found.append((end, a))
        end = c if end is None else max(end, c)
    return found


def _part_box(marks, left, right, gray, size):
    own = [mark for mark in marks if left <= (mark[0] + mark[2]) / 2 <= right]
    tall = [mark for mark in own if mark[3] - mark[1] >= .3 * size]
    if not tall or sum(mark[3] - mark[1] >= .4 * size for mark in own) < 2:
        return None
    middle = median((mark[1] + mark[3]) / 2 for mark in tall)
    own = [mark for mark in own if abs((mark[1] + mark[3]) / 2 - middle) <= .75 * size]
    width, height = gray.size
    return (min(mark[0] for mark in own) / width, min(mark[1] for mark in own) / height,
            max(mark[2] for mark in own) / width, max(mark[3] for mark in own) / height)


def _letters(text):
    return sum(char.isalnum() for char in text)


def _words(text):
    return [Word(word) for word in text.split()]


def _sides(art, middle, size, gray):
    """The left and the right edges, in pixels, of the pictures that end right over a row or begin right under it."""
    import numpy as np

    width, height = gray.size
    found = []
    for y in (middle - 1.6 * size, middle + 1.6 * size):
        row = art[min(art.shape[0] - 1, max(0, int(y / height * art.shape[0])))]
        edges = np.flatnonzero(np.diff(row, prepend=False, append=False)) / len(row) * width
        found += [edge for a, b in zip(edges[::2], edges[1::2]) if b - a > 6 * size for edge in (a, b)]
    return found


def _two_colours(page, marks, gap) -> bool:
    """The print at the two sides of a gap has not the same colour, as in a caption and the text beside it."""
    import numpy as np

    sides = [mark for mark in marks if mark[2] <= gap[0] + 1], [mark for mark in marks if mark[0] >= gap[1] - 1]
    if min(map(len, sides)) < 4:
        return False
    return other_colour(*(hue(np.concatenate([page[b:d, a:c].reshape(-1, 3) for a, b, c, d in side])) for side in sides))


def part_rows(lines, image, art, read, loose=()):
    """The lines, with the rows parted that hold two or three rows beside each other. ``read`` reads crops of the page. ``loose``: the
    ids of rows that heocr gave in two cells."""
    import numpy as np

    placed = [line for line in lines if line.box and line.words]
    if len(placed) < 5:
        return lines
    normal = median(line.box[3] - line.box[1] for line in placed)
    others = [line for line in placed if id(line) not in loose]
    with image.convert('L') as gray:
        width, height = gray.size
        size = normal * height
        if size < 6:
            return lines
        page = np.asarray(image.convert('RGB'), dtype=np.float32)
        rows, sure, white = {}, {}, {}
        for line in placed:
            if line.box[2] - line.box[0] < .15 or line.box[3] - line.box[1] > 3 * normal:
                continue
            marks, spans = _print_in(gray, line.box, art, normal)
            if marks:
                rows[id(line)] = line, marks, spans, _gaps(marks, 1.25 * size)

        def supported(line, gap):
            """The same white runs on in the rows near this one, or over and under a quotation in large type: a strip between columns,
            not a wide space."""
            near = [(max(gap[0], other[0]), min(gap[1], other[1])) for key, (row, _, _, gaps) in rows.items() if key != id(line)
                    and abs(row.box[1] - line.box[1]) < 14 * normal for other in gaps]
            return sum(b - a > .8 * size for a, b in near) >= 3

        def label(line, gap):
            """The rows near this one all begin at the left side of the gap, and none where this one begins: a drawing's label stands
            in front of the row. The number of an item, or the name of a speaker, stands under others like it."""
            near = [row.box[2] * width for row in placed if row is not line and abs(row.box[1] - line.box[1]) < 7 * normal]
            return (sum(abs(right - gap[0]) < .5 * size for right in near) >= 5
                    and not any(abs(row.box[2] - line.box[2]) * width < size for row in placed if row is not line))

        cut = column_cut([copy(line) for line in others]) if loose else None
        for key, (line, marks, spans, gaps) in rows.items():
            over = [gap for gap in gaps if any(min(gap[1], b) - max(gap[0], a) > min(3 * size, .5 * (gap[1] - gap[0])) for a, b in spans)]
            strips = [gap for gap in gaps if gap not in over and supported(line, gap)]
            first, last = marks[0][0], max(mark[2] for mark in marks)
            if not over and any(b - a > 3 * size and (b < first + size or a > last - size) for a, b in spans):
                over = [(-1, first)] if spans[0][1] < first + size else [(last, width + 1)]  # the row runs into a picture
            if over:
                sure[key] = over + strips
            elif key in loose and gaps and cut is not None and gaps[0][0] < cut * width < gaps[-1][1]:
                sure[key] = [(gaps[0][0], gaps[-1][1])]  # what stands between the first run of print and the last belongs to a drawing
            elif strips:
                white[key] = strips
            else:
                # A caption right under a picture or beside it, and in the same row the text of the column.
                sides = _sides(art, (line.box[1] + line.box[3]) / 2 * height, size, gray)
                if beside := [gap for gap in _gaps(marks, .7 * size) if _two_colours(page, marks, gap)
                              or art.any() and label(line, gap) or any(gap[0] - .6 * size < side < gap[1] + .6 * size for side in sides)]:
                    sure[key] = beside
        if not sure and not white:
            return lines

        def printed(line, good):
            """Words of a row that stand on a dark ground that looks like a picture, as in a shaded cell: a second reading of that place
            finds the same ones. What was read out of a photograph is not found again."""
            _, marks, spans, _ = rows[id(line)]
            left, top, right, bottom = line.box
            if sum(map(_letters, (part.text for part in good))) > _letters(line.text) - 5:
                return []
            boxes = [(max(left, a / width), top, min(right, b / width), bottom) for a, b in spans if b - a > 3 * size]
            return [Line(_words(text), box=box) for box, text in zip(boxes, read(gray, boxes) if boxes else ())
                    if _letters(text) >= 5 and sum(block.size for block in SequenceMatcher(
                        None, text, line.text, autojunk=False).get_matching_blocks() if block.size > 2) >= .8 * len(text)]

        def parted(chosen):
            """The lines after the rows in ``chosen`` have been parted at their gaps. The words are read from the scan."""
            pieces, crops = {}, []
            for key, gaps in chosen.items():
                line, marks, _, _ = rows[key]
                gaps = sorted(gaps)
                spans = zip([-1, *(b - 1 for _, b in gaps)], [*(a + 1 for a, _ in gaps), width + 1])
                boxes = [box for a, b in spans if b > a and (box := _part_box(marks, a, b, gray, size))][::-1]
                if len(boxes) >= 2 or boxes and any(a < 0 or b > width for a, b in gaps):
                    pieces[key] = len(crops), boxes
                    crops += boxes
            answers = read(gray, crops) if crops else []
            if len(answers) != len(crops):
                return lines
            out = []
            for line in lines:
                if id(line) not in pieces:
                    out.append(line)
                    continue
                at, boxes = pieces[id(line)]
                own = list(zip(boxes, answers[at:at + len(boxes)]))
                good = [Line(_words(text), box=box) for box, text in own if any(char.isalnum() for char in text)]
                same = SequenceMatcher(None, ' '.join(text for _, text in own), line.text, autojunk=False).ratio()
                # What was read inside a picture is no print, so the row can lose words there.
                if good and rows[id(line)][2]:
                    good = sorted([*good, *printed(line, good)], key=lambda part: -part.box[2])
                out += good if good and (rows[id(line)][2] or len(good) == len(own) and same >= .5) else [line]
            return out

        # Verse in two halves, a list and a table have a white strip too. Only columns of prose are parted there.
        result = parted({**sure, **white}) if white else parted(sure)
        if white and not prose_columns([copy(line) for line in result if line.box and line.words]):
            result = parted(sure) if sure else lines
        return result


def _joined_titles(lines):
    """A row of large type that was read in two pieces is one row."""
    placed = [line for line in lines if line.box and line.words]
    normal = median(line.box[3] - line.box[1] for line in placed) if placed else 0
    large = sorted((line for line in placed if line.box[3] - line.box[1] > 1.5 * normal), key=lambda line: -line.box[2])
    gone = set()
    for i, right in enumerate(large):
        for left in large[i + 1:]:
            a, b = right.box, left.box
            tall = b[3] - b[1]
            if (id(right) not in gone and id(left) not in gone and abs(a[1] + a[3] - b[1] - b[3]) < .4 * tall
                    and .75 < (a[3] - a[1]) / tall < 1.33 and -.1 * tall < a[0] - b[2] < .8 * tall):
                left.words = [*right.words, *left.words]
                left.box = b[0], min(a[1], b[1]), a[2], max(a[3], b[3])
                gone.add(id(right))
    return [line for line in lines if id(line) not in gone]


def _without_edges(lines):
    """The feet of large letters, or their heads, can be read as a small row of its own. No print stands inside a row of large type."""
    placed = [line for line in lines if line.box and line.words]
    if len(placed) < 6:
        return lines
    normal = median(line.box[3] - line.box[1] for line in placed)
    letter = median((line.box[2] - line.box[0]) / max(1, len(line.text)) for line in placed)
    large = [line for line in placed if 1.6 * normal < line.box[3] - line.box[1] < 5 * normal and len(line.words) > 1
             and (line.box[2] - line.box[0]) / len(line.text) > 1.25 * letter]  # not a box round several rows

    def inside(line):
        left, top, right, bottom = line.box
        return any(bottom - top < .65 * (row.box[3] - row.box[1]) and left >= row.box[0] - .5 * normal and right <= row.box[2] + .5 * normal
                   and min(bottom, row.box[3]) - max(top, row.box[1]) > .9 * (bottom - top) for row in large)

    return [line for line in lines if not (line.box and line.words and inside(line))]


def over_each_other(lines, image, read):
    """A printed row that was read as two rows whose boxes touch or cover a part of each other: its words are there twice or cut in two. It
    is read again as one."""
    lines = _without_edges(lines)
    placed = [line for line in lines if line.box and line.words]
    normal = median(line.box[3] - line.box[1] for line in placed) if placed else 0
    pairs, used = [], set()
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            (left, top, right, bottom), (c, d, e, f) = a.box, b.box
            tall, other = bottom - top, f - d
            over = min(right, e) - max(left, c)
            if (over > -.25 * tall * image.height / image.width and max(tall, other) < 1.6 * normal
                    and .7 < tall / other < 1.43 and abs(top + bottom - d - f) < .5 * min(tall, other) and not {id(a), id(b)} & used):
                used |= {id(a), id(b)}
                pairs.append((a, b, (min(left, c), min(top, d), max(right, e), max(bottom, f)), max(0, over) / min(right - left, e - c)))
    if not pairs:
        return lines
    with image.convert('L') as gray:
        answers = read(gray, [box for _, _, box, _ in pairs])
    gone = set()
    for (a, b, box, over), text in zip(pairs, answers):
        letters = [sum(char.isalnum() for char in line.text) for line in (a, b)]
        if sum(char.isalnum() for char in text) >= max(.85 * (sum(letters) - min(1, over) * min(letters)), .85 * max(letters)):
            a.words, a.box = _words(text), box
            gone.add(id(b))
    return [line for line in lines if id(line) not in gone]


def _in_place(lines, old):
    """The lines that are not among the ``old`` ones each go after the row over them, in their own column."""
    known = {id(line) for line in old}
    out = [line for line in lines if id(line) in known]

    def under(a, b):
        """Whether ``b`` stands under ``a``."""
        return (b.box[1] + b.box[3] > a.box[1] + a.box[3]
                and min(a.box[2], b.box[2]) - max(a.box[0], b.box[0]) > .5 * min(a.box[2] - a.box[0], b.box[2] - b.box[0]))

    for line in sorted((line for line in lines if id(line) not in known), key=lambda line: line.box[1]):
        above = [(other.box[1], i + 1) for i, other in enumerate(out) if other.box and under(other, line)]
        below = [(other.box[1], i) for i, other in enumerate(out) if other.box and under(line, other)]
        out.insert(max(above)[1] if above else min(below)[1] if below else len(out), line)
    return out


def part_page(lines, tables, image, art, read):
    """The lines and the tables of the page, with the rows parted. heocr takes the text at the two sides of a picture for a table of two
    columns. One without rules on the scan, most of whose rows can be parted, is no table: its rows go among the lines."""
    lines = over_each_other(lines, image, read)
    loose = [rows for rows in tables if not rows.ruled and rows.table.cols == 2]
    while True:
        more = [line for rows in loose for line in rows.lines]
        result = part_rows([*lines, *more], image, art, read, {id(line) for line in more})
        whole = {id(line) for line in result}
        text = [rows for rows in loose if 2 * sum(id(line) in whole for line in rows.lines) < len(rows.lines)]
        if len(text) == len(loose):
            return _joined_titles(_in_place(result, lines)), [rows for rows in tables if not any(rows is other for other in text)]
        loose = text
