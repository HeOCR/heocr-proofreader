"""Combine readings without correcting the print."""
from __future__ import annotations

import copy
import difflib
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import replace
from functools import cache
from itertools import groupby
from statistics import median

from heocr_proofreader.deciding._cloud_rows import reconcile_cloud_rows
from heocr_proofreader.deciding._doubt import SOFT_CONFIDENCE, doubt, n2_margin, prefer_known, weakest, word_evidence
from heocr_proofreader.deciding._english import english_row
from heocr_proofreader.deciding._footnotes import keep_note_references
from heocr_proofreader.deciding._margin import (
    folio_value, local_folios, margin_partners, protected_margin_rows, restore_local_margins, split_cloud_margins,
)
from heocr_proofreader.deciding._niqqud import BIDI_CONTROLS, checked_point_counts, vote_niqqud
from heocr_proofreader.deciding._quotes import single_quotes
from heocr_proofreader.deciding._review import format_cause, set_review_priorities
from heocr_proofreader.deciding._refresh import _covered, matched_slots, merge_current, refresh_weights
from heocr_proofreader.deciding._unread import (
    RESERVED_KINDS, box_cloud_words, covered_by_rows, covers_word_line, inline_owner, place_cloud_lines,
    recover_inline,
)
from heocr_proofreader.deciding._reference import reference_diff  # noqa: F401 (a part of Deciding)
from heocr_proofreader.deciding._verse_order import order_boxed_verse
from heocr_proofreader.model import Choice, Line, PageText, Print, Reading, TextLine, Token, Weights, Word, renumber
from heocr_proofreader.parts import Pasted

ORDER = ("gemini", "claude", "heocr")
COMPARE_SIGNS = str.maketrans({'״': '"', '׳': "'", '־': '-'})
# Provisional estimates. The lead's comparison favors n2 for old print;
# the lead chose Gemini as the starting reader for modern and unknown print.
PRIORS = {
    "gemini": {"default": .85},
    "gemini-pasted": {"default": .85},
    "claude": {"default": .82},
    "heocr-n2": {"default": .81, "old": .92},
    "heocr": {"default": .70},
}

# Accuracy at disagreements on 30 pointed development pages from ten books.
# Add two correct and two incorrect observations to each rate, including the
# pooled rate used for readers outside the comparison.
POINTED_PRIORS = {
    "heocr": {"letters": 0.286, "points": 0.329},
    "heocr-n2": {"letters": 0.464, "points": 0.636},
    "gemini": {"letters": 0.857, "points": 0.549},
    "default": {"letters": 0.537, "points": 0.506},
}


def _lead(readings):
    return sorted(readings.values(), key=lambda r: (ORDER.index(r.family), r.reader))


def _form(s):
    """Compare the printed form independently of directional controls and encoding."""
    return unicodedata.normalize('NFD', s.translate(BIDI_CONTROLS)).translate(COMPARE_SIGNS)


def _letters(s):
    return ''.join(c for c in _form(s) if not unicodedata.combining(c))


def _has_niqqud(word: str) -> bool:
    return any('\u05b0' <= char <= '\u05c7' and unicodedata.combining(char) for char in _form(word))


def _with_points(word: str, pointed: str) -> str:
    """Transfer Hebrew marks between words already matched by their letters."""
    if _form(word) == _form(pointed):
        return word

    points: list[list[str]] = []
    hebrew_letter = False
    for char in _form(pointed):
        if not unicodedata.combining(char):
            hebrew_letter = 'א' <= char <= 'ת'
            if hebrew_letter:
                points.append([])
        elif hebrew_letter and '\u0591' <= char <= '\u05c7':
            points[-1].append(char)

    marks = iter(points)
    result = []
    hebrew_letter = False
    for char in word:
        if ord(char) in BIDI_CONTROLS:
            result.append(char)
        elif not unicodedata.combining(char):
            base = unicodedata.normalize('NFD', char)[0]
            hebrew_letter = 'א' <= base <= 'ת'
            if hebrew_letter:
                result.append(base)
                result.extend(next(marks))
            else:
                result.append(char)
        elif not (hebrew_letter and '\u0591' <= char <= '\u05c7'):
            result.append(char)
    return ''.join(result)


def _straight(text: str) -> str:
    """A low mark was seen on the scan. A reader that gives the usual straight one has read the same mark."""
    return text.replace('„', '"')


def _disagreement(values: list[str]) -> str:
    values = [_straight(value) for value in values]
    if len({_form(value) for value in values}) < 2:
        return ''
    letters = {_letters(value) for value in values}
    if len(letters) == 1:
        return 'points'
    if '' in letters:
        return 'missing'
    return 'split' if any(' ' in value for value in values) else 'letters'


def _score(reader, kind, weights, print):
    if print == 'pointed':
        source = 'gemini' if reader == 'gemini-pasted' else reader
        prior = POINTED_PRIORS.get(source, POINTED_PRIORS['default'])[kind]
    else:
        priors = PRIORS.get(reader, {})
        prior = priors.get(print, priors.get("default", .75))
    right, asked = getattr(weights, kind).get(print, {}).get(reader, [0, 0])
    return (prior * 20 + right) / (20 + asked)


def _pointed_word(winner, letters, forms, weights):
    has_niqqud = _has_niqqud(winner)
    pointed_votes = [vote for vote in forms if _has_niqqud(vote[0])
                     and (has_niqqud or _letters(vote[0]) == letters)]
    pointed = max(pointed_votes, key=lambda vote: (_score(vote[1], 'points', weights, 'pointed'),
                                                  vote[0] == winner), default=(winner, ''))[0]
    return _with_points(winner, pointed) if _letters(pointed) == letters else winner


_DETACHED_PUNCTUATION = re.compile(r'(\S+)[ \t]+([.,:;!?…]+)')


