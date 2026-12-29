"""Match printed margin roles before aligning the body of a page."""

import re
from dataclasses import replace
from difflib import SequenceMatcher

from heocr_proofreader.model import Word


MARGIN_KINDS = ('page_number', 'running_head')
_DASHES = '-‐‑–—−'
_NUMBER = re.compile(rf"[{_DASHES}]*\s*(\d{{1,4}})\s*[{_DASHES}]*")
_PAGE_WORDS = {"עמוד", "עמ׳", "עמ'"}
_ISSUE_WORDS = {"גליון", "גיליון", "גליון־", "גיליון־"}


def folio_value(text):
    return _label_number(text, _PAGE_WORDS) or _number(text)


def _number(text):
    match = _NUMBER.fullmatch(text.strip())
    return match[1] if match else None


def _label_number(text, labels):
    words = text.split()
    if len(words) >= 2 and words[0].rstrip(':') in labels:
        return _number(' '.join(words[1:]))
    if len(words) >= 2 and words[-1].rstrip(':') in labels:
        return _number(' '.join(words[:-1]))
    return None


def _at_edge(line):
    """In the page's margin. A number that a reader's layout already took for the page's may stand higher, right under the text."""
    return line.box and (line.kind == 'page_number' or line.box[1] < .15 or line.box[3] > .90)


def _last_row(line, lines):
    return line.box[1] > .5 and all(other is line or not other.box or not other.words or other.box[1] < line.box[1] for other in lines)


def _same_baseline(a, b):
    return _overlap(a, b, 1) >= .65 * min(a[3]-a[1], b[3]-b[1])


def _masthead(line):
    left, _, right, _ = line.box
    return (line.kind == 'text' and len(line.words) <= 5 and right - left <= .30
            and abs((left + right) / 2 - .5) <= .18)


def _folio_candidate(line, lines, expected=None):
    if (not line.box or (value := folio_value(line.text)) is None
            or not (_at_edge(line) or int(value) == expected and _last_row(line, lines))
            or line.box[2] - line.box[0] > .24):
        return None
    a = line.box
    labelled = _label_number(line.text, _PAGE_WORDS)
    peers = [other for other in lines if other is not line and other.box and other.words
             and _same_baseline(a, other.box)]
    if any(_overlap(a, other.box, 0) > 0 or (
            other.kind not in MARGIN_KINDS and not _label_number(other.text, _ISSUE_WORDS)
            and not _label_number(other.text, _PAGE_WORDS) and not (labelled and _masthead(other)))
           for other in peers):
        return None
    return value


def _issue_labels(readings):
    return [line for reading in readings if reading.family == 'heocr' for line in reading.lines
            if _at_edge(line) and _label_number(line.text, _ISSUE_WORDS)]


def _folio_observations(readings, expected=None):
    issues = _issue_labels(readings)
    return [(line, value) for reading in readings if reading.family == 'heocr' and reading.status == 'ok'
            for line in reading.lines if (value := _folio_candidate(line, reading.lines, expected))
            and not any(same_margin(line.box, issue.box) for issue in issues)]


def _direct_folio(line):
    return (line.kind == 'page_number' or _label_number(line.text, _PAGE_WORDS)
            or line.text.strip()[0] in _DASHES and line.text.strip()[-1] in _DASHES)


def observed_folio(readings):
    """Use only an unambiguous boxed folio as evidence for an adjacent page."""
    observations = _folio_observations(readings)
    labelled = {value for line, value in observations if _label_number(line.text, _PAGE_WORDS)}
    values = labelled or {value for line, value in observations if _direct_folio(line)}
    positive = {int(value) for value in values if int(value) > 0}
    return next(iter(positive)) if len(positive) == 1 else None


def _separate_expected_folio(line, expected):
    """Separate a folio that both local readers may have joined to the head."""
    if (not _at_edge(line) or line.kind not in ('text', 'running_head')
            or not 2 <= len(line.words) <= 8 or folio_value(line.text)
            or _label_number(line.text, _ISSUE_WORDS)
            or not all(word.box and word.exact for word in line.words)):
        return [line]

    def box_of(words):
        return (min(word.box[0] for word in words), min(word.box[1] for word in words),
                max(word.box[2] for word in words), max(word.box[3] for word in words))

    for count in reversed(range(1, min(4, len(line.words)))):
        for digits, title in ((line.words[:count], line.words[count:]),
                              (line.words[-count:], line.words[:-count])):
            value = folio_value(' '.join(word.text for word in digits))
            if value is None or int(value) != expected:
                continue
            number_box, title_box = box_of(digits), box_of(title)
            gap = -_overlap(number_box, title_box, 0)
            if gap >= max(.014, .75 * (title_box[3] - title_box[1])) and title_box[2] - title_box[0] <= .36:
                return sorted([replace(line, words=digits, box=number_box, kind='page_number'),
                               replace(line, words=title, box=title_box, kind='running_head')],
                              key=lambda part: -part.box[2])
    return [line]


