"""Combine readings without correcting the print."""
from __future__ import annotations

import copy
import difflib
import unicodedata
from collections import defaultdict
from dataclasses import replace
from functools import cache

from heocr_proofreader.deciding._doubt import doubt, n2_margin, prefer_known, weakest, word_evidence
from heocr_proofreader.deciding._refresh import merge_current
from heocr_proofreader.model import Choice, Line, PageText, Print, Reading, TextLine, Token, Weights, Word, renumber
from heocr_proofreader.parts import Pasted

ORDER = ("gemini", "claude", "heocr")
# Provisional estimates. The lead's comparison favors n2 for old print;
# the lead chose Gemini as the starting reader for modern and unknown print.
PRIORS = {
    "gemini": {"default": .85},
    "gemini-pasted": {"default": .85},
    "claude": {"default": .82},
    "heocr-n2": {"default": .81, "old": .92, "pointed": .92},
    "heocr": {"default": .70},
}


def _lead(readings):
    return sorted(readings.values(), key=lambda r: (ORDER.index(r.family), r.reader))


def _form(s):
    return unicodedata.normalize('NFD', s).translate(str.maketrans({'״': '"', '׳': "'", '־': '-'}))


def _letters(s):
    return ''.join(c for c in _form(s) if not unicodedata.combining(c))


def _disagreement(values: list[str]) -> str:
    if len({_form(value) for value in values}) < 2:
        return ''
    letters = {_letters(value) for value in values}
    if len(letters) == 1:
        return 'points'
    if '' in letters:
        return 'missing'
    return 'split' if any(' ' in value for value in values) else 'letters'


def _score(reader, kind, weights, print):
    priors = PRIORS.get(reader, {})
    prior = priors.get(print, priors.get("default", .75))
    right, asked = getattr(weights, kind).get(print, {}).get(reader, [0, 0])
    return (prior * 20 + right) / (20 + asked)


def _align(a, b):
    """Pin equal words, then align changes between them."""
    left, right = [_letters(word) for word in a], [_letters(word) for word in b]
    matches = difflib.SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks()

    @cache
    def similarity(x, y):
        return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()

    result = []
    start_left = start_right = 0
    for i, j, size in matches:
        gap = _align_gap(left[start_left:i], right[start_right:j], similarity)
        result.extend((start_left+a, start_left+b, start_right+c, start_right+d) for a, b, c, d in gap)
        result.extend((i+k, i+k+1, j+k, j+k+1) for k in range(size))
        start_left, start_right = i+size, j+size
    return result


def _align_gap(left, right, similarity):
    """Align a changed span with gaps, substitutions, splits and joins."""
    n, m = len(left), len(right)
    if m > n:
        return [(c, d, a, b) for a, b, c, d in _align_gap(right, left, similarity)]
    if not m:
        return [(i, i+1, 0, 0) for i in range(n)]

    left_pairs = [a+b for a, b in zip(left, left[1:])]
    right_pairs = [a+b for a, b in zip(right, right[1:])]
    steps = ((1, 0), (0, 1), (1, 1), (2, 1), (1, 2))
    costs = {(0, 0): 0.0}
    back = {}
    for i in range(n+1):
        # Aim at the end of the span even if one reader skipped many words.
        center = i*m//n
        for j in range(max(0, center-8), min(m, center+8)+1):
            if not (i or j):
                continue
            options = []
            for x, y in steps:
                prev = i-x, j-y
                if prev not in costs:
                    continue
                penalty = .8
                if x and y:
                    a = left[i-1] if x == 1 else left_pairs[i-2]
                    b = right[j-1] if y == 1 else right_pairs[j-2]
                    # A split below this bound cannot reach the threshold.
                    if x != y and 2*min(len(a), len(b)) < .8*(len(a)+len(b)):
                        continue
                    sim = 1.0 if a == b else similarity(a, b)
                    if x != y and sim < .8:
                        continue
                    penalty = (1-sim)*1.3 + (.12 if x != y else 0)
                options.append((costs[prev]+penalty, prev))
            if options:
                costs[i, j], back[i, j] = min(options)

    result = []
    i, j = n, m
    while i or j:
        previous_i, previous_j = back[i, j]
        result.append((previous_i, i, previous_j, j))
        i, j = previous_i, previous_j
    return result[::-1]


def _line_words(line: Line) -> list[Word]:
    if line.sure is None:
        return line.words
    return [replace(word, sure=line.sure) if word.sure is None and not word.letter_sure else word
            for word in line.words]