def _boxed_punctuation(shown, values):
    """Prefer the observed boxed spelling when only a punctuation space differs."""
    match = _DETACHED_PUNCTUATION.fullmatch(shown)
    if match is None or not any('א' <= char <= 'ת' for char in match[1]):
        return shown
    attached = unicodedata.normalize('NFD', match[1] + match[2])
    return next((word for words, word in values.values()
                 if len(words) == 1 and words[0].box
                 and unicodedata.normalize('NFD', word) == attached), shown)


def _apply_checked_points(text, weights):
    # The prior draft has already resolved punctuation, spacing and note marks.
    points = Weights(points=weights.point_evidence)
    for token in text.tokens():
        if not token.text or token.why == 'paste_disagrees':
            continue
        forms = [(choice.text, reader) for choice in token.choices for reader in choice.readers if choice.text]
        word = vote_niqqud(token.text, forms, points, weights.point_pairs)
        if word != token.text:
            token.text = word
            if all(choice.text != word for choice in token.choices):
                token.choices.insert(0, Choice(word))
            else:
                token.choices.sort(key=lambda choice: choice.text != word)


def _align(a, b):
    """Pin equal words, then align changes between them."""
    return _align_keys([_letters(word) for word in a], [_letters(word) for word in b])


def _align_keys(left, right):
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

    def pairs(words):
        return [a+b if isinstance(a, str) and isinstance(b, str) else None
                for a, b in zip(words, words[1:])]

    left_pairs, right_pairs = pairs(left), pairs(right)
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
                    if a is None or b is None:
                        continue
                    if isinstance(a, tuple) or isinstance(b, tuple):
                        if not (isinstance(a, tuple) and isinstance(b, tuple) and a[0] == b[0]):
                            continue
                        a, b = a[1], b[1]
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


def _overlap(a, b, axis):
    return min(a[axis + 2], b[axis + 2]) - max(a[axis], b[axis])


def _same_row(a, b):
    return (a and b and _overlap(a, b, 1) >= .65 * min(a[3]-a[1], b[3]-b[1])
            and abs(a[1]+a[3]-b[1]-b[3]) <= .90 * max(a[3]-a[1], b[3]-b[1]))


def _same_place(a, b):
    return _same_row(a, b) and _overlap(a, b, 0) >= .55 * min(a[2]-a[0], b[2]-b[0])


def _placed_row_overlap(a, b):
    # Compare the baselines as well as the area. A tall OCR box can touch ink
    # on the following row without reading it.
    small = min(a[3] - a[1], b[3] - b[1])
    return (_overlap(a, b, 1) >= .55 * small
            and abs(a[1] + a[3] - b[1] - b[3]) <= 1.25 * small)


def _row_letters(text):
    return ''.join(char for char in _letters(text) if char.isalnum())


def _cloud_joins(fragments, cloud_rows):
    parts = [_row_letters(line.text) for line in fragments]
    if any(len(part) < 5 for part in parts):
        return False
    combined = ''.join(parts)
    for row in cloud_rows:
        if min(len(combined), len(row)) < .82 * max(len(combined), len(row)):
            continue
        compared = difflib.SequenceMatcher(None, combined, row, autojunk=False)
        if compared.ratio() < .84:
            continue
        start = 0
        for part in parts:
            end = start + len(part)
            if sum(max(0, min(end, block.a + block.size) - max(start, block.a))
                   for block in compared.get_matching_blocks()) < .8 * len(part):
                break
            start = end
        else:
            return True
    return False


def _join_cloud_fragments(lines, cloud_rows):
    """Bring a left half beside its boxed right half when the cloud read both."""
    if not cloud_rows:
        return lines
    body = [(i, line) for i, line in enumerate(lines)
            if line.box and line.words and line.kind in ('text', 'verse')]
    pairs = []
    for i, right in body:
        for j, left in body:
            a, b = right.box, left.box
            # The same baseline can have a small overlap between word boxes.
            if (a[0] <= b[0] or a[2] <= b[2] or b[2] - a[0] > .025
                    or not _same_row(a, b)):
                continue
            if _cloud_joins((right, left), cloud_rows):
                pairs.append((i, j))
    uses = Counter(i for pair in pairs for i in pair)
    beside = {i: j for i, j in pairs if uses[i] == uses[j] == 1}
    if len(beside) < 2:
        return lines
    moved = set(beside.values())
    return [row for i, line in enumerate(lines) if i not in moved
            for row in ((line, lines[beside[i]]) if i in beside else (line,))]


def _restore_fragment_order(lines, peer_rows):
    """Read split scan rows across when a boxed peer joins the fragments."""
    def body(line):
        return line.box is not None and line.kind in ('text', 'verse')

    result = []
    for is_body, group in groupby(lines, key=body):
        section = list(group)
        if not is_body:
            result.extend(section)
            continue
        bands = []
        for line in sorted(section, key=lambda line: line.box[1] + line.box[3]):
            if bands and _same_row(bands[-1][0].box, line.box):
                bands[-1].append(line)
            else:
                bands.append([line])
        pairs = []
        for band in bands:
            prose = sorted((line.box for line in band if line.kind == 'text' and line.words
                            and line.box[2]-line.box[0] >= .17), key=lambda box: box[2])
            if len(prose) == 2 and -.012 <= prose[1][0]-prose[0][2] <= .12:
                pairs.append(prose)
        if len(pairs) >= 8:
            left = median(a[2] for a, _ in pairs)
            right = median(b[2] for _, b in pairs)
            steady = [a[1] for a, b in pairs if abs(a[2]-left) <= .023 and abs(b[2]-right) <= .023]
            if len(steady) >= 8 and max(steady)-min(steady) >= .18:
                # Repeated right edges support two prose columns. A peer can
                # misread words across their gutter as one line.
                result.extend(section)
                continue
        joined = 0
        for band in bands:
            band.sort(key=lambda line: -line.box[2])
            fragments = [line for line in band if line.words]
            if len(fragments) < 2:
                continue
            right, left = fragments[0].box, fragments[-1].box
            if right[0] >= left[2] and any(
                body(peer) and _same_row(peer.box, right) and _same_row(peer.box, left)
                and all(_overlap(peer.box, box, 0) >= .85 * (box[2] - box[0]) for box in (right, left))
                for peer in peer_rows
            ):
                joined += 1
        # One spanning box can be a heading. Repeated joined rows identify a shared reading flow.
        result.extend([line for band in bands for line in band] if joined >= 2 else section)
    return result


