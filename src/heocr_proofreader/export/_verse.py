"""Turn the draft's verse segments into printed rows for Word."""
from dataclasses import replace
import re
from statistics import median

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
            or not line.box or not following or following.kind != 'verse' or not following.box):
        return False
    left, top, right, bottom = line.box
    return right - left < .075 and (0 <= following.box[1] - top <= 3 * (bottom - top)
                                    or beside_verse)


def printed_rows(lines: list[TextLine]) -> tuple[list[TextLine], dict[str, int], set[str]]:
    """Preserve each verse row, including labels and the gap between halves."""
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
            if (previous and previous.kind == 'verse' and previous.id not in splits
                    and line.starts is not True and _same_row(previous, line, gap=-.004 if after_label else .015)):
                right, left = sorted((previous, line), key=lambda part: part.box[2], reverse=True)
                tokens = right.tokens + left.tokens
                lx, ly, _, lb = left.box
                _, ry, rx, rb = right.box
                rows[-1] = replace(previous, tokens=tokens, box=(lx, min(ly, ry), rx, max(lb, rb)))
                right_count = sum(bool(token.text.strip()) for token in right.tokens)
                if not all(token.id in markers for token in right.tokens):
                    splits[previous.id] = right_count
                elif (index := _split_at(left)) is not None:
                    splits[previous.id] = right_count + index
                continue
            if (index := _split_at(line)) is not None:
                splits[line.id] = index
        rows.append(line)
    return rows, splits, markers
