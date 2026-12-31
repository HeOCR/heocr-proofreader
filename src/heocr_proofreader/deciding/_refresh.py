"""Carry proofreader work over to a newly aligned page."""

from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from difflib import SequenceMatcher
from itertools import count
from unicodedata import combining, normalize

from heocr_proofreader.model import PageText, TextLine, Token

SIGNS = str.maketrans({'״': '"', '׳': "'", '־': '-'})


def _key(token: Token) -> str:
    word = token.choices[0].text if token.choices else token.text
    return ''.join(c for c in normalize('NFD', word.translate(SIGNS)) if not combining(c))


def _ids(prefix, taken):
    for number in count():
        candidate = f'{prefix}{number}'
        if candidate not in taken:
            yield candidate


def matched_slots(current: PageText, draft: PageText):
    """Match the same reader evidence independently of the winning word."""
    def key(token):
        return tuple(sorted((reader, choice.text) for choice in token.choices for reader in choice.readers))

    old, new = list(current.tokens()), list(draft.tokens())
    old_keys, new_keys = list(map(key, old)), list(map(key, new))
    matcher = SequenceMatcher(None, old_keys, new_keys, autojunk=False)
    for a, b, size in matcher.get_matching_blocks():
        for offset in range(size):
            if old_keys[a + offset]:
                yield old[a + offset], new[b + offset]


def refresh_weights(draft: PageText, current: PageText) -> PageText:
    """Update votes in place on a copy, using only matching untouched slots."""
    text = deepcopy(current)
    noted = {note.token for note in text.notes}
    for token, fresh in matched_slots(text, draft):
        if token.by == 'user' or token.looked or token.id in noted:
            continue
        token.sup = _raised(token, fresh)
        token.text, token.choices = fresh.text, deepcopy(fresh.choices)
        token.mark, token.why, token.review_cause = fresh.mark, fresh.why, fresh.review_cause
        token.review_source = fresh.review_source
    return text


def merge_current(draft: PageText, current: PageText) -> PageText:
    """Update a fresh draft using earlier tokens and their order on the page."""
    if current.page != draft.page:
        return draft
    if not draft.lines:
        return deepcopy(current)
    if current.shaped:
        return _merge_shaped(draft, current)

    old = [(line, token) for line, row in enumerate(current.lines) for token in row.tokens]
    new = [(line, token) for line, row in enumerate(draft.lines) for token in row.tokens]
    # Insertions made by hand have no OCR slot. Keep them between matched places.
    anchors = [i for i, (_, token) in enumerate(old) if token.by != 'user' or token.choices]
    matcher = SequenceMatcher(None, [_key(old[i][1]) for i in anchors], [_key(t) for _, t in new], autojunk=False)
    old_to_new = {}
    for _, a, b, c, d in matcher.get_opcodes():
        old_to_new.update(zip(anchors[a:b], range(c, d)))

    attached_notes = {note.token for note in current.notes}
    additions = defaultdict(list)
    line_overlap = Counter()
    pending = []
    token_ids = _ids('t', {t.id for _, t in old})
    new_tokens = [replace(token, id=next(token_ids)) for _, token in new]
    for i, (old_line, prior) in enumerate(old):
        if i in old_to_new:
            j = old_to_new[i]
            line_overlap[old_line, new[j][0]] += 1
            if prior.by == 'user':
                new_tokens[j] = deepcopy(prior)
            else:
                new_tokens[j].id = prior.id
                new_tokens[j].sup = _raised(prior, new_tokens[j])
                new_tokens[j].looked = prior.looked and (prior.text, prior.why) == (new_tokens[j].text, new_tokens[j].why)
            additions[j].extend(pending)
            pending = []
        elif prior.by == 'user':
            pending.append(deepcopy(prior))
        elif prior.id in attached_notes:
            # The note keeps its target even when that word is gone.
            pending.append(replace(deepcopy(prior), text='', mark='', why=''))

    counts = [len(line.tokens) for line in draft.lines]
    for line in draft.lines:
        line.tokens = []
    for j, (line, _) in enumerate(new):
        draft.lines[line].tokens.extend(additions.get(j, ()))
        draft.lines[line].tokens.append(new_tokens[j])
    tail_line = new[-1][0] if new else len(draft.lines)-1
    draft.lines[tail_line].tokens.extend(pending)

    # A late reading can insert or split a line. Use token overlap to move
    # the old ID and edits. If lines join, give an edited line first claim.
    edited = {i for i, line in enumerate(current.lines) if line.by == 'user' or line.starts is not None}
    line_matches = sorted(line_overlap, key=lambda pair: (pair[0] in edited, line_overlap[pair]), reverse=True)
    assigned_old, assigned_new = set(), set()
    for i, j in line_matches:
        if i in assigned_old or j in assigned_new:
            continue
        _keep_line(draft.lines[j], current.lines[i])
        assigned_old.add(i)
        assigned_new.add(j)
    for i in range(min(len(current.lines), len(draft.lines))):
        if i not in assigned_old and i not in assigned_new and counts[i] == 0:
            _keep_line(draft.lines[i], current.lines[i])
            assigned_old.add(i)
            assigned_new.add(i)
    line_ids = _ids('l', {line.id for line in current.lines})
    for j, line in enumerate(draft.lines):
        if j not in assigned_new:
            line.id = next(line_ids)

    draft.notes = deepcopy(current.notes)
    draft.revision = current.revision
    draft.repeat_answers = current.repeat_answers.copy()
    draft.pictures = deepcopy(current.pictures)
    return draft