def _overlapping_words(right, left, whole, overlap):
    def spelling(words):
        return ' '.join(_letters(word.text) for word in words)

    reference = spelling(whole)
    full = spelling(right + left)
    best = (difflib.SequenceMatcher(None, reference, full, autojunk=False).ratio() + .02, 0)
    for length in range(1, min(len(right), len(left)) + 1):
        pairs = list(zip(right[-length:], left[:length]))
        if any(a.exact and b.exact and a.box and b.box and not _same_place(a.box, b.box) for a, b in pairs):
            continue
        shared = difflib.SequenceMatcher(None, spelling(right[-length:]), spelling(left[:length]),
                                        autojunk=False).ratio()
        if shared < .52 or length > overlap + 1:
            continue
        merged = spelling(right + left[length:])
        score = difflib.SequenceMatcher(None, reference, merged, autojunk=False).ratio()
        best = max(best, (score, length))
    return best[1]


def _coalesce_fragments(lines, full_rows):
    """Use a second reader's whole-row box to corroborate overlapping fragments."""
    result = []
    for line in lines:
        prior = result[-1] if result else None
        if prior and prior.words and line.words and _same_row(prior.box, line.box):
            a, b = prior.box, line.box
            common = _overlap(a, b, 0)
            if common > 0:
                left, right = min(a[0], b[0]), max(a[2], b[2])
                slack = .105 * (right - left)
                whole = next((row for row in full_rows if _same_row(row.box, a)
                              and _same_row(row.box, b)
                              and row.box[0] <= left + slack and row.box[2] >= right - slack), None)
                if whole and common >= .9 * min(a[2]-a[0], b[2]-b[0]):
                    small, large = sorted((prior, line), key=lambda l: l.box[2]-l.box[0])
                    letters = _letters(small.text)
                    similarity = difflib.SequenceMatcher(None, letters, _letters(large.text), autojunk=False)
                    matched = sum(block.size for block in similarity.get_matching_blocks())
                    if letters and matched >= .80 * len(letters):
                        result[-1] = replace(whole, words=_line_words(large), sure=None)
                        continue
                if whole and a[2] > b[2] and a[0] > b[0]:
                    rwords, lwords = _line_words(prior), _line_words(line)
                    expected = max(common * len(rwords) / (a[2]-a[0]), common * len(lwords) / (b[2]-b[0]))
                    shared = _overlapping_words(rwords, lwords, whole.words, expected)
                    if shared:
                        result[-1] = replace(whole, words=rwords + lwords[shared:], sure=None)
                        continue
        result.append(line)
    return result


def _draft_rows(anchor, local):
    """Keep the source of every placed row, including local readings of unread ink."""
    rows = []
    for line in anchor.lines:
        if line.words or not line.box:
            rows.append((line, anchor.reader, False))
            continue
        before = len(rows)
        for reading in local:
            if reading is anchor:
                continue
            for other in reading.lines:
                if (other.words and _same_place(line.box, other.box)
                        and not any(old.words and _same_place(old.box, other.box) for old in anchor.lines)
                        and not any(placed.words and _same_place(placed.box, other.box) for placed, _, _ in rows)):
                    rows.append((other, reading.reader, True))
        if len(rows) == before:
            rows.append((line, anchor.reader, False))
    # Sometimes the anchor misses the entire row, including its box. Keep a
    # second local reader's measured row between its scan neighbours.
    for reading in local:
        if reading is anchor:
            continue
        for line in reading.lines:
            if not line.box or line.kind not in ('text', 'verse', 'footnote') or len(line.words) < 2:
                continue
            neighbours = [(i, other.box) for i, (other, _, _) in enumerate(rows) if other.words and other.box
                          and _overlap(other.box, line.box, 0) >= .55 * min(other.box[2]-other.box[0],
                                                                            line.box[2]-line.box[0])]
            if any(_placed_row_overlap(box, line.box) for _, box in neighbours):
                continue
            if covered_by_rows(line.box, [box for _, box in neighbours]):
                continue
            before = [i for i, box in neighbours if box[3] <= line.box[1]]
            after = [i for i, box in neighbours if box[1] >= line.box[3]]
            if before and after and max(before) < min(after):
                rows.insert(min(after), (line, reading.reader, True))
    has_folio = any(line.kind == 'page_number' for line, _, _ in rows)
    if not has_folio or any(review for _, _, review in rows):
        # A folio seen by another local reader still has its own place.
        for reading in local:
            if reading is anchor:
                continue
            for line in reading.lines:
                if (line.kind not in ('page_number', 'running_head') or not line.words or not line.box
                        or any(_same_place(old.box, line.box) for old, _, _ in rows)
                        or not has_folio and line.kind != 'page_number' and not any(
                            other.kind == 'page_number' and _same_row(other.box, line.box) for other in reading.lines)):
                    continue
                key = (line.box[1], -line.box[2])
                index = next((i for i, (old, _, _) in enumerate(rows)
                              if old.box and (old.box[1], -old.box[2]) > key), len(rows))
                rows.insert(index, (line, reading.reader, True))
    unread = [line.box for reading in local if reading is not anchor
              for line in reading.lines if not line.words and line.box]
    return [(line, reader, review or any(
                line.box and _placed_row_overlap(line.box, box)
                and _overlap(line.box, box, 0) >= .8 * (line.box[2] - line.box[0])
                for box in unread))
            for line, reader, review in rows]


_FOLIO = re.compile(r"""(?:\d{1,4}|[א-ת]['׳]|[א-ת]{1,3}["״][א-ת])""")


