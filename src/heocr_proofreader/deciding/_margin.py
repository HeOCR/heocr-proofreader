"""Match printed margin roles before aligning the body of a page."""

import re
from dataclasses import replace
from difflib import SequenceMatcher

from heocr_proofreader.model import Word


MARGIN_KINDS = ('page_number', 'running_head')
_DASHES = '-‐‑–—−'
_NUMBER = re.compile(rf"[{_DASHES}]*\s*(\d{{1,4}})\s*[{_DASHES}]*")


def folio_value(text):
    match = _NUMBER.fullmatch(text.strip())
    return match[1] if match else None


def _overlap(box, place, axis):
    return min(box[axis+2], place[axis+2]) - max(box[axis], place[axis])


def same_margin(box, place):
    return (box and place and _overlap(box, place, 0) >= .55 * min(box[2]-box[0], place[2]-place[0])
            and _overlap(box, place, 1) >= .65 * min(box[3]-box[1], place[3]-place[1]))


def _split_combined(line, references):
    if line.kind in MARGIN_KINDS or not line.box or not line.words:
        return [line]
    heads = [head for head in references if head.kind == 'running_head' and same_margin(line.box, head.box)]
    folios = [folio for folio in references if folio.kind == 'page_number' and same_margin(line.box, folio.box)]
    for head in heads:
        for folio in folios:
            if (_overlap(head.box, folio.box, 1) <= 0
                    or _overlap(head.box, folio.box, 0) > 0
                    or line.box[2]-line.box[0] < .85 * (max(head.box[2], folio.box[2]) - min(head.box[0], folio.box[0]))):
                continue
            for i in (0, -1):
                match = re.fullmatch(r"(\d{1,4})(.*)" if i == 0 else r"(.*?)(\d{1,4})", line.words[i].text)
                title = list(line.words)
                if match is None:
                    number = title.pop(i).text
                    rest = ' '.join(word.text for word in title)
                    if (any('א' <= char <= 'ת' for char in number)
                            or SequenceMatcher(None, rest, head.text).ratio() < .88):
                        continue
                else:
                    number, tail = match.groups()[::1 if i == 0 else -1]
                    if tail:
                        title[i] = Word(tail)
                    else:
                        title.pop(i)
                if not title:
                    continue
                return sorted([replace(line, words=title, kind='running_head', box=head.box),
                               replace(line, words=[Word(number)], kind='page_number', box=folio.box)],
                              key=lambda part: -part.box[2])
    return [line]


def restore_local_margins(reading, other):
    references = [line for line in other.lines if line.box and line.words and line.kind in MARGIN_KINDS]
    return replace(reading, lines=[part for line in reading.lines for part in _split_combined(line, references)])


def protected_margin_rows(rows):
    folios = [line for line, _, _ in rows if line.kind == 'page_number' and line.box]
    if not folios:
        return {}
    return {i: line for i, (line, _, _) in enumerate(rows)
            if line.kind in MARGIN_KINDS or _stray_near_folio(line, folios)}


def _stray_near_folio(line, folios):
    if not line.box or not line.words or any(char.isalnum() for char in line.text):
        return False
    y = line.box[1]
    return any((y < .15 or line.box[3] > .90) and abs(y-folio.box[1]) < .045 for folio in folios)


def margin_partners(reading, margins, local):
    # Prefer known local values when a cloud reading has no scan coordinates.
    assigned = {}
    snippets = [line for line in reading.lines if line.words]
    for i, margin in margins.items():
        if not margin.box:
            continue
        known = {folio_value(line.text) for source in local for line in source.lines
                 if line.kind == 'page_number' and same_margin(line.box, margin.box)}
        edge = snippets[:3] if margin.box[1] < .5 else snippets[-3:]
        for line in snippets:
            if any(line is consumed for consumed in assigned.values()):
                continue
            if line.box:
                if same_margin(line.box, margin.box) and (
                        line.kind == margin.kind and (margin.kind in MARGIN_KINDS or not any(c.isalnum() for c in line.text))
                        or margin.kind == 'page_number' and folio_value(line.text)):
                    assigned[i] = line
                    break
        if i in assigned:
            continue
        unlocated = [line for line in edge if not line.box
                     and all(line is not used for used in assigned.values())]
        if margin.kind == 'page_number':
            candidates = [line for line in unlocated if folio_value(line.text)]
            confirmed = [line for line in candidates if folio_value(line.text) in known]
            framed = [line for line in candidates
                      if line.text.strip()[0] in _DASHES and line.text.strip()[-1] in _DASHES]
            suggested = confirmed or framed
            if len(suggested) == 1:
                assigned[i] = suggested[0]
        elif margin.kind == 'running_head':
            titles = [line for line in unlocated
                      if SequenceMatcher(None, margin.text, line.text).ratio() >= .88]
            if len(titles) == 1:
                assigned[i] = titles[0]
    return assigned


def _margin_groups(margins):
    """Consecutive margin roles that can share a transcribed row."""
    run = []
    for i, line in margins.items():
        if line.kind not in MARGIN_KINDS or not line.box:
            run = []
            continue
        if run and (run[-1][0] + 1 != i
                    or any(_overlap(line.box, other.box, 0) > 0
                           or _overlap(line.box, other.box, 1) < .65 * min(
                               line.box[3]-line.box[1], other.box[3]-other.box[1])
                           for _, other in run)):
            run = []
        run.append((i, line))
        for start in range(len(run) - 1):
            yield run[start:]


def _combined_parts(words, group, folios, normalize):
    if not group:
        return [] if not words else None
    i, margin = group[0]
    for end in range(1, len(words) - len(group) + 2):
        text = ' '.join(word.text for word in words[:end])
        matches = (folio_value(text) in folios[i] if margin.kind == 'page_number'
                   else normalize(text) == normalize(margin.text))
        if matches:
            rest = _combined_parts(words[end:], group[1:], folios, normalize)
            if rest is not None:
                return [(i, words[:end]), *rest]
    return None


def split_cloud_margins(reading, margins, local, normalize):
    """Project a combined cloud row onto the corresponding boxed margin roles."""
    groups = list(_margin_groups(margins))
    if not groups or all(line.box for line in reading.lines):
        return reading
    folios = {i: {value for source in local for line in source.lines
                  if line.kind == 'page_number' and same_margin(line.box, margin.box)
                  and (value := folio_value(line.text))}
              for i, margin in margins.items() if margin.kind == 'page_number'}
    edge = [i for i, line in enumerate(reading.lines) if line.words]
    matches = []
    for group in groups:
        top = group[0][1].box[1] < .5
        for i in (edge[:3] if top else edge[-3:]):
            source = reading.lines[i]
            if source.box:
                continue
            for order in (group, group[::-1]):
                parts = _combined_parts(source.words, order, folios, normalize)
                if parts is not None:
                    match = (i, sorted(parts))
                    if match not in matches:
                        matches.append(match)
    used = set()
    replacements = {}
    for i, parts in sorted(matches, key=lambda match: -len(match[1])):
        indices = {index for index, _ in parts}
        if i in replacements or indices & used:
            continue
        if any(j == i and len(other) == len(parts) and other != parts for j, other in matches):
            continue
        # These are internal alignment lines. The stored cloud reading stays unlocated.
        replacements[i] = [replace(reading.lines[i], words=words, kind=margins[index].kind,
                                   box=margins[index].box) for index, words in parts]
        used.update(indices)
    return replace(reading, lines=[part for i, line in enumerate(reading.lines)
                                   for part in replacements.get(i, [line])]) if replacements else reading
