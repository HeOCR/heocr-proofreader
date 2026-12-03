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