def _in_row_order(reading, rows):
    """Put a second local reading's rows in the order of the rows it is compared with.

    Words are compared in reading order. On a crowded page the two readers can order the same
    rows differently, and comparing across that would cut some rows and repeat others.
    """
    def shared(a, b):
        common = max(0, _overlap(a, b, 0)) * max(0, _overlap(a, b, 1))
        return common / ((a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - common)

    pairs = sorted(((shared(row.box, line.box), i, j) for j, line in enumerate(reading.lines)
                    if line.box and line.words for i, (row, _, _) in enumerate(rows)
                    if row.box and _same_place(row.box, line.box)), reverse=True)
    places, taken = {}, set()
    for _, i, j in pairs:
        # The boxes of large print can touch the next row, so the closest pair goes first.
        if j not in places and i not in taken:
            places[j] = i
            taken.add(i)
    places = dict(sorted(places.items()))
    order = list(places.values())
    if order == sorted(order):
        return reading
    keys, last = [], -1
    for j in range(len(reading.lines)):
        # A row with no single partner stays behind the row it followed.
        last = places.get(j, last)
        keys.append(last)
    return replace(reading, lines=[reading.lines[j] for j in sorted(range(len(keys)), key=keys.__getitem__)])


def _line_guards(rows, reading, margins, restored_rows, local, expected_folio):
    """Keep margins and recovered scan rows away from unrelated words."""
    partners = margin_partners(reading, margins, local, expected_folio)
    guards = {j: i for i, partner in partners.items()
              for j, line in enumerate(reading.lines) if line is partner}
    texts = [_letters(line.text) for line in reading.lines]
    for i, (line, _, _) in enumerate(rows):
        if i in partners or line.kind not in RESERVED_KINDS or not line.words:
            continue
        exact = [j for j, candidate in enumerate(reading.lines)
                 if j not in guards and candidate.kind == line.kind and candidate.words
                 and _same_place(line.box, candidate.box)]
        if not exact:
            exact = [j for j, text in enumerate(texts) if text == _letters(line.text) and j not in guards]
        if not exact and line.kind == 'page_number':
            candidates = [j for j, candidate in enumerate(reading.lines)
                          if j not in guards and (candidate.kind == 'page_number' or _FOLIO.fullmatch(candidate.text))]
            exact = [j for j in candidates if (j < 2 if i < len(rows)/2 else j >= len(texts)-2)]
        if len(exact) == 1:
            guards[exact[0]] = i
    for i in restored_rows:
        line, _, _ = rows[i]
        for j, candidate in enumerate(reading.lines):
            if j not in guards and candidate.words and (
                    candidate.box and _same_place(line.box, candidate.box)
                    and _placed_row_overlap(line.box, candidate.box)
                    or not candidate.box and texts[j] == _letters(line.text)):
                guards[j] = i
    return guards


def _key_in_line(text, guard):
    letters = _letters(text)
    return letters if guard is None else (guard, letters)


def _insertion_home(slots, at, overflow):
    for side in (range(at-1, -1, -1), range(at, len(slots))):
        for i in side:
            if slots[i]['guard'] is None:
                return slots[i]['line']
    return overflow


def _review_unread(text, local, rows):
    """Turn uncovered scan regions into editable, strong review places."""
    def covers(outer, inner, fraction=.60):
        if not outer:
            return False
        horizontal = max(0, min(outer[2], inner[2]) - max(outer[0], inner[0]))
        vertical = max(0, min(outer[3], inner[3]) - max(outer[1], inner[1]))
        return horizontal * vertical >= fraction * (inner[2]-inner[0]) * (inner[3]-inner[1])

    found = [line.box for line, _, _ in rows if line.words and line.box]
    row_lines = [line for line, _, _ in rows if line.words]
    homes = {id(row): line for (row, _, _), line in zip(rows, text.lines)}
    candidates = [line for reading in local for line in reading.lines
                  if not line.words and line.box
                  and not any(covers(box, line.box) and _placed_row_overlap(box, line.box) for box in found)
                  and not covered_by_rows(line.box, found)]

    def area(box):
        return (box[2] - box[0]) * (box[3] - box[1])

    inline = {}
    tails = []
    marks = []
    for candidate in candidates:
        box = candidate.box
        # Keep one stop for near-contained reports from two readers. A
        # partial overlap can still represent ink outside the larger box.
        if (any(area(other.box) > area(box) and covers(other.box, box, .95) for other in candidates)
                or any(covers(other, box) for other in marks)):
            continue
        owner = inline_owner(box, row_lines)
        if owner is not None:
            row, leading = owner
            token = Token(f't-inline-{len(marks)}', '', [Choice('', [])],
                          'soft', 'missing', box, exact=not leading, review_cause='omission')
            home = homes[id(row)]
            if leading:
                home.tokens.insert(0, token)
            else:
                tails.append((home, token))
            inline[box] = token
            marks.append(box)
            continue
        line = next((line for line in text.lines if not line.tokens and line.box == box), None)
        if line is None:
            line = TextLine(f'l-unread-{len(marks)}', kind=candidate.kind, box=box,
                            paragraph=candidate.paragraph, note=candidate.note)
            index = next((i for i, prior in enumerate(text.lines) if prior.box and
                          (prior.box[1], -prior.box[2]) > (box[1], -box[2])), len(text.lines))
            text.lines.insert(index, line)
        line.tokens.append(Token(f't-unread-{len(marks)}', '', [Choice('', [])],
                                 'strong', 'unread_line', box))
        marks.append(box)
    return inline, tails


def _local_peer_rows(rows, slots, representative):
    """Recover a measured peer row between two rows the leading reader matched."""
    row_slots = defaultdict(list)
    for slot in slots:
        row_slots[slot['line']].append(slot['values'])

    def matched(i):
        _, reader, _ = rows[i]
        return sum(reader in vals and representative in vals
                   and _letters(vals[reader][1]) == _letters(vals[representative][1])
                   for vals in row_slots[i]) >= 2

    return {
        i for i, (line, reader, _) in enumerate(rows[1:-1], 1)
        if reader != representative and line.kind in ('text', 'verse') and line.box
        and len(line.words) >= 2 and all(word.exact and word.box for word in line.words)
        and len(row_slots[i]) == len(line.words)
        and all(set(vals) == {reader} for vals in row_slots[i])
        and rows[i - 1][0].box and rows[i + 1][0].box
        and rows[i - 1][0].box[1] < line.box[1] < rows[i + 1][0].box[1]
        and matched(i - 1) and matched(i + 1)
    }


def _corroborated(readings, read, key):
    values = defaultdict(set)
    for reading in readings:
        value = key(read(reading.reader))
        if value:
            values[value].add(reading.family)
    shared = [value for value, families in values.items() if len(families) > 1]
    return shared[0] if len(shared) == 1 else None


def _english_rows(lines) -> set[int]:
    """The rows with a run of English. The first and the last words of a quotation can stand in the row before and after it."""
    found = {i for i, line in enumerate(lines) if english_row(word.text for word in line.words)}
    return found | {i + step for i in found for step in (-1, 1)}


def _without_metre(reading):
    if reading.family == 'heocr':
        return reading
    symbols = frozenset('˘◡⏑-‐‑–—−')
    lines = []
    for line in reading.lines:
        compact = ''.join(_form(line.text).split())
        if not line.box and compact and set(compact) <= symbols:
            continue
        lines.append(line)
    return replace(reading, lines=lines)


def decide(page: str, readings: dict[str, Reading], print: Print, weights: Weights,
           current: PageText | None = None, *, expected_folio: int | None = None) -> PageText:
    readings = single_quotes({key: _without_metre(reading) for key, reading in readings.items()})
    ordered = _lead({k: r for k, r in readings.items() if r.status == 'ok' and any(l.words or (r.family == 'heocr' and l.box) for l in r.lines)})
    if not ordered:
        return merge_current(PageText(page), current) if current is not None else PageText(page)
    ordered = local_folios(ordered, expected_folio)
    local = [r for r in ordered if r.family == 'heocr']
    boxed_verse = print == 'pointed' and len(local) == len(ordered)
    cloud_rows = [_row_letters(line.text) for r in ordered if r.family != 'heocr' for line in r.lines
                  if print == 'pointed' or line.kind == 'verse']
    if local and (len(local) > 1 or cloud_rows or boxed_verse):
        merged = {}
        for r in local:
            peers = [other for other in local if other is not r]
            aligned = r
            for other in peers:
                aligned = restore_local_margins(aligned, other)
            peer_rows = [line for other in peers for line in other.lines if line.words]
            lines = _join_cloud_fragments(aligned.lines, cloud_rows)
            lines = _coalesce_fragments(_restore_fragment_order(lines, peer_rows), peer_rows)
            if boxed_verse:
                lines = order_boxed_verse(lines)
            merged[r.reader] = replace(aligned, lines=lines)
        ordered = [merged.get(r.reader, r) for r in ordered]
        local = [merged[r.reader] for r in local]
    with_words = [r for r in ordered if any(line.words for line in r.lines)]
    boxed = [r for r in with_words if r.family == 'heocr']
    anchor = (max(boxed, key=lambda r: (sum(w.box is not None for line in r.lines for w in line.words),
                                        r.reader == 'heocr-n2'))
              if boxed else (with_words or ordered)[0])
    # Each slot holds each reader's text and its original word objects.
    rows = _draft_rows(anchor, local) if anchor in local and len(local) > 1 else [
        (line, anchor.reader, False) for line in anchor.lines]
    margins = protected_margin_rows(rows) if anchor in local else {}
    restored_rows = {i for i, (line, reader, review) in enumerate(rows)
                     if review and reader != anchor.reader and line.kind not in RESERVED_KINDS}
    guarded = set(margins) | restored_rows | {i for i, (line, _, _) in enumerate(rows) if line.kind in RESERVED_KINDS}
    first_body = next((i for i, (line, _, _) in enumerate(rows) if i not in guarded and line.words), None)
    slots = []
    for li, (line, reader, _) in enumerate(rows):
        words = _line_words(line)
        groups = [words] if line.kind in RESERVED_KINDS and words else [[word] for word in words]
        for group in groups:
            slots.append({'line': li, 'guard': li if li in guarded else None,
                          'values': {reader: (group, ' '.join(w.text for w in group))},
                          'cloud_lines': set(), 'local_boxes': set()})
    for reading in ordered:
        if reading is anchor:
            continue
        if reading.family != 'heocr':
            reading = split_cloud_margins(reading, margins, local, _letters, expected_folio)
            reading = reconcile_cloud_rows(reading, rows, _letters)
        elif anchor in local:
            reading = _in_row_order(reading, rows)
        guards = _line_guards(rows, reading, margins, restored_rows, local, expected_folio)
        indexed_words = []
        for li, line in enumerate(reading.lines):
            words = _line_words(line)
            if words and li in guards and rows[guards[li]][0].kind in RESERVED_KINDS:
                words = [replace(words[0], text=line.text, box=line.box, exact=False)]
            indexed_words.extend((li, word) for word in words)
        words = [word for _, word in indexed_words]
        old = slots
        slots = []
        before = [_key_in_line(next(iter(s['values'].values()))[1], s['guard']) for s in old]
        after = [_key_in_line(w.text, guards.get(li)) for li, w in indexed_words]
        for a, b, c, d in _align_keys(before, after):
            if b > a:
                slot = copy.deepcopy(old[a])
                for extra in old[a+1:b]:
                    slot['cloud_lines'].update(extra['cloud_lines'])
                    slot['local_boxes'].update(extra['local_boxes'])
                    for rid, (ws, value) in extra['values'].items():
                        prev, pv = slot['values'].get(rid, ([], ''))
                        slot['values'][rid] = (prev + ws, (pv + ' ' + value).strip())
            else:
                guard = guards.get(indexed_words[c][0])
                slot = {'line': guard if guard is not None else _insertion_home(old, a, len(rows)), 'guard': guard,
                        'values': {}, 'cloud_lines': set(), 'local_boxes': set()}
            if d > c:
                slot['values'][reading.reader] = (words[c:d], ' '.join(w.text for w in words[c:d]))
                if reading.family == 'gemini':
                    slot['cloud_lines'].update((reading.reader, li) for li, _ in indexed_words[c:d])
                elif reading.family == 'heocr':
                    slot['local_boxes'].update(reading.lines[li].box for li, _ in indexed_words[c:d]
                                               if reading.lines[li].box)
            slots.append(slot)
        if guarded:
            # Insertions assigned past a guarded margin belong after it in reading order.
            slots.sort(key=lambda slot: slot['line'])
    text = PageText(page=page, readings=[r.reader for r in ordered])
    if any(slot['line'] == len(rows) for slot in slots):
        rows.append((Line(), anchor.reader, False))
    anchor_lines = [TextLine(f'l{i}', [], l.kind, l.box, l.paragraph, l.note) for i, (l, _, _) in enumerate(rows)]
    text.lines = anchor_lines.copy()
    inline, tails = _review_unread(text, local, rows)
    recovered = (place_cloud_lines(text.lines, anchor_lines, slots, [reader for _, reader, _ in rows])
                 if anchor in local else {})
    accuracy = {r.reader: _score(r.reader, 'letters', weights, print) for r in ordered}
    representatives = {}
    for r in ordered:
        family = r.family
        if family not in representatives or accuracy[r.reader] > accuracy[representatives[family]]:
            representatives[family] = r.reader
    text.reader_families = list(representatives)
    has_paste_and_api = 'gemini-pasted' in accuracy and 'gemini' in accuracy
    # Both local engines can disagree, even though heocr still has one family vote.
    local_voices = {r.reader for r in local if any(line.words for line in r.lines)}
    two_local = {'heocr', 'heocr-n2'} <= local_voices
    peer_rows = _local_peer_rows(rows, slots, representatives['heocr']) if two_local and len(ordered) == 2 else set()
    n2_only = len(ordered) == 1 and ordered[0].reader == 'heocr-n2'
    unread_boxes = {r.reader: [line.box for line in r.lines if not line.words and line.box] for r in local}
    english = _english_rows([row for row, _, _ in rows])
    review = []
    for index, slot in enumerate(slots):
        vals = slot['values']
        if inline:
            vals = recover_inline(vals, inline)
            if not vals:
                continue
        rank = None
        warning = ''
        cause = ''
        line, cloud_readers = recovered.get(index, (anchor_lines[slot['line']], None))
        _, row_reader, review_row = rows[slot['line']]
        review_row = (review_row or slot['line'] in peer_rows) and cloud_readers is None
        scoped = cloud_readers if cloud_readers is not None else (vals.keys() if slot['guard'] is not None else None)
        if scoped is None:
            # A boxed local word may already be in the right line. A second
            # local engine's explicit unread region does not vote to erase it.
            anchor_words = vals.get(row_reader, ([], ''))[0]
            position = next((w.box for w in anchor_words if w.box), line.box if anchor_words else None)
            absent = {reader for reader, boxes in unread_boxes.items()
                      if reader not in vals and any(_covered(position, box) for box in boxes)}
            if absent:
                scoped = accuracy.keys() - absent
        readers = ordered if scoped is None else [r for r in ordered if r.reader in scoped]
        choices = []
        for r in readers:
            val = vals.get(r.reader, ([], ''))[1]
            choice = next((c for c in choices if c.text == val), None)
            if choice is None:
                choice = Choice(val, [])
                choices.append(choice)
            choice.readers.append(r.reader)
        def read(reader):
            return vals.get(reader, ([], ''))[1]

        # A whole unread region supplies no local vote. Among the cloud
        # readers, only engines that read part of this line can omit a word.
        selected = representatives
        if scoped is not None:
            selected = {}
            for r in readers:
                if r.family not in selected or accuracy[r.reader] > accuracy[selected[r.family]]:
                    selected[r.family] = r.reader
        votes = {family: (read(reader), reader) for family, reader in selected.items()}
        families = votes.keys()
        paste_conflict = (has_paste_and_api
                          and (scoped is None or {'gemini', 'gemini-pasted'} <= scoped)
                          and _form(read('gemini-pasted')) != _form(read('gemini')))
        if paste_conflict and len(votes) > 1:
            deciding_votes = [vote for family, vote in votes.items() if family != 'gemini']
        else:
            deciding_votes = list(votes.values())
        if families == {'gemini', 'heocr'}:
            winner = max(deciding_votes, key=lambda vote: accuracy[vote[1]])[0]
        else:
            groups = defaultdict(float)
            ranked = sorted(deciding_votes, key=lambda vote: accuracy[vote[1]], reverse=True)
            for value, reader in ranked:
                confidence = accuracy[reader]
                groups[_letters(value)] += confidence / max(1 - confidence, .01)
            best = max(groups, key=groups.get)
            winner = next(value for value, _ in ranked if _letters(value) == best)
            if print != 'pointed':
                # Prefer an actually read pointed form among votes with the same letters.
                pointed = [(v, r) for v, r in ranked if _letters(v) == best and v != best]
                if pointed:
                    winner = max(pointed, key=lambda vote: _score(vote[1], 'points', weights, print))[0]
        if len(families) == len(deciding_votes) == 2 and not paste_conflict:
            winner = prefer_known(winner, deciding_votes, accuracy)
        if line.kind == 'page_number' and not paste_conflict:
            confirmed = _corroborated(readers, read, folio_value)
            if expected_folio is not None:
                confirmed = next((value for r in readers
                                  if (value := folio_value(read(r.reader))) is not None
                                  and int(value) == expected_folio), confirmed)
            if confirmed is not None:
                preferred = max((r for r in readers if folio_value(read(r.reader)) == confirmed),
                                key=lambda r: (r.family == 'heocr', accuracy[r.reader]))
                winner = read(preferred.reader)
        elif margins and slot['line'] == first_body and not winner and not paste_conflict:
            confirmed = _corroborated(readers, read, _letters)
            if confirmed:
                winner = next(read(r.reader) for r in readers if _letters(read(r.reader)) == confirmed)
        if review_row and read(row_reader):
            winner = read(row_reader)
        if print == 'pointed' and winner:
            # Keep the chosen letters and compare the readers' pointing.
            letters = _letters(winner)
            forms = [(read(r.reader), r.reader) for r in readers
                     if not (paste_conflict and len(votes) > 1 and r.family == 'gemini')
                     and read(r.reader)]
            winner = _pointed_word(winner, letters, forms, weights)
            winner = vote_niqqud(winner, forms, weights)
            if not paste_conflict:
                winner = _boxed_punctuation(winner, vals)
        winner = next((c.text for c in choices if '„' in c.text and _straight(c.text) == _straight(winner)), winner)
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
            single_voice = len(families) == 1 and (cloud_readers is not None or not two_local)
            if single_voice and winner:
                displayed = [w for words, value in vals.values() if value == winner for w in words]
                confidence = weakest(displayed)
                if n2_only and len(displayed) == 1:
                    rank = n2_margin(displayed[0])
                label = line.kind == 'page_number' or (line.kind == 'footnote' and winner == line.note)
                warning = doubt(winner, confidence, label=label, english=slot['line'] in english)
                evidence = word_evidence(winner, label=label, english=slot['line'] in english) if warning else ''
                missing_points = (print == 'pointed' and not label and len(_letters(winner)) > 1
                                  and any('א' <= letter <= 'ת' for letter in winner) and not _has_niqqud(winner))
                if missing_points and not warning:
                    warning = 'soft'
                obvious = evidence == 'signs' or print == 'pointed' and (evidence == 'unknown' or missing_points)
                if (rank is None or obvious) and warning and (not mark or warning == 'strong'):
                    mark, why = warning, why or 'one_family'
                    cause = ('signs' if evidence == 'signs' else
                             'points' if missing_points else
                             'confidence' if confidence is not None and confidence < SOFT_CONFIDENCE else 'vocabulary')
        # Agreement between local engines can still hide missing points or
        # malformed letters. Never manufacture a pointed form from a guess.
        if (not mark and winner and line.kind != 'page_number'
                and not (line.kind == 'footnote' and winner == line.note)):
            signs = {re.sub(r"""[^־–—׳״'"-]""", '', _straight(choice.text)) for choice in choices if choice.readers}
            if len(signs) > 1:
                mark, why, cause = 'soft', 'checkSigns', 'punctuation'
            elif two_local and len(families) == 1 and word_evidence(winner, english=slot['line'] in english) == 'signs':
                mark, why, cause = 'strong', 'one_family', 'signs'
            elif print == 'pointed' and families == {'heocr'} and len(re.findall('[א-ת]', winner)) >= 2 and not _has_niqqud(winner):
                mark, why, cause = 'soft', 'checkPoints', 'points'
        if review_row and winner:
            mark, why = 'strong', why or 'missing'
        if line.kind == 'page_number' and expected_folio is not None and (value := folio_value(winner)):
            if int(value) != expected_folio:
                mark, why, cause = mark or 'soft', why or 'letters', cause or 'confidence'
        source_words = vals.get(row_reader, ([], ''))[0]
        if cloud_readers is not None:
            source_words = [w for r in local for w in vals.get(r.reader, ([], ''))[0] if w.box]
            if line.box is None and not source_words:
                why, mark = why or 'extra', mark or 'soft'
        box = source_words[0].box if source_words else None
        if line.kind == 'page_number' and box is None:
            box = line.box
        exact = bool(source_words and source_words[0].exact)
        if not winner and box and exact and line.kind not in RESERVED_KINDS:
            # A measured word is a reading of this ink, even when another
            # reader omitted it. Let the proofreader review the word itself.
            winner = ' '.join(word.text for word in source_words)
            mark, why, cause = 'soft', 'missing', 'omission'
            choices.sort(key=lambda choice: choice.text != winner)
        n2_words = vals.get('heocr-n2', ([], ''))[0]
        if all(choice.text != winner for choice in choices):
            # Reader IDs belong to the original readings.
            choices.insert(0, Choice(winner))
        if len(n2_words) == 1:
            word = n2_words[0]
            # A review is for this exact reading only. Mark it before selecting the
            # general quota so it cannot take another word's place in that queue.
            if (print == 'pointed' and word.check_points is True and word.text == winner
                    and _has_niqqud(winner) and not mark and line.kind != 'page_number'
                    and not (line.kind == 'footnote' and winner == line.note)):
                if warning == 'strong':
                    mark, why, cause = 'strong', 'one_family', 'confidence'
                else:
                    mark, why, cause = 'soft', 'reviewVowels', 'points'
            alternative = word.alternative
            if alternative and all(_form(c.text) != _form(alternative) for c in choices):
                choices.append(Choice(alternative))
        if mark and not cause:
            values = [_letters(choice.text) for choice in choices if choice.readers]
            cause = 'omission' if not values or '' in values or why in ('missing', 'extra') else format_cause(values)
        token = Token(f't{index}', winner, choices, mark, why, box, exact, review_cause=cause)
        if rank is not None:
            review.append((rank, index, token, warning))
        line.tokens.append(token)
    for line, token in sorted(tails, key=lambda pair: -pair[1].box[2]):
        line.tokens.append(token)
    # Use reading order for ties. Unscored fallback words retain their normal marks.
    # Obvious sign marks do not consume the confidence budget.
    unresolved = [item for item in review if not item[2].mark]
    for _, _, token, warning in sorted(unresolved)[:len(review) * 6 // 100]:
        token.mark = 'strong' if warning == 'strong' else 'soft'
        token.why = 'one_family'
        token.review_cause = 'confidence'
    if anchor in local:
        for i, ((source, reader, _), line) in enumerate(zip(rows, anchor_lines)):
            if (not source.box or source.kind in RESERVED_KINDS or not any(c.isalpha() for c in source.text)
                    or any(token.text or token.why == 'unread_line' for token in line.tokens)):
                continue
            # A preferred reading can omit every word on a measured scan
            # row. Keep the local alternatives visible, or leave the box.
            for token in line.tokens:
                choice = next((c for c in token.choices if c.text and reader in c.readers), None)
                if choice is not None:
                    token.text, token.mark, token.why = choice.text, 'strong', 'missing'
                    token.review_cause = 'omission'
                    token.choices.remove(choice)
                    token.choices.insert(0, choice)
            if not any(token.text for token in line.tokens):
                line.tokens.append(Token(f't-row-unread-{i}', '', [Choice('', [])], 'strong', 'unread_line', source.box))
    typed = []
    if current is not None and current.shaped and current.page == page:
        for line in current.lines:
            words = [token for token in line.tokens if token.text]
            if words and all(token.by == 'user' for token in words):
                typed.append(line.box)
    restored = {id(line) for line, _ in recovered.values()}
    for line in text.lines:
        from_unread = id(line) in restored or (typed and any(_covered(line.box, box)
                                                  for boxes in unread_boxes.values() for box in boxes))
        if from_unread and any(covers_word_line(box, line.box) for box in typed):
            line.tokens.clear()  # A typed-in line already occupies this box.
        elif id(line) in restored and line.box:
            box_cloud_words(line)
    text.lines[:] = [line for line in text.lines if line.tokens or not line.box]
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
    if print == 'pointed':
        keep_note_references(text.lines, _form)
        if weights.point_evidence:
            _apply_checked_points(text, weights)
    if current is not None:
        text = merge_current(text, current)
    set_review_priorities(text)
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
    """A line written or pasted whole (points and all). Unchanged words stay; a word changed in its place keeps its
    place on the scan and its readings; words that went stay as empty places, so that the page still counts them."""
    from uuid import uuid4
    from heocr_proofreader.editing import clean

    text = copy.deepcopy(text)
    here = next(x for x in text.lines if x.id == line)
    old, words = [t for t in here.tokens if t.text or t.by != 'user'], clean(new).split()
    tokens = []
    for op, a, b, c, d in difflib.SequenceMatcher(None, [t.text for t in old], words, autojunk=False).get_opcodes():
        if op == 'equal':
            tokens.extend(old[a:b])
            continue
        if op == 'replace' and b - a == d - c:
            for token, word in zip(old[a:b], words[c:d]):
                token.flagged = token.flagged or bool(token.mark)
                token.text, token.settled_by, token.review_source = word, 'word', None
                tokens.append(token)
            continue
        # Words written in place of others are counted through the words they replace (``editing.page_stats``).
        instead = op == 'replace'
        left = old[a-1].box if a else None
        right = old[b].box if b < len(old) else None
        for index in range(c, d):
            fraction = (index-c+1) / (d-c+1)
            box = tuple(x + (y-x)*fraction for x, y in zip(left, right)) if left and right else left or right
            tokens.append(Token(id='t-' + uuid4().hex, text=words[index], box=box, flagged=instead))
        for token in old[a:b]:
            token.flagged = token.flagged or bool(token.mark)
            token.text, token.settled_by, token.review_source = '', 'deleted', None
            tokens.append(token)
    for token in tokens:
        token.by, token.mark = 'user', ''
        if token.text:
            token.why = ''
    # A word removed before stays where it was: at the end of the line a later reading would not find it, and would bring it back.
    for n, token in enumerate(here.tokens):
        if not token.text and not any(token is kept for kept in tokens):
            at = next((k for k, kept in enumerate(tokens) if n and kept is here.tokens[n-1]), -1)
            tokens.insert(at + 1, token)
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


def check_weights(final: PageText, prior: PageText, learned: PageText) -> list[int] | None:
    """Score competing votes on checked words before that page teaches either vote."""
    if _form(prior.text) == _form(learned.text):
        return None
    if all(token.by == 'user' for token in final.tokens()):
        # A whole-page check also tells us which splits and omissions were
        # wrong, including lines the proofreader had to supply by hand.
        expected = final.text.split()
        keys = [_row_letters(word) for word in expected]

        def errors(draft):
            tokens = list(draft.tokens())
            observed = [token.text or next((choice.text for choice in token.choices if choice.text), '')
                        for token in tokens]
            wrong = 0
            for a, b, c, d in _align_keys(keys, [_row_letters(word) for word in observed]):
                wanted = ' '.join(expected[a:b])
                actual = ' '.join(token.text for token in tokens[c:d] if token.text)
                if (_row_letters(wanted) or _row_letters(actual)) and _form(wanted) != _form(actual):
                    wrong += 1
            return wrong

        return [errors(prior), errors(learned)]

    earlier = {token.id: _form(vote.text) for token, vote in matched_slots(final, prior) if token.by == 'user'}
    errors = [0, 0]
    for token, vote in matched_slots(final, learned):
        old, new = earlier.get(token.id), _form(vote.text)
        if old is not None and old != new:
            expected = _form(token.text)
            errors[0] += old != expected
            errors[1] += new != expected
    return errors if any(errors) else None


def learn(weights: Weights, print: Print, readings: dict[str, Reading], final: PageText) -> Weights:
    weights = copy.deepcopy(weights)
    readers = {reader for reader, reading in readings.items() if reading.status == 'ok'}
    # Keep the historical letter counts in the book for existing callers and
    # readback. The Session only votes with evidence from checked point slots.
    for token in final.tokens():
        choices = [c for c in token.choices if c.readers]
        letters = {_letters(c.text) for c in choices}
        if len(letters) > 1:
            for choice in choices:
                for reader in choice.readers:
                    if reader in readers:
                        count = weights.letters.setdefault(print, {}).setdefault(reader, [0, 0])
                        count[0] += _letters(choice.text) == _letters(token.text)
                        count[1] += 1
    if print == 'pointed':
        counts, pairs = checked_point_counts(final.tokens(), readers)
        for reader, (right, asked) in counts.items():
            count = weights.point_evidence.setdefault(print, {}).setdefault(reader, [0, 0])
            count[0] += right
            count[1] += asked
        for pair in sorted(pairs):
            weights.point_pairs[pair] = weights.point_pairs.get(pair, 0) + 1
    return weights
