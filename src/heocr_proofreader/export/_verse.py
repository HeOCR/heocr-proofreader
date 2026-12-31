"""Turn the draft's verse segments into printed rows for Word."""
from dataclasses import replace
from itertools import groupby
import re
from statistics import median

from heocr_proofreader.layout_stanzas import poem_groups
from heocr_proofreader.model import TextLine


_MARKER = re.compile(r"(?:\d{1,3}|[א-ת])[.׳״'):]?|[א-ת]{1,2}[׳״][א-ת][.:)]?|\((?:\d{1,3}|[א-ת])\)")
_GUTTER = .045  # fraction of the scanned page width
_SAME_PLACE = .04


def _same_row(a: TextLine, b: TextLine, *, gap: float = .015) -> bool:
    if not a.box or not b.box:
        return False
    ax, ay, ar, ab = a.box
    bx, by, br, bb = b.box
    overlap = min(ab, bb) - max(ay, by)
    return (overlap >= .5 * min(ab - ay, bb - by)
            and max(ax - br, bx - ar) >= gap)


def _small_inside(parent: TextLine, line: TextLine) -> bool:
    if not parent.box or not line.box or parent.paragraph != line.paragraph:
        return False
    a, b = parent.box, line.box
    return (b[3] - b[1] <= .45 * (a[3] - a[1])
            and a[0] <= b[0] < b[2] <= a[2] and a[1] <= b[1] < b[3] <= a[3])


def _split_at(line: TextLine) -> int | None:
    tokens = [token for token in line.tokens if token.text.strip()]
    # A stray dot, numeral or border fragment beyond the text is not a half.
    words = [i for i, token in enumerate(tokens) if any(ch.isalpha() for ch in token.text)]
    if len(words) < 2:
        return None
    gaps = [(right.box[0] - left.box[2], i)
            for i, (right, left) in enumerate(zip(tokens, tokens[1:]), 1)
            if words[0] < i <= words[-1] and right.box and left.box]
    if not gaps:
        return None
    gap, index = max(gaps)
    spaces = [size for size, i in gaps if i != index and size > 0]
    typical = median(spaces) if spaces else 0
    # A gutter is also visibly wider than the type beside it.
    height = max(box[3] - box[1] for box in (tokens[index - 1].box, tokens[index].box))
    return index if gap >= max(_GUTTER, 3 * typical, 1.5 * height) else None


def _gaps(line: TextLine) -> list[tuple[int, float, bool]]:
    """Every place where a row can part into halves: its word, its middle, and whether the row itself shows a gap there. A reader
    can give the white between two words to both of them, so that no gap is left: then both are too wide for their letters."""
    tokens = [token for token in line.tokens if token.text.strip()]
    if len(tokens) < 3 or not all(token.box for token in tokens) or any(a.box[2] < b.box[2] for a, b in zip(tokens, tokens[1:])):
        return []

    def letters(token):
        return max(1, sum(ch.isalnum() for ch in token.text))

    def broad(token):
        return (token.box[2] - token.box[0]) / letters(token)

    width, found = line.box[2] - line.box[0], []
    for i, (right, left) in enumerate(zip(tokens, tokens[1:]), 1):
        others = [broad(token) for token in tokens if token is not right and token is not left and token.exact]
        clear = right.box[0] - left.box[2] >= .6 * (line.box[3] - line.box[1])  # the reader measured the white on the scan
        if not clear and right.exact and left.exact and len(others) >= 2:
            usual = median(others)
            extra = right.box[2] - left.box[0] - usual * (letters(right) + letters(left))
            both = sorted((broad(right), broad(left)))
            clear = both[0] >= 1.05 * usual and both[1] >= 1.3 * usual and extra >= .04 * width
        found.append((i, (right.box[0] + left.box[2]) / 2, clear))
    return found


def _halves(rows: list[TextLine]) -> dict[str, int]:
    """The halves of a poem whose rows part at one place: most rows with measured words show the gap there, and the others follow."""
    if len(rows) < 3 or not all(row.box for row in rows):
        return {}
    left, right = min(row.box[0] for row in rows), max(row.box[2] for row in rows)
    gaps = {row.id: [gap for gap in _gaps(row) if .4 < (gap[1] - left) / (right - left) < .6] for row in rows}
    measured = sum(sum(token.exact for token in row.tokens) >= 4 for row in rows)
    clear = [(ident, middle) for ident, own in gaps.items() for _, middle, shown in own if shown]
    if not clear:
        return {}

    def close(at):
        return {ident for ident, middle in clear if abs(middle - at) <= _SAME_PLACE}

    best = max((middle for _, middle in clear), key=lambda at: len(close(at)))
    if len(close(best)) < max(3, .6 * measured):
        return {}
    at = median(middle for _, middle in clear if abs(middle - best) <= _SAME_PLACE)
    out = {}
    for ident, own in gaps.items():
        near = sorted((gap for gap in own if abs(gap[1] - at) <= _SAME_PLACE), key=lambda gap: (not gap[2], abs(gap[1] - at)))
        if near and (near[0][2] or len(near) == 1 or abs(near[1][1] - at) - abs(near[0][1] - at) >= .01):
            out[ident] = near[0][0]
    return out