def local_folios(readings, expected):
    if expected is not None:
        readings = [replace(reading, lines=[part for line in reading.lines
                                           for part in _separate_expected_folio(line, expected)])
                    if reading.family == 'heocr' else reading for reading in readings]
    observations = _folio_observations(readings, expected)
    explicit = [line for line, _ in observations if _label_number(line.text, _PAGE_WORDS)]
    in_sequence = [line for line, value in observations if expected is not None and int(value) == expected]
    selected = ([line for line in explicit if line in in_sequence] or explicit or in_sequence
                or [line for line, _ in observations if _direct_folio(line)])
    issue_labels = _issue_labels(readings)
    ambiguous = bool(selected and any(not same_margin(line.box, selected[0].box) for line in selected[1:]))
    if ambiguous:
        selected = []

    def place(line, candidates):
        return any(same_margin(line.box, candidate.box)
                   and line.box[2] - line.box[0] <= max(.12, 1.4 * (candidate.box[2] - candidate.box[0]))
                   for candidate in candidates)

    def classify(line):
        if not line.box or not line.words or not (_at_edge(line) or place(line, selected)):
            return line
        value = folio_value(line.text)
        if place(line, issue_labels) and (value or _label_number(line.text, _ISSUE_WORDS)):
            return replace(line, kind='running_head')
        if value and place(line, selected):
            label = _label_number(line.text, _PAGE_WORDS)
            words = [word for word in line.words if word.text.rstrip(':') not in _PAGE_WORDS] if label else line.words
            return replace(line, words=words, kind='page_number')
        if (not value and len(line.words) == 1 and len(line.text.strip()) <= 2 and line.kind != 'running_head'
                and place(line, [folio for folio in selected if folio.kind == 'page_number'])):
            return replace(line, kind='page_number')  # the same sign, misread: a 5 as a letter
        if _masthead(line) and any(_label_number(candidate.text, _PAGE_WORDS)
                                  and _same_baseline(line.box, candidate.box)
                                  and _overlap(line.box, candidate.box, 0) <= 0 for candidate in selected):
            return replace(line, kind='running_head')
        if line.kind == 'page_number' and value:
            if ambiguous:
                return replace(line, kind='text')
            if selected and (explicit or in_sequence):
                return replace(line, kind='running_head')
        return line

    return _shared_heads([replace(reading, lines=[classify(line) for line in reading.lines])
                          if reading.family == 'heocr' else reading for reading in readings])


def _shared_heads(readings):
    """A running title that one local reader knows is one in the other too, when it has the same place and nearly the same words."""
    heads = [line for reading in readings if reading.family == 'heocr' for line in reading.lines
             if line.kind == 'running_head' and line.box and line.words]

    def known(line):
        return line.kind == 'text' and line.words and _at_edge(line) and any(
            same_margin(line.box, head.box) and line.box[2] - line.box[0] <= 1.15 * (head.box[2] - head.box[0])
            and SequenceMatcher(None, line.text, head.text).ratio() >= .8 for head in heads)

    return [replace(reading, lines=[replace(line, kind='running_head') if known(line) else line for line in reading.lines])
            if heads and reading.family == 'heocr' else reading for reading in readings]


def _overlap(box, place, axis):
    return min(box[axis+2], place[axis+2]) - max(box[axis], place[axis])


def same_margin(box, place):
    return (box and place and _overlap(box, place, 0) >= .55 * min(box[2]-box[0], place[2]-place[0])
            and _overlap(box, place, 1) >= .65 * min(box[3]-box[1], place[3]-place[1]))


def _split_combined(line, references):
    if line.kind == 'page_number' or not line.box or not line.words:
        return [line]
    heads = [head for head in references if head.kind == 'running_head' and same_margin(line.box, head.box)]
    folios = [folio for folio in references if folio.kind == 'page_number' and same_margin(line.box, folio.box)]
    for head in heads:
        for folio in folios:
            if (_overlap(head.box, folio.box, 1) <= 0
                    or _overlap(head.box, folio.box, 0) > 0
                    or line.box[2]-line.box[0] < .85 * (max(head.box[2], folio.box[2]) - min(head.box[0], folio.box[0]))):
                continue
            for count in reversed(range(1, min(4, len(line.words)))):
                for number_words, title_words in ((line.words[:count], line.words[count:]),
                                                  (line.words[-count:], line.words[:-count])):
                    number = ' '.join(word.text for word in number_words)
                    title = ' '.join(word.text for word in title_words)
                    if (folio_value(number) == folio_value(folio.text) and folio_value(number) is not None
                            and SequenceMatcher(None, title, head.text).ratio() >= .88):
                        return sorted([replace(line, words=title_words, kind='running_head', box=head.box),
                                       replace(line, words=number_words, kind='page_number', box=folio.box)],
                                      key=lambda part: -part.box[2])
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


def margin_partners(reading, margins, local, expected=None):
    # Prefer known local values when a cloud reading has no scan coordinates.
    assigned = {}
    snippets = [line for line in reading.lines if line.words]
    for i, margin in margins.items():
        if not margin.box:
            continue
        known = {folio_value(line.text) for source in local for line in source.lines
                 if line.kind == 'page_number' and same_margin(line.box, margin.box)}
        if expected is not None and margin.kind == 'page_number':
            known.add(str(expected))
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
            issue = _label_number(margin.text, _ISSUE_WORDS)
            titles = [line for line in unlocated
                      if SequenceMatcher(None, margin.text, line.text).ratio() >= .88
                      or issue is not None and _number(line.text) == issue]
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


def split_cloud_margins(reading, margins, local, normalize, expected=None):
    """Project a combined cloud row onto the corresponding boxed margin roles."""
    groups = list(_margin_groups(margins))
    if not groups or all(line.box for line in reading.lines):
        return reading
    folios = {i: {value for source in local for line in source.lines
                  if line.kind == 'page_number' and same_margin(line.box, margin.box)
                  and (value := folio_value(line.text))}
              for i, margin in margins.items() if margin.kind == 'page_number'}
    if expected is not None:
        for values in folios.values():
            values.add(str(expected))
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
