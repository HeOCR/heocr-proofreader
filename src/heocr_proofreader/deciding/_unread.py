"""Place cloud text using its matched scan neighbours."""

from collections import defaultdict
from statistics import median

from heocr_proofreader.deciding._refresh import _covered
from heocr_proofreader.model import Choice, TextLine

RESERVED_KINDS = {'page_number', 'running_head'}


def covered_by_rows(box, rows):
    """A tall unread box can describe several rows another reader already read."""
    left, top, right, bottom = box
    coverage = [(max(top, y0), min(bottom, y1), y1 - y0) for x0, y0, x1, y1 in rows
                if min(right, x1) - max(left, x0) >= .8 * (right - left)
                and min(bottom, y1) > max(top, y0)]
    if len(coverage) < 2:
        return False
    max_gap = .6 * median(height for _, _, height in coverage)
    end = top
    covered = 0.0
    for start, stop, _ in sorted(coverage):
        if start - end > max_gap:
            return False
        covered += max(0, stop - max(end, start))
        end = max(end, stop)
    return bottom - end <= max_gap and covered >= .75 * (bottom - top)


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def inline_owner(box, lines):
    """Find the row for a measured fragment beside its first or last word."""
    a, b, c, d = box
    owners = []
    for line in lines:
        if line.kind not in ('text', 'verse', 'footnote') or not line.box or len(line.words) < 3:
            continue
        left, top, right, bottom = line.box
        height = bottom - top
        # Stanza labels sit in smaller type. Footnote markers may include
        # a parenthesis nearly as tall as the note itself.
        limit = .9 if line.kind == 'footnote' else .45
        if (0 <= a - right <= .55 * height and c - a <= 1.12 * height
                and d - b <= limit * height
                and min(d, bottom) - max(b, top) >= .85 * (d - b)):
            owners.append((line, True))
        elif (line.kind == 'verse' and 0 <= left - c <= .85 * height
              and c - a <= min(5 * height, .42 * (right - left))
              and .40 * height <= d - b <= 1.55 * height
              and min(d, bottom) - max(b, top) >= .76 * min(d - b, height)):
            owners.append((line, False))
    return owners[0] if len(owners) == 1 else None


def read_inline(word, pending):
    """Match an independently measured word to an inline box."""
    if not word.exact or not word.box:
        return None
    a, b, c, d = word.box
    found = []
    for box in pending:
        x, y, u, v = box
        # Exact word boxes can use the full height of their row even when
        # the mark itself is superscript. The horizontal extent must agree.
        if (min(c, u) - max(a, x) >= .65 * max(c - a, u - x)
                and min(d, v) - max(b, y) >= .8 * (v - y)):
            found.append(box)
    return found[0] if len(found) == 1 else None


def recover_inline(values, pending):
    """Lift measured markers out of a slot that may also contain a body word."""
    result = {}
    for reader, (words, value) in values.items():
        remaining = []
        for word in words:
            box = read_inline(word, pending)
            if box is None:
                remaining.append(word)
                continue
            fragment = pending.pop(box)
            fragment.text = word.text
            fragment.choices.insert(0, Choice(word.text, [reader]))
        if remaining:
            result[reader] = ((words, value) if len(remaining) == len(words)
                              else (remaining, ' '.join(word.text for word in remaining)))
    return result


def _groups(boxes, local_boxes):
    """Join unread fragments only when a whole local line backs both."""
    groups = []
    for line in boxes:
        if groups and any(all(_covered(item.box, box) for item in [*groups[-1], line])
                          for box in local_boxes):
            groups[-1].append(line)
        else:
            groups.append([line])
    return groups


