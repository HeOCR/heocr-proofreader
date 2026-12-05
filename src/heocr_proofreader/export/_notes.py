"""Pair a printed note at the foot with its unique body reference."""

from collections import Counter, defaultdict
from dataclasses import replace
import re

from heocr_proofreader.layout_marks import begins_note, body_mark, note_key, note_start


def part_notes(lines):
    """Give every note its own rows where the print sets one behind the other: "¹) שם. ²) כתב יד"."""
    out = []
    for line in lines:
        starts = [i for i, token in enumerate(line.tokens) if i and begins_note(token.text)] if line.kind == 'footnote' else []
        if not starts:
            out.append(line)
            continue
        edges = [0, *starts, len(line.tokens)]
        out += [replace(line, id=f'{line.id}/{k}' if k else line.id, tokens=line.tokens[a:b], starts=True if k else line.starts)
                for k, (a, b) in enumerate(zip(edges, edges[1:]))]
    return out


def paired_notes(lines):
    edge = len(lines)
    while edge and lines[edge - 1].kind in ('page_number', 'running_head'):
        edge -= 1
    first = edge
    while first and lines[first - 1].kind == 'footnote':
        first -= 1
    if first == edge:
        return []

    anchors = defaultdict(list)
    for row, line in enumerate(lines[:first]):
        if line.kind not in ('text', 'verse'):
            continue
        tokens = [token for token in line.tokens if token.text.strip()]
        for col, token in enumerate(tokens):
            for word in re.finditer(r'\S+', token.text):
                if match := body_mark(word[0], col > 0 or word.start() > 0):
                    key, (start, stop) = match
                    anchors[key].append((row, col, word.start() + start, word.start() + stop))

    groups = []
    for index in range(first, edge):
        line = lines[index]
        mark = note_start(line.text)
        if mark or not groups or line.starts is True or lines[index - 1].paragraph != line.paragraph:
            groups.append((index, note_key(mark) if mark else None, []))
        groups[-1][2].append(line)

    occurrences = Counter(key for _, key, _ in groups)
    pairs = [(anchors[key][0], start, group) for start, key, group in groups
             if occurrences[key] == 1 and len(anchors.get(key, [])) == 1]
    # Word places the notes in reference order. Keep their exact print order
    # as ordinary text if the marks contradict that order.
    return pairs if pairs == sorted(pairs, key=lambda pair: pair[0]) else []
