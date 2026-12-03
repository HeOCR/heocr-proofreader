"""Carry proofreader work over to a newly aligned page."""

from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from difflib import SequenceMatcher
from itertools import count
from unicodedata import combining, normalize

from heocr_proofreader.model import PageText, Token

SIGNS = str.maketrans({'״': '"', '׳': "'", '־': '-'})


def _key(token: Token) -> str:
    word = token.choices[0].text if token.choices else token.text
    return ''.join(c for c in normalize('NFD', word.translate(SIGNS)) if not combining(c))


def _ids(prefix, taken):
    for number in count():
        candidate = f'{prefix}{number}'
        if candidate not in taken:
            yield candidate


def merge_current(draft: PageText, current: PageText) -> PageText:
    """Update a fresh draft using earlier tokens and their order on the page."""
    if current.page != draft.page:
        return draft
    if not draft.lines:
        return deepcopy(current)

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
    return draft


def _keep_line(line, prior):
    line.id = prior.id
    line.starts = prior.starts
    if prior.by == 'user':
        line.by = prior.by
        line.kind = prior.kind
        line.note = prior.note
