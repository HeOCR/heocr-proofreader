"""Three or more columns beside each other, each with a title of its own over it, as on the contents page of a magazine."""

from statistics import median

LEAST = 6  # rows under a title
TITLED = 'titled'


def _spans(lines):
    """The columns as (left, right), from the left: where rows stand under each other, with white between."""
    spans = []
    for left, _, right, _ in sorted(line.box for line in lines):
        if spans and left < spans[-1][1] - .004:
            spans[-1][1] = max(spans[-1][1], right)
        else:
            spans.append([left, right])
    return spans


def _part(own):
    """The title of a column and the rows under it: the rows over the first white, set in larger type or alone."""
    own = sorted(own, key=lambda line: line.box[1] + line.box[3])
    pitch = median(b.box[1] - a.box[1] for a, b in zip(own, own[1:]))
    for at in range(1, min(6, len(own) - LEAST) + 1):
        if own[at].box[1] - own[at - 1].box[3] > .5 * pitch or own[at].box[1] - own[at - 1].box[1] > 1.5 * pitch:
            return own[:at], own[at:]
    return None


def titled_columns(lines):
    """The columns from right to left, each as (title, rows), or None. Every sign has to agree: a table, a list of words or a poem in
    halves has no title over each column that begins and ends at the height of the others, or no full rows under it."""
    rows = [line for line in lines if line.box and line.words]
    if len(rows) < 3 * (LEAST + 1):
        return None
    height = median(line.box[3] - line.box[1] for line in rows)
    spans = _spans([line for line in rows if line.box[2] - line.box[0] <= .32])
    columns = [[line for line in rows if left <= (line.box[0] + line.box[2]) / 2 <= right and line.box[2] - line.box[0] <= .32]
               for left, right in spans]
    columns = [own for own in columns if len(own) > LEAST]
    if not 3 <= len(columns) <= 6 or sum(map(len, columns)) < .9 * len(rows):
        return None
    parts = [_part(own) for own in columns]
    if not all(parts):
        return None
    tops, starts = [title[0].box[1] for title, _ in parts], [body[0].box[1] for _, body in parts]
    if max(tops) - min(tops) > 1.5 * height or max(starts) - min(starts) > 1.5 * height:
        return None
    for title, body in parts:
        edge = max(line.box[2] for line in body)
        prose = [line for line in body if len(line.words) >= 3]
        if (len(prose) < .6 * len(body) or sum(abs(line.box[2] - edge) < .02 for line in body) < .7 * len(body)
                or any(len(line.words) > 5 for line in title)
                or any(line.text.rstrip().endswith((',', ';')) for line in title)):
            return None
    first = min(line.box[1] for title, _ in parts for line in title)
    if any(line.box[1] > first and line.box[2] - line.box[0] > .32 for line in rows):
        return None  # a row over the columns
    return parts[::-1]


def order_titled(lines, columns):
    """Put such a page in order: a column's title, its rows, then the next column. The titles are headings. True when it was one."""
    if not (parts := titled_columns(lines)):
        return False
    result, known = [], set()
    for number, (title, body) in enumerate(parts):
        for line in title:
            line.kind = 'heading'
        for line in body:
            line.kind, line.note = 'text', None  # also the number at its foot: the page where the piece begins, not this page's
        own = [*title, *body]
        columns.update((id(line), (TITLED, number)) for line in own)
        known.update(map(id, own))
        result += own
    first = min(line.box[1] for title, _ in parts for line in title)
    over = [line for line in lines if id(line) not in known and (not line.box or line.box[1] < first)]
    after = [line for line in lines if id(line) not in known and not any(line is other for other in over)]
    lines[:] = [*over, *result, *after]
    return True


def _opening(lines, columns):
    """The first three rows under each title."""
    for at, line in enumerate(lines[:-1]):
        place = columns.get(id(line))
        if line.kind == 'heading' and place and place[0] == TITLED and lines[at + 1].kind == 'text':
            yield [row for row in lines[at + 1:at + 4] if columns.get(id(row)) == place and row.kind == 'text']


def first_rows(lines, columns):
    """The first row under each title."""
    return [rows[0] for rows in _opening(lines, columns)]


def second_rows(lines, columns):
    """The second and the third row under each title: they go on from the first one."""
    return {id(line) for rows in _opening(lines, columns) for line in rows[1:]}
