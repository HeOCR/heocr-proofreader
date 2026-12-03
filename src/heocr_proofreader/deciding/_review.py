"""Review priorities for places that retain their original readings."""

import re
from dataclasses import dataclass

from heocr_proofreader.deciding._doubt import unpointed, word_evidence


_METRE = frozenset('˘¯⏑⏓⏔⏕◡⌣')
_ORNAMENTS = frozenset('✧✦❧❦⁂─━')
_DASHES = frozenset('-־–—')
MIN_CHECKED = 15
STRONG_RATE = 1 / 4
SOFT_RATE = 1 / 15


@dataclass(frozen=True)
class SlotEvidence:
    margin: float | None = None
    ink: bool = False
    single_n2: bool = False
    recovered_ink: bool = False


def format_cause(letters: list[str]) -> str:
    """Classify a difference after canonical normalization and removal of points."""
    if len(set(letters)) == 1:
        return 'points'
    if len({re.sub(r'[-\s]', '', value) for value in letters}) == 1:
        return 'spacing'
    if len({''.join(c for c in value if c.isalnum()) for value in letters}) == 1:
        return 'punctuation'
    return 'letters'


def ornamental(text: str, line: str) -> bool:
    signs = set(''.join(text.split()))
    row = set(''.join(line.split()))
    return bool(signs and (signs <= _ORNAMENTS or signs & _METRE and signs <= _METRE | _DASHES
                           or signs <= _METRE | _DASHES and row & _METRE and row <= _METRE | _DASHES))


def _letters(text):
    return ''.join(c for c in unpointed(text) if c.isalnum())


def _reader(reader):
    return reader if reader in ('heocr', 'heocr-n2', 'gemini', 'gemini-pasted', 'claude') else 'other'


def _votes(token):
    return {_reader(reader): choice.text for choice in token.choices for reader in choice.readers}


def _pair(values):
    if len(values) == 2:
        a, b = sorted(values)
        if len(a) == len(b):
            changes = [tuple(sorted((left, right))) for left, right in zip(a, b) if left != right]
            if len(changes) == 1:
                return ''.join(changes[0])
    return 'other'


def _features(token, line, mode, signal, votes, neighbours):
    cause = token.review_cause or token.why
    if cause == 'omission':
        cause = 'extra' if token.why == 'extra' else 'missing'
    elif cause == 'split':
        cause = 'spacing'
    elif not token.mark and signal.single_n2:
        cause = 'confidence'
    if cause == 'missing' and signal.recovered_ink:
        cause = 'unread_ink'
    elif cause == 'confidence' and signal.margin is None:
        cause = 'letter_score'
    compare = _letters if cause in ('letters', 'missing', 'extra') else unpointed
    shown = compare(token.text)
    agree = '+'.join(sorted(reader for reader, value in votes.items() if compare(value) == shown)) or 'none'
    details = []
    if signal.margin is not None:
        margin = 'lt35' if signal.margin < 35 else 'lt70' if signal.margin < 70 else 'ge70'
        details.append(f'n2:{margin}')
    if cause in ('missing', 'extra'):
        absent = {reader for reader, value in votes.items() if not value}
        details.append('absent:' + ('+'.join(sorted(absent)) or 'none'))
        details.append('shown' if token.text else 'empty')
        candidates = {_letters(value) for value in votes.values()} - {''}
        if any(_letters(near.get(reader, '')) in candidates for near in neighbours for reader in absent):
            location = 'shift'
        elif ((line.note and line.note in votes.values()) or not candidates
              or max(map(len, candidates)) <= 2 and (line.kind == 'footnote' or not token.text)):
            location = 'short sign'
        else:
            location = 'ink' if signal.ink else 'unplaced'
        details.append(location)
    elif cause == 'spacing':
        separators = {'hyphen' if '-' in unpointed(value) else 'space' if ' ' in value else 'joined'
                      for value in votes.values() if value}
        details.append('separators:' + '+'.join(sorted(separators)))
    elif cause in ('letters', 'confidence'):
        shown_known = word_evidence(token.text) == ''
        alternate_known = any(value and _letters(value) != _letters(token.text) and word_evidence(value) == ''
                              for value in votes.values())
        details.append(f'vocabulary:{int(shown_known)}{int(alternate_known)}')
        if cause == 'letters':
            pair = _pair({_letters(v) for v in votes.values() if v})
            if pair != 'other':
                details.append('pair:' + pair)
    kind = 'note' if line.kind == 'footnote' else 'margin' if line.kind in ('page_number', 'running_head') else 'body'
    return cause, str(mode), agree, (kind, *details)


def review_features(text, mode, evidence):
    """Describe candidates before changing their severity, in stable token order."""
    for line in text.lines:
        observed = ' '.join(token.text or next((c.text for c in token.choices if c.text), '')
                            for token in line.tokens)
        votes = [_votes(token) for token in line.tokens]
        for i, token in enumerate(line.tokens):
            signal = evidence.get(token.id, SlotEvidence())
            if not token.mark and not signal.single_n2:
                continue
            forms = {choice.text for choice in token.choices if choice.text and choice.readers}
            if token.text:
                forms.add(token.text)
            if forms and all(ornamental(form, observed) for form in forms):
                yield token, ('ornament', str(mode), '', ())
                continue
            adjacent = [votes[j] for j in (i - 1, i + 1) if 0 <= j < len(votes)]
            yield token, _features(token, line, mode, signal, votes[i], adjacent)


def rate_keys(features):
    """Back off from reader agreement and evidence to broader checked kinds."""
    cause, mode, agree, evidence = features
    yield (cause, mode, agree, *evidence)
    for prefix in ((cause, mode, agree), (cause, mode)):
        for detail in reversed(evidence):
            yield (*prefix, detail)
    yield (cause, mode, agree)
    yield (cause, mode)
    if cause in ('spacing', 'punctuation'):
        yield ('format', mode)
        yield ('format',)
    for detail in reversed(evidence):
        yield (cause, detail)
    yield (cause, agree)
    yield (cause,)
    if cause in ('signs', 'vocabulary'):
        yield ('text checks',)
    elif cause in ('unread_line', 'unread_ink'):
        yield ('unread ink',)
    elif cause not in ('confidence', 'letter_score'):
        yield ('disagreement',)


def review_strength(features, rates, fallback, strong=STRONG_RATE, soft=SOFT_RATE):
    cause = features[0]
    if cause == 'ornament':
        return ''
    if cause == 'unread_line':
        return 'strong'
    if cause == 'points':
        return 'soft'
    for key in rate_keys(features):
        wrong, checked = rates.get(key, (0, 0))
        if checked >= MIN_CHECKED:
            rate = wrong / checked
            return 'strong' if rate >= strong else 'soft' if rate >= soft else ''
    return fallback


def set_review_priorities(text, mode, evidence, rates):
    for token, features in review_features(text, mode, evidence):
        if token.by == 'user':
            continue
        token.mark = review_strength(features, rates, token.mark)
        if features[0] in ('ornament', 'confidence'):
            token.review_cause = features[0]
        if token.mark and not token.why:
            token.why = 'one_family'
