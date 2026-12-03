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
