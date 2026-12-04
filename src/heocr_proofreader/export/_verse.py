"""Turn the draft's verse segments into printed rows for Word."""
from dataclasses import replace
import re
from statistics import median

from heocr_proofreader.layout_stanzas import poem_groups
from heocr_proofreader.model import TextLine


_MARKER = re.compile(r"(?:\d{1,3}|[א-ת])[.׳״'):]?|[א-ת]{1,2}[׳״][א-ת][.:)]?|\((?:\d{1,3}|[א-ת])\)")
_GUTTER = .045  # fraction of the scanned page width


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
    return rows, splits, markers