def _even_gaps(rows: list[TextLine]) -> dict[str, int]:
    """The halves of a poem whose left halves begin where the right ones end: nearly every row has one gap that is much wider than
    its others, and in all of them it is as wide."""
    widest = {}
    for row in rows:
        gaps = sorted(((right.box[0] - left.box[2], i) for i, (right, left) in enumerate(zip(tokens, tokens[1:]), 1)), reverse=True) if (
            row.box and len(tokens := [token for token in row.tokens if token.text.strip()]) >= 3 and all(token.box for token in tokens)) else []
        if gaps and gaps[0][0] >= .6 * (row.box[3] - row.box[1]) and gaps[0][0] >= 1.8 * gaps[1][0]:
            widest[row.id] = gaps[0]
    if len(widest) < 4:
        return {}
    usual = median(gap for gap, _ in widest.values())
    even = {ident: index for ident, (gap, index) in widest.items() if abs(gap - usual) <= .01}
    return even if len(even) >= max(4, .8 * len(rows)) else {}


def _marker(line: TextLine, following: TextLine | None) -> bool:
    value = line.text.strip()
    beside_verse = (following and following.kind == 'verse' and line.box and following.box
                    and line.box[0] >= following.box[2] - .004 and _same_row(line, following, gap=-.004))
    if not (_MARKER.fullmatch(value) or beside_verse and re.fullmatch(r'[א-ת]{2,3}\.', value)):
        return False
    if line.kind == 'verse':
        return True
    if (line.kind not in ('text', 'heading') or line.by == 'user'
            or not line.box or not following or following.kind != 'verse' or not following.box
            or _MARKER.fullmatch(following.text.strip())):
        return False
    left, top, right, bottom = line.box
    return right - left < .075 and (0 <= following.box[1] - top <= 3 * (bottom - top)
                                    or beside_verse)


def printed_rows(lines: list[TextLine]) -> tuple[list[TextLine], dict[str, int], set[str]]:
    """Preserve each verse row, including labels and the gap between halves."""
    stanzas = {id(line): -i for i, group in enumerate(poem_groups(lines), 1) for line in group}
    lines = [replace(line, kind='verse', paragraph=stanzas[id(line)])
             if id(line) in stanzas and line.by != 'user' and line.starts is None else line for line in lines]
    rows = []
    splits = {}
    markers = set()
    marker_pending = False
    for i, line in enumerate(lines):
        following = lines[i + 1] if i + 1 < len(lines) else None
        if _marker(line, following):
            markers.update(token.id for token in line.tokens)
            if following and following.kind == 'verse':
                line = replace(line, kind='verse', paragraph=following.paragraph,
                               starts=line.starts if line.starts is not None else True)
                marker_pending = True
            rows.append(line)
            continue
        if marker_pending:
            line = replace(line, starts=None)
            marker_pending = False
        if line.kind == 'verse':
            previous = rows[-1] if rows else None
            after_label = previous and all(token.id in markers for token in previous.tokens)
            contained = previous and _small_inside(previous, line)
            if (previous and previous.kind == 'verse' and line.starts is not True
                    and (contained or previous.id not in splits
                         and _same_row(previous, line, gap=-.004 if after_label else .015))):
                a, b = previous.box, line.box
                tokens = previous.tokens + line.tokens
                rows[-1] = replace(previous, tokens=tokens,
                                   box=(min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])))
                count = sum(bool(token.text.strip()) for token in previous.tokens)
                if not contained and not after_label:
                    splits[previous.id] = count
                elif after_label and (index := _split_at(line)) is not None:
                    splits[previous.id] = count + index
                continue
            if (index := _split_at(line)) is not None:
                splits[line.id] = index
        rows.append(line)
    # From HeOCR_Join, a script that a volunteer proofreader (GitHub: ehud-s) wrote and shared in issue 291: the rows of a poem
    # tell together where its halves part, when the words' boxes leave no gap. The code is new.
    for verse, own in groupby(rows, key=lambda row: row.kind == 'verse' and not all(token.id in markers for token in row.tokens)):
        own = list(own)
        if verse and not any(row.id in splits for row in own):
            splits.update(_halves(own))
        if verse:
            splits.update({ident: index for ident, index in _even_gaps(own).items() if ident not in splits})
    return rows, splits, markers


def stanza_breaks(lines):
    """Extra stanza openings within a measured run of verse. Do not split a row or undo an explicit join."""
    result = set()
    for verse, group in groupby(lines, key=lambda line: line.kind == 'verse' and bool(line.box)):
        if not verse:
            continue
        rows = list(group)
        heights = [row.box[3] - row.box[1] for row in rows]
        gaps = [b.box[1] - a.box[1] for a, b in zip(rows, rows[1:])]
        if len(gaps) < 3 or min(gaps) <= 0:
            continue
        pitch, height = median(gaps), median(heights)
        if not height > 0 or sum(.8 * pitch <= gap <= 1.2 * pitch for gap in gaps) < 3:
            continue
        for a, b, gap in zip(rows, rows[1:], gaps):
            if (b.starts is None and a.paragraph == b.paragraph and 1.65 * pitch <= gap <= 3 * pitch
                    and b.box[1] - a.box[3] >= height and abs(a.box[2] - b.box[2]) < .06):
                result.add(b.id)
    return result
