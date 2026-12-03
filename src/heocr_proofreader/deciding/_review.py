"""Review priorities for places that retain their original readings."""

import re


_METRE = frozenset('˘¯⏑⏓⏔⏕◡⌣')
_ORNAMENTS = frozenset('✧✦❧❦⁂─━')
_DASHES = frozenset('-־–—')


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


def set_review_priorities(text):
    strong = []
    for line in text.lines:
        observed = ' '.join(token.text or next((c.text for c in token.choices if c.text), '')
                            for token in line.tokens)
        for token in line.tokens:
            if not token.mark:
                continue
            forms = {choice.text for choice in token.choices if choice.text and choice.readers}
            if token.text:
                forms.add(token.text)
            if forms and all(ornamental(form, observed) for form in forms):
                token.mark = ''
                token.review_cause = 'ornament'
            elif token.review_cause in ('points', 'punctuation', 'spacing'):
                token.mark = 'soft'
            elif token.mark == 'strong':
                strong.append(token)
    # Keep whole unread lines and the first empty word places in the first pass.
    strong.sort(key=lambda token: (token.why != 'unread_line', bool(token.text), token.review_cause != 'signs'))
    for token in strong[12:]:
        if token.why != 'unread_line':
            token.mark = 'soft'
