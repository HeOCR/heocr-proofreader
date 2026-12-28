"""The foot of a magazine's page: the page's number at the outer edge, the name of the piece at the other, and often a small block of
two rows (the issue, the season) outside the text, over the number. The readers join these parts to each other and to the last row of text."""
import re
from statistics import median, quantiles

from heocr_proofreader.model import Line, Word

_NUMBER = re.compile(r'[0-9]{1,4}')


def _runs(gray, box, blank):
    """Where ink stands along the row, from right to left: pieces with more than ``blank`` pixels of white between them."""
    left, top, right, bottom = box
    width, height = gray.size
    with gray.crop((round(left * width), round(top * height), round(right * width), round(bottom * height))) as crop, \
            crop.point([255 if value < 135 else 0 for value in range(256)], '1') as ink:
        columns = ink.getprojection()[0]
    runs = []
    for x, dark in enumerate(columns):
        if dark and runs and x - runs[-1][1] <= blank:
            runs[-1][1] = x + 1
        elif dark:
            runs.append([x, x + 1])
    return [(left + a / width, left + b / width) for a, b in reversed(runs) if b - a > 2]


def foot_row(lines, gray, normal, spacing, labelled):
    """The line of the page's number and the lines of the rest of the foot, cut from the text in ``lines``; None without such a foot.
    ``labelled`` tells whether two words are a name and its number, as in גיליון 8."""
    placed = sorted((line for line in lines if line.box and line.words), key=lambda line: line.box[1])
    while len(placed) > 6 and len(placed[-1].words) == 1 and not _NUMBER.fullmatch(placed[-1].text):
        placed.pop()  # dirt under the foot
    if len(placed) < 6:
        return None
    row = placed.pop()
    parts = [row]
    other = placed[-1]
    if (bool(_NUMBER.fullmatch(row.text)) != bool(_NUMBER.fullmatch(other.text))
            and min(row.box[3], other.box[3]) - max(row.box[1], other.box[1]) > .4 * min(row.box[3] - row.box[1], other.box[3] - other.box[1])
            and min(row.box[2], other.box[2]) < max(row.box[0], other.box[0])):
        parts = sorted((row, placed.pop()), key=lambda line: -line.box[2])  # the number and the name, read as two lines
        boxes = [line.box for line in parts]
        row = Line([word for line in parts for word in line.words],
                   box=(boxes[1][0], min(box[1] for box in boxes), boxes[0][2], max(box[3] for box in boxes)))
    left, top, right, bottom = row.box
    if right - left < .6 or not 2 <= len(row.words) <= 9:
        return None
    first = bool(_NUMBER.fullmatch(row.words[0].text))
    if first == bool(_NUMBER.fullmatch(row.words[-1].text)):
        return None
    runs = _runs(gray, row.box, .12 * gray.width)
    if len(runs) != 2:
        return None
    number, title = runs if first else runs[::-1]
    if number[1] - number[0] > .07 or title[1] - title[0] > .5:
        return None

    # The boxes of a tilted page are tall, and the rows of the whole page seem further apart than they are.
    tops = [line.box[1] for line in placed[-14:]]
    spacing = min(spacing, median(b - a for a, b in zip(tops, tops[1:])) or spacing)
    # The edge of the text on the side of the number, by the rows above the foot.
    near = [line for line in placed if line.box[1] > .4 and line.box[1] < top - 5 * spacing] or placed[:-3]
    ends = [line.box[2] if first else -line.box[0] for line in near]
    edge = quantiles(ends, n=10)[-1] if len(ends) > 1 else ends[0]
    beside, joined, text, block = [], [], [], False
    for line in placed:
        inner, outer = (line.box[0], line.box[2]) if first else (-line.box[2], -line.box[0])
        if line.box[1] < top - 4.5 * spacing or outer < edge + .02:
            text.append(line)
        elif inner > edge - .01 and outer - inner < .16:
            beside.append(line)
            block = block or len(line.words) == 2 and labelled(line.words)
        else:
            joined.append(line)
    # In a list or a table the row above is as near as the others, or ends with a number too.
    over = max((line.box[1] for line in text + joined), default=0)
    under = sum(bool(_NUMBER.fullmatch(line.words[0 if first else -1].text))
                and abs(line.box[2] - right if first else line.box[0] - left) < .03 for line in text[-4:])
    if top - over < 1.35 * spacing or under > 1:
        return None

    cuts = []
    for line in joined:
        own = line.words[:2] if first else line.words[-2:]
        pieces = _runs(gray, line.box, .8 * min(normal, spacing) * gray.height)
        if len(line.words) < 3 or len(pieces) < 2 or not labelled(own):
            continue
        a, b = pieces[0] if first else pieces[-1]
        if (a < edge - .01 if first else -b < edge - .01) or b - a > .16:
            continue
        cuts.append((line, (a, b), pieces[1:] if first else pieces[:-1]))
    if bottom <= .90 and not (block or cuts):
        return None  # white under the page on the scan: only the issue beside the text shows that this is the foot

    for line, (a, b), rest in cuts:
        _, y0, _, y1 = line.box
        beside.append(Line(line.words[:2] if first else line.words[-2:], box=(a, y0, b, y1)))
        line.words = line.words[2:] if first else line.words[:-2]
        line.box = min(p[0] for p in rest), y0, max(p[1] for p in rest), y1
    beside.sort(key=lambda line: line.box[1])
    folio = Line([row.words[0 if first else -1]], 'page_number', (number[0], top, number[1], bottom))
    name = Line([Word(word.text) for word in (row.words[1:] if first else row.words[:-1])], box=(title[0], top, title[1], bottom))
    foot = [*beside, *([folio, name] if first else [name, folio])]
    gone = {id(line) for line in (*parts, *beside)}
    lines[:] = [*(line for line in lines if id(line) not in gone), *foot]
    return folio, [*beside, name]