def _review_unread(text, local):
    """Turn uncovered scan regions into editable, strong review places."""
    def covers(outer, inner):
        if not outer:
            return False
        horizontal = max(0, min(outer[2], inner[2]) - max(outer[0], inner[0]))
        vertical = max(0, min(outer[3], inner[3]) - max(outer[1], inner[1]))
        return horizontal * vertical >= .60 * (inner[2]-inner[0]) * (inner[3]-inner[1])

    found = [line.box for line in text.lines if line.box and any(token.text for token in line.tokens)]
    marks = []
    for reading in local:
        for candidate in reading.lines:
            box = candidate.box
            if candidate.words or not box or any(covers(other, box) for other in found + marks):
                continue
            line = next((line for line in text.lines if not line.tokens and line.box == box), None)
            if line is None:
                line = TextLine(f'l-unread-{len(marks)}', box=box)
                index = next((i for i, prior in enumerate(text.lines) if prior.box and
                              (prior.box[1], -prior.box[2]) > (box[1], -box[2])), len(text.lines))
                text.lines.insert(index, line)
            line.tokens.append(Token(f't-unread-{len(marks)}', '', [Choice('', [])],
                                     'strong', 'unread_line', box))
            marks.append(box)
    text.lines[:] = [line for line in text.lines if line.tokens or not line.box]


