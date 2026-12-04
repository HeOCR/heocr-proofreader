"""Recognize short, regularly set groups following printed stanza numerals."""

import re
from statistics import median


_NUMBER = re.compile(r'[0-9]{1,3}[.)]?')
_POINT = re.compile(r'[\u05b0-\u05bc\u05c1\u05c2\u05c7]')
_BODY = ('text', 'verse', 'heading')


def _center(line):
    return (line.box[0] + line.box[2]) / 2


def _height(line):
    return line.box[3] - line.box[1]


def _pointed(line):
    return sum(bool(_POINT.search(word)) for word in line.text.split()) >= 2


def _numbered_body(rows, start, stop):
    group = []
    last = None
    for line in rows[start + 1:stop]:
        if line.kind not in _BODY:
            break
        if not _pointed(line):
            if (last and _height(line) <= .45 * _height(last)
                    and last.box[0] <= line.box[0] < line.box[2] <= last.box[2]
                    and last.box[1] <= line.box[1] < line.box[3] <= last.box[3]):
                group.append(line)
                continue
            break
        if last and (line.box[1] - last.box[1] > 2.6 * _height(last)
                     or abs(line.box[2] - group[0].box[2]) > .12):
            break
        group.append(line)
        last = line
    regular = sum(_pointed(line) for line in group)
    if 2 <= regular <= 12 and 0 < group[0].box[1] - rows[start].box[1] < 3 * _height(group[0]):
        return [rows[start], *group]
    return []


def numbered_stanzas(lines):
    """Return groups of measured rows including their detached labels."""
    rows = [line for line in lines if line.box and line.text.strip()]
    candidates = [(i, int(line.text.strip().rstrip('.)')))
                  for i, line in enumerate(rows)
                  if line.kind in _BODY and line.box[2] - line.box[0] <= .075
                  and _NUMBER.fullmatch(line.text.strip()) and abs(_center(line) - .5) < .18]
    for offset, (first, value) in enumerate(candidates):
        groups = []
        for j, (start, number) in enumerate(candidates[offset:], offset):
            if number != value + j - offset or abs(_center(rows[start]) - _center(rows[first])) > .065:
                break
            stop = candidates[j + 1][0] if j + 1 < len(candidates) else len(rows)
            group = _numbered_body(rows, start, stop)
            if not group:
                break
            groups.append(group)
        if len(groups) >= 2 and len(groups[0]) == candidates[offset + 1][0] - first:
            return groups
    return []


def poem_groups(lines):
    """Find numbered stanzas and short pointed runs with related print layout."""
    numbered = numbered_stanzas(lines)
    assigned = {id(line) for group in numbered for line in group}
    candidates = [line for line in lines
                  if line.box and line.text and line.kind in ('text', 'verse')]
    pointed = [line for line in candidates if _pointed(line)]
    pointed_ids = {id(line) for line in pointed}
    if len(pointed) < 3:
        return numbered
    height = median(_height(line) for line in pointed)
    prose = [line for line in candidates if len(line.text.split()) >= 5 and not _pointed(line)]
    groups, group = [], []
    for line in lines:
        if (id(line) in assigned or not line.box or line.kind not in ('text', 'verse') or not _pointed(line)
                or group and not (0 < line.box[1] - group[-1].box[1] <= 1.75 * height
                                  and abs(line.box[2] - group[0].box[2]) <= .065)):
            if len(group) >= 3:
                groups.append(group)
            group = []
        if id(line) not in assigned and id(line) in pointed_ids:
            group.append(line)
    if len(group) >= 3:
        groups.append(group)

    result = list(numbered)
    for group in groups:
        if all(line.kind == 'verse' for line in group):
            continue
        right = median(line.box[2] for line in group)
        ragged = max(line.box[0] for line in group) - min(line.box[0] for line in group) >= .045
        neighbors = [line for line in candidates if line.kind == 'verse'
                     and abs(line.box[2] - right) < .045
                     and group[0].box[1] - .18 <= line.box[1] <= group[-1].box[1] + .18]
        inset = (len(prose) >= 3
                 and right <= median(line.box[2] for line in prose) - .075
                 and max(line.box[2] - line.box[0] for line in group)
                 < .65 * median(line.box[2] - line.box[0] for line in prose))
        if ragged and (len(neighbors) >= 3 or inset):
            result.append(group)
    return result