def _raised(prior, fresh) -> list[list[int]]:
    """The letters the proofreader raised, when the word is still the same; other letters have other places."""
    return deepcopy(prior.sup if prior.text == fresh.text else fresh.sup)


def _keep_line(line, prior):
    line.id = prior.id
    line.starts = prior.starts
    line.frame, line.frame_align = prior.frame, prior.frame_align
    if prior.by == 'user':
        line.by = prior.by
        line.kind = prior.kind
        line.note = prior.note


def _merge_shaped(draft: PageText, current: PageText) -> PageText:
    """The proofreader made these lines. A new draft brings words, choices and marks into them, and whole lines that nobody had."""
    text = deepcopy(current)
    text.readings, text.reader_families = draft.readings, draft.reader_families
    filled = [line.box for line in text.lines if line.box and any(t.by == 'user' and t.text for t in line.tokens)]
    old = [(line, token) for line in text.lines for token in line.tokens]
    new = [(line, token) for line in draft.lines for token in line.tokens
           if not (token.why == 'unread_line' and not token.text and any(_covered(line.box, box) for box in filled))]
    old_keys, new_keys = [_key(t) for _, t in old], [_key(t) for _, t in new]
    # First the places that were read, each with the same word: a word the proofreader wrote beside its twin ("very, very"
    # where one was read) must not take the twin's place, or the twin would go.
    read = [i for i, (_, token) in enumerate(old) if token.choices or token.by != 'user']
    matched: dict[int, int] = {}  # old place -> new place
    matcher = SequenceMatcher(None, [old_keys[i] for i in read], new_keys, autojunk=False)
    for a, c, size in matcher.get_matching_blocks():
        matched.update(zip(read[a:a + size], range(c, c + size)))
    gaps = [(-1, -1), *matched.items(), (len(old), len(new))]
    for (i, j), (i_end, j_end) in zip(gaps, gaps[1:]):
        matcher = SequenceMatcher(None, old_keys[i + 1:i_end], new_keys[j + 1:j_end], autojunk=False)
        for op, a, b, c, d in matcher.get_opcodes():
            a, b, c, d = a + i + 1, b + i + 1, c + j + 1, d + j + 1
            # A word that only the proofreader has goes with the same word, or with one that stands exactly in its place.
            slots = range(a, b) if op == 'equal' or b - a == d - c else [k for k in range(a, b) if old[k][1].choices or old[k][1].by != 'user']
            matched.update(zip(slots, range(c, d)))
    back = {j: i for i, j in matched.items()}
    noted = {note.token for note in text.notes}
    known = {id(new[j][0]) for j in back}  # the draft's lines that are here already, at least in part
    measured = any(line.box for line in current.lines)
    line_ids, token_ids = _ids('l', {line.id for line in text.lines}), _ids('t', {t.id for _, t in old})

    for i, (line, token) in enumerate(old):
        if i in matched:
            fresh = new[matched[i]][1]
            if token.by == 'user':
                token.choices = token.choices or fresh.choices
                token.box, token.exact = (fresh.box, fresh.exact) if fresh.box else (token.box, token.exact)
            else:
                at = next(n for n, t in enumerate(line.tokens) if t is token)
                looked = token.looked and (token.text, token.why) == (fresh.text, fresh.why)
                fresh = line.tokens[at] = replace(deepcopy(fresh), id=token.id, looked=looked, sup=_raised(token, fresh))
                old[i] = line, fresh
        elif token.by != 'user':
            if token.id in noted:
                token.text, token.mark, token.why = '', '', ''
            else:
                line.tokens = [t for t in line.tokens if t is not token]

    last: tuple[TextLine | None, Token | None] = (None, None)  # the place after which the next new word goes
    made: dict[int, TextLine] = {}
    for j, (line, token) in enumerate(new):
        if j in back:
            last = old[back[j]]
            continue
        token = replace(deepcopy(token), id=next(token_ids))
        if id(line) in known:
            if not j or new[j - 1][0] is not line:
                # It stands before the first word that is here: at the start of that word's line.
                home = next((old[back[k]][0] for k in range(j, len(new)) if k in back and new[k][0] is line), last[0])
                home.tokens.insert(0, token)
                last = home, token
            else:
                last[0].tokens.insert(next(n for n, t in enumerate(last[0].tokens) if t is last[1]) + 1, token)
                last = last[0], token
            continue
        if id(line) not in made:
            if measured and not line.box:
                continue  # a late machine wrap has no physical row to insert
            fresh = made[id(line)] = replace(deepcopy(line), id=next(line_ids), tokens=[])
            at = next(n for n, x in enumerate(text.lines) if x is last[0]) + 1 if last[0] is not None else 0
            beside = text.lines[at - 1] if at else text.lines[0] if text.lines else None
            fresh.paragraph = beside.paragraph if beside is not None and beside.kind == fresh.kind else -1 - j
            text.lines.insert(at, fresh)
        made[id(line)].tokens.append(token)
        last = made[id(line)], token
    text.lines = [line for line in text.lines if line.tokens]
    return text


def _covered(inner, outer) -> bool:
    """Whether most of a place is inside another, or the other way round."""
    if not inner or not outer:
        return False
    both = max(0, min(inner[2], outer[2]) - max(inner[0], outer[0])) * max(0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    return both >= .5 * min((b[2] - b[0]) * (b[3] - b[1]) for b in (inner, outer))