def decide(page: str, readings: dict[str, Reading], print: Print, weights: Weights, current: PageText | None = None) -> PageText:
    ordered = _lead({k: r for k, r in readings.items() if r.status == 'ok' and any(l.words or (r.family == 'heocr' and l.box) for l in r.lines)})
    if not ordered:
        return merge_current(PageText(page), current) if current is not None else PageText(page)
    local = [r for r in ordered if r.family == 'heocr']
    with_words = [r for r in ordered if any(line.words for line in r.lines)]
    boxed = [r for r in with_words if r.family == 'heocr']
    anchor = (max(boxed, key=lambda r: (sum(w.box is not None for line in r.lines for w in line.words),
                                        r.reader == 'heocr-n2'))
              if boxed else (with_words or ordered)[0])
    # Each slot holds each reader's text and its original word objects.
    slots = []
    for li, line in enumerate(anchor.lines):
        for word in _line_words(line):
            slots.append({'line': li, 'values': {anchor.reader: ([word], word.text)}})
    for reading in ordered:
        if reading is anchor:
            continue
        words = [w for line in reading.lines for w in _line_words(line)]
        old = slots
        slots = []
        for a, b, c, d in _align([next(iter(s['values'].values()))[1] for s in old], [w.text for w in words]):
            if b > a:
                slot = copy.deepcopy(old[a])
                for extra in old[a+1:b]:
                    for rid, (ws, value) in extra['values'].items():
                        prev, pv = slot['values'].get(rid, ([], ''))
                        slot['values'][rid] = (prev + ws, (pv + ' ' + value).strip())
            else:
                slot = {'line': old[a-1]['line'] if a else (old[0]['line'] if old else 0), 'values': {}}
            if d > c:
                slot['values'][reading.reader] = (words[c:d], ' '.join(w.text for w in words[c:d]))
            slots.append(slot)
    text = PageText(page=page, readings=[r.reader for r in ordered])
    text.lines = [TextLine(f'l{i}', [], l.kind, l.box, l.paragraph, l.note) for i, l in enumerate(anchor.lines)]
    accuracy = {r.reader: _score(r.reader, 'letters', weights, print) for r in ordered}
    representatives = {}
    for r in ordered:
        family = r.family
        if family not in representatives or accuracy[r.reader] > accuracy[representatives[family]]:
            representatives[family] = r.reader
    families = representatives.keys()
    text.reader_families = list(families)
    two_family = families == {'gemini', 'heocr'}
    has_paste_and_api = 'gemini-pasted' in accuracy and 'gemini' in accuracy
    # Both local engines can disagree, even though heocr still has one family vote.
    local_voices = {r.reader for r in local if any(line.words for line in r.lines)}
    single_voice = len(families) == 1 and not {'heocr', 'heocr-n2'} <= local_voices
    n2_only = len(ordered) == 1 and ordered[0].reader == 'heocr-n2'
    review = []
    for index, slot in enumerate(slots):
        vals = slot['values']
        rank = None
        warning = ''
        choices = []
        for r in ordered:
            val = vals.get(r.reader, ([], ''))[1]
            choice = next((c for c in choices if c.text == val), None)
            if choice is None:
                choice = Choice(val, [])
                choices.append(choice)
            choice.readers.append(r.reader)
        def read(reader):
            return vals.get(reader, ([], ''))[1]

        votes = {family: (read(reader), reader) for family, reader in representatives.items()}
        paste_conflict = has_paste_and_api and _form(read('gemini-pasted')) != _form(read('gemini'))
        if paste_conflict and len(votes) > 1:
            deciding_votes = [vote for family, vote in votes.items() if family != 'gemini']
        else:
            deciding_votes = list(votes.values())
        if two_family:
            winner = max(deciding_votes, key=lambda vote: accuracy[vote[1]])[0]
        else:
            groups = defaultdict(float)
            ranked = sorted(deciding_votes, key=lambda vote: accuracy[vote[1]], reverse=True)
            for value, reader in ranked:
                confidence = accuracy[reader]
                groups[_letters(value)] += confidence / max(1 - confidence, .01)
            best = max(groups, key=groups.get)
            winner = next(value for value, _ in ranked if _letters(value) == best)
            # Prefer an actually read pointed form among votes with the same letters.
            pointed = [(v, r) for v, r in ranked if _letters(v) == best and v != best]
            if pointed:
                winner = max(pointed, key=lambda vote: _score(vote[1], 'points', weights, print))[0]
        if len(families) == len(deciding_votes) == 2 and not paste_conflict:
            winner = prefer_known(winner, deciding_votes, accuracy)
        choices.sort(key=lambda c: c.text != winner)
        readings_by_family = [value for value, _ in votes.values()]
        why = 'paste_disagrees' if paste_conflict else _disagreement(readings_by_family)
        if why:
            letter_votes = [_letters(value) for value in readings_by_family]
            has_majority = len(letter_votes) > len(set(letter_votes))
            mark = 'soft' if len(families) == 1 or (len(families) == 3 and has_majority) else 'strong'
        else:
            # A reader can raise a mark without giving its family another vote.
            why = _disagreement([choice.text for choice in choices])
            if why == 'missing' and not winner:
                why = 'extra'
            mark = 'soft' if why else ''
            if single_voice and winner:
                displayed = [w for words, value in vals.values() if value == winner for w in words]
                confidence = weakest(displayed)
                if n2_only and len(displayed) == 1:
                    rank = n2_margin(displayed[0])
                line = text.lines[slot['line']]
                label = line.kind == 'page_number' or (line.kind == 'footnote' and winner == line.note)
                warning = doubt(winner, confidence, label=label)
                obvious = rank is not None and word_evidence(winner, label=label) == 'signs'
                if (rank is None or obvious) and warning and (not mark or warning == 'strong'):
                    mark, why = warning, why or 'one_family'
        anchor_words = vals.get(anchor.reader, ([], ''))[0]
        box = anchor_words[0].box if anchor_words else None
        exact = bool(anchor_words and anchor_words[0].exact)
        n2_words = vals.get('heocr-n2', ([], ''))[0]
        if len(n2_words) == 1:
            alternative = n2_words[0].alternative
            if alternative and all(_form(c.text) != _form(alternative) for c in choices):
                choices.append(Choice(alternative))
        token = Token(f't{index}', winner, choices, mark, why, box, exact)
        if rank is not None:
            review.append((rank, index, token, warning))
        text.lines[slot['line']].tokens.append(token)
    # Use reading order for ties. Unscored fallback words retain their normal marks.
    # Obvious sign marks do not consume the confidence budget.
    unresolved = [item for item in review if not item[2].mark]
    for _, _, token, warning in sorted(unresolved)[:len(review) * 6 // 100]:
        token.mark = 'strong' if warning == 'strong' else 'soft'
        token.why = 'one_family'
    # Estimate unlocated insertions from adjacent scan positions.
    flat = list(text.tokens())
    for i, token in enumerate(flat):
        if token.box is None:
            left = next((t.box for t in reversed(flat[:i]) if t.box), None)
            right = next((t.box for t in flat[i+1:] if t.box), None)
            if left and right:
                token.box = tuple((a+b)/2 for a, b in zip(left, right))
            else:
                token.box = left or right
    _review_unread(text, local)
    if current is not None:
        text = merge_current(text, current)
    renumber(text.lines)
    return text


def line_choices(text: PageText, line: str, readings: dict[str, Reading]) -> list[Choice]:
    here = next(x for x in text.lines if x.id == line)
    out = []
    for reading in _lead({k: r for k, r in readings.items() if r.status == 'ok'}):
        words = []
        for token in here.tokens:
            choice = next ( (c for c in token.choices if reading.reader in c.readers), None)
            if choice is not None and choice.text:
                words.append(choice.text)
        if not words:
            continue
        value = ' '.join(words)
        known = next((c for c in out if c.text == value), None)
        if known:
            known.readers.append(reading.reader)
        else:
            out.append(Choice(value, [reading.reader]))
    out.sort(key=lambda c: (c.text != here.text, -len(c.readers)))
    return out


def replace_line(text: PageText, line: str, new: str) -> PageText:
    from uuid import uuid4

    text = copy.deepcopy(text)
    here = next(x for x in text.lines if x.id == line)
    old, words = here.tokens, new.split()
    tokens = []
    for op, a, b, c, d in difflib.SequenceMatcher(None, [t.text for t in old], words, autojunk=False).get_opcodes():
        if op == 'equal':
            tokens.extend(old[a:b])
        else:
            left = old[a-1].box if a else None
            right = old[b].box if b < len(old) else None
            for index in range(c, d):
                fraction = (index-c+1) / (d-c+1)
                box = tuple(x + (y-x)*fraction for x, y in zip(left, right)) if left and right else left or right
                tokens.append(Token(id='t-' + uuid4().hex, text=words[index], box=box))
    for token in tokens:
        token.by, token.mark, token.why = 'user', '', ''
    here.tokens = tokens
    return text


def split_pasted(text: str, pages: list[tuple[str, Reading]]) -> Pasted:
    import re
    from collections import Counter
    from bisect import bisect_left

    matches = list(re.finditer(r'\S+', text))
    words = [_letters(m.group()) for m in matches]
    positions = defaultdict(list)
    for i, word in enumerate(words):
        positions[word].append(i)
    result = Pasted()
    cursor = 0
    ranges = []
    for page, reading in pages:
        reference = [_letters(w.text) for line in reading.lines for w in line.words]
        if reading.status != 'ok' or not reference:
            result.unsure.append(page)
            continue
        # Rare words vote for a page start. Restricting common words bounds work
        # on long books and makes repeated headers much less influential.
        offsets = Counter()
        for index, word in enumerate(reference):
            hits = positions.get(word, [])
            if len(hits) > 100:
                continue
            for position in hits[bisect_left(hits, cursor):]:
                offsets[(position-index)//16] += 1
        candidates = []
        for bucket, _ in offsets.most_common(12):
            start = max(cursor, bucket*16-24)
            end = min(len(words), bucket*16+len(reference)+48)
            if end <= start:
                continue
            matcher = difflib.SequenceMatcher(None, reference, words[start:end], autojunk=False)
            blocks = [b for b in matcher.get_matching_blocks() if b.size]
            if not blocks:
                continue
            # A long unrelated insertion can be another page before a moved
            # footnote. Do not let that distant match swallow the next page.
            clusters = [[blocks[0]]]
            gap_limit = max(3, len(reference) // 12)
            for block in blocks[1:]:
                previous = clusters[-1][-1]
                if block.b - (previous.b + previous.size) > gap_limit:
                    clusters.append([])
                clusters[-1].append(block)
            cluster = max(clusters, key=lambda group: sum(b.size for b in group))
            count = sum(b.size for b in cluster)
            first = start + cluster[0].b
            last = start + cluster[-1].b + cluster[-1].size
            candidates.append((count / len(reference), count, -first, first, last))
        if not candidates:
            result.unsure.append(page)
            continue
        score, count, _, first, last = max(candidates)
        if score < .4 or count < min(3, len(reference)):
            result.unsure.append(page)
            continue
        if score < .7:
            result.unsure.append(page)
        ranges.append((page, first, last))
        cursor = last
    char_cursor = 0
    for page, first, last in ranges:
        begin, end = matches[first].start(), matches[last-1].end()
        gap = text[char_cursor:begin].strip()
        if gap:
            result.left.append(gap)
        result.pages[page] = text[begin:end]
        char_cursor = end
    gap = text[char_cursor:].strip()
    if gap:
        result.left.append(gap)
    return result


def learn(weights: Weights, print: Print, readings: dict[str, Reading], final: PageText) -> Weights:
    weights = copy.deepcopy(weights)
    for token in final.tokens():
        choices = [c for c in token.choices if c.readers]
        letters = {_letters(c.text) for c in choices}
        if len(letters) > 1:
            for choice in choices:
                for reader in choice.readers:
                    if reader in readings and readings[reader].status == 'ok':
                        count = weights.letters.setdefault(print, {}).setdefault(reader, [0, 0])
                        count[0] += _letters(choice.text) == _letters(token.text)
                        count[1] += 1
        # Count point accuracy only among readings with the final letters, and
        # only where at least two different pointings were actually offered.
        same = [c for c in choices if _letters(c.text) == _letters(token.text)]
        forms = {unicodedata.normalize('NFD', c.text.translate(str.maketrans({'״': '"', '׳': "'", '־': '-'}))) for c in same}
        if len(forms) > 1:
            final_form = unicodedata.normalize('NFD', token.text.translate(str.maketrans({'״': '"', '׳': "'", '־': '-'})))
            for choice in same:
                form = unicodedata.normalize('NFD', choice.text.translate(str.maketrans({'״': '"', '׳': "'", '־': '-'})))
                for reader in choice.readers:
                    if reader in readings and readings[reader].status == 'ok':
                        count = weights.points.setdefault(print, {}).setdefault(reader, [0, 0])
                        count[0] += form == final_form
                        count[1] += 1
    return weights
