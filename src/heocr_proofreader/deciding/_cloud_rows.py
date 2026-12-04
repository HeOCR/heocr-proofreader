"""Match unboxed reader lines to printed rows before aligning their words."""

from collections import defaultdict
from dataclasses import replace
from difflib import SequenceMatcher


def _parts(words, letters):
    return [''.join(c for c in letters(word.text) if c.isalnum()) for word in words]


def _column(box):
    left, _, right, _ = box
    if right - left <= .55:
        if (left + right) / 2 < .47:
            return 'left'
        if (left + right) / 2 > .53:
            return 'right'
    return ''


def _parallel(boxes):
    boxes = tuple(boxes)
    groups = {side: [box for box in boxes if _column(box) == side] for side in ('left', 'right')}
    if any(len(group) < 2 for group in groups.values()):
        return False
    return (min(max(box[3] for box in group) for group in groups.values())
            - max(min(box[1] for box in group) for group in groups.values())) >= .06


def _rank_neighbours(anchors, count):
    """Keep unmatched lines in their own sequence between resolved neighbours."""
    positions = {}
    for (start, before), (end, after) in zip(anchors, anchors[1:]):
        if end - start < 2:
            continue
        if start < 0:
            before = after - 1
        elif end == count or after <= before:
            after = before + 1
        for i in range(start + 1, end):
            positions[i] = before + (after - before) * (i - start) / (end - start)
    return positions


def reconcile_cloud_rows(reading, rows, letters):
    """Use a unique boxed row once, and keep the boxed order across columns."""
    if any(line.box for line in reading.lines):
        return reading
    entries = {}
    exact = defaultdict(list)
    keys = defaultdict(set)

    def add(interval, parts):
        form = ''.join(parts)
        terms = {word for word in parts if len(word) >= 3}
        if len(form) >= 8 and len(terms) >= 2:
            exact[form].append(interval)
        if len(form) >= 22 and len(terms) >= 3:
            entries[interval] = form
            for term in terms:
                keys[term].add(interval)

    printed = {i: line for i, (line, _, _) in enumerate(rows)
               if line.words and line.box and line.kind in ('text', 'verse')}
    parts = {i: _parts(line.words, letters) for i, line in printed.items()}
    parallel = _parallel(line.box for line in printed.values())
    for i, line in printed.items():
        words = parts[i]
        add((i, i, 0, len(words)), words)
        # A local line that spans the gutter can contain one row from
        # each column. Match its prefixes and suffixes independently.
        if parallel and line.box[0] < .25 and line.box[2] > .75:
            for at in range(4, len(words)-3):
                add((i, i, 0, at), words[:at])
                add((i, i, at, len(words)), words[at:])
        following = printed.get(i+1)
        if (following and _column(line.box) == _column(following.box)
                and 0 < following.box[1] - line.box[1] <= .065):
            add((i, i+1, 0, len(parts[i+1])), words + parts[i+1])
    if not exact:
        return reading

    def locate(words):
        form = ''.join(words)
        identical = exact.get(form, ())
        if identical:
            return (1.0, identical[0]) if len(identical) == 1 else None
        candidates = defaultdict(int)
        for term in set(words):
            for interval in keys.get(term, ()):
                candidates[interval] += 1
        ranked = {}
        for interval, common in candidates.items():
            candidate = entries[interval]
            if common < 2 or min(len(form), len(candidate)) < .76 * max(len(form), len(candidate)):
                continue
            similarity = SequenceMatcher(None, form, candidate, autojunk=False).ratio()
            if similarity >= .84:
                ranked[interval[0]] = max((similarity, interval), ranked.get(interval[0], (0, ())))
        ranked = sorted(ranked.values(), reverse=True)
        if not ranked or len(ranked) > 1 and ranked[0][0] - ranked[1][0] < .04:
            return None
        return ranked[0]

    lines = reading.lines.copy()
    placed = {}
    matches = defaultdict(list)
    source_words = [_parts(line.words, letters) for line in lines]
    for i, (line, words) in enumerate(zip(lines, source_words)):
        given = locate(words)
        half = len(words) // 2
        if given is None and half and words[:half] == words[half:]:
            given = locate(words[:half])
            if given and given[1] in entries:
                lines[i] = replace(line, words=line.words[:half])
                words = words[:half]
                source_words[i] = words
            else:
                given = None
        if given:
            score, interval = given
            placed[i] = interval[0] + interval[2] / len(parts[interval[0]])
            if interval in entries:
                matches[interval].append((score, i, ''.join(words)))

    # A local reader can put two printed rows in one text line. Locate the
    # two cloud rows together and keep their own order within that place.
    for i, (first, second) in enumerate(zip(source_words, source_words[1:])):
        if i in placed or i+1 in placed or min(len(''.join(first)), len(''.join(second))) < 12:
            continue
        given = locate(first + second)
        if given and given[1] == (given[1][0], given[1][0], 0, len(parts[given[1][0]])):
            placed[i] = placed[i+1] = given[1][0]

    removed = set()
    for group in matches.values():
        group.sort(key=lambda item: (-item[0], item[1]))
        kept = []
        for _, i, form in group:
            if any(SequenceMatcher(None, form, past, autojunk=False).ratio() >= .96 for past in kept):
                removed.add(i)
                del placed[i]
            else:
                kept.append(form)

    anchors = sorted(placed.items())
    reversals = sum(before > after for (_, before), (_, after) in zip(anchors, anchors[1:]))
    indices = [i for i in range(len(lines)) if i not in removed]
    if reversals and len(anchors) >= 4 and parallel:
        rank = _rank_neighbours([(-1, 0), *anchors, (len(lines), len(rows))], len(lines))
        rank.update(placed)
        indices.sort(key=lambda i: (rank[i], i))
    return replace(reading, lines=[lines[i] for i in indices])