def place_cloud_lines(lines, anchor_lines, slots, row_readers):
    """Return slot -> (destination, readers) for unambiguous missing lines."""
    unread = [i for i, line in enumerate(lines) if any(t.why == 'unread_line' for t in line.tokens)]
    positions = {id(line): i for i, line in enumerate(lines)}
    by_cloud_line = defaultdict(list)
    for index, slot in enumerate(slots):
        for cloud in slot['cloud_lines']:
            by_cloud_line[cloud].append(index)

    # Nothing can locate a whole-page cloud answer without any local words.
    anchor_places = [i for i, slot in enumerate(slots) if row_readers[slot['line']] in slot['values']]
    if not anchor_places:
        return {}
    matched = defaultdict(set)
    for i in anchor_places:
        for reader, number in slots[i]['cloud_lines']:
            matched[reader, slots[i]['line']].add(number)
    last_line = {}
    for reader, number in by_cloud_line:
        last_line[reader] = max(number, last_line.get(reader, -1))
    bounds = [-1, *anchor_places, len(slots)]
    result = {}
    added = defaultdict(list)
    for left, right in zip(bounds, bounds[1:]):
        if right - left < 2:
            continue
        start = positions[id(anchor_lines[slots[left]['line']])] if left >= 0 else -1
        stop = positions[id(anchor_lines[slots[right]['line']])] if right < len(slots) else len(lines)
        if stop <= start:
            continue
        boxes = [lines[i] for i in unread if start < i < stop]
        local_boxes = {box for slot in slots[left+1:right] for box in slot['local_boxes']}
        groups = _groups(boxes, local_boxes)

        by_reader = defaultdict(list)
        for (reader, number), indices in by_cloud_line.items():
            if not (left < indices[0] and indices[-1] < right and len(indices) == indices[-1]-indices[0]+1):
                continue
            # The candidate must follow and precede the matched neighbours in
            # this reader's line order, not merely in the flattened page.
            if left >= 0 and not (groups and number == 0):
                if not any(n < number for n in matched[reader, slots[left]['line']]):
                    continue
            if right < len(slots) and not (groups and number == last_line[reader]):
                if not any(n > number for n in matched[reader, slots[right]['line']]):
                    continue
            by_reader[reader].append((indices[0], indices[-1] + 1))
        proposals = {tuple(sorted(spans)) for spans in by_reader.values() if not groups or len(spans) == len(groups)}
        if len(boxes) == 1 and left >= 0 and right < len(slots):
            # The cloud can return a paragraph as one line. The aligned
            # neighbours bound the missing words in the reader's own order.
            bounded = ({reader for reader, _ in slots[left]['cloud_lines']}
                       & {reader for reader, _ in slots[right]['cloud_lines']})
            between = [i for i in range(left + 1, right)
                       if any(reader in bounded for reader, _ in slots[i]['cloud_lines'])]
            if between:
                proposals = {((between[0], between[-1] + 1),)}
        if len(proposals) != 1:
            continue
        spans, = proposals
        if any(end > following for (_, end), (following, _) in zip(spans, spans[1:])):
            continue
        if not groups:
            if left < 0 or right == len(slots):
                continue  # no box and no second neighbour to locate the line
            beside = next((lines[i] for i in (start, stop) if lines[i].kind not in RESERVED_KINDS), None)
            groups = [[TextLine(f'l-cloud-{a}', kind=beside.kind if beside else 'text',
                                paragraph=beside.paragraph if beside else 0)] for a, _ in spans]
            added[stop].extend(group[0] for group in groups)
        for group, (a, b) in zip(groups, spans):
            line = group[0]
            source_boxes = {box for slot in slots[a:b] for box in slot['local_boxes']}
            if line.box and source_boxes and not any(_covered(line.box, box) for box in source_boxes):
                continue
            if line.box:
                line.box = _union([item.box for item in group])
            for item in group:
                item.tokens.clear()
            readers = {reader for i in range(a, b) for reader in slots[i]['values']}
            for i in range(a, b):
                result[i] = line, readers
    lines[:] = [item for i, line in enumerate(lines) for item in [*added[i], line]] + added[len(lines)]
    return result


def covers_word_line(outer, inner):
    """Do not discard a whole newly read line for a typed fragment."""
    if not outer or not inner:
        return False
    overlap_x = max(0, min(outer[2], inner[2]) - max(outer[0], inner[0]))
    overlap_y = max(0, min(outer[3], inner[3]) - max(outer[1], inner[1]))
    area = (inner[2]-inner[0]) * (inner[3]-inner[1])
    return area > 0 and overlap_x * overlap_y >= .75 * area


def box_cloud_words(line):
    """Give recovered words approximate places inside the unread scan box."""
    left, top, right, bottom = line.box
    widths = [max(1, len(token.text)) for token in line.tokens]
    total = sum(widths) + max(0, len(widths) - 1)
    at = 0
    for token, width in zip(line.tokens, widths):
        if token.box is None:
            token.box = (right - (at + width) * (right-left) / total, top,
                         right - at * (right-left) / total, bottom)
        at += width + 1
