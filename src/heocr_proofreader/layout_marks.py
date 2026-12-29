"""Read printed note marks without treating parts of numbers as marks."""

import re
from unicodedata import normalize


_SUPERSCRIPT = '⁰¹²³⁴⁵⁶⁷⁸⁹'
_DIGITS = '0-9' + _SUPERSCRIPT
_START = re.compile(rf'^\s*(?P<mark>\*+|\(?[{_DIGITS}]{{1,3}}[.()\]]?|\(?[א-תA-Za-z][.)\]])(?=\s|$)')
_RAISED = re.compile(rf'(?<![{_SUPERSCRIPT}])(?P<mark>[{_SUPERSCRIPT}]{{1,3}})(?=[()\].,:;!?…"״”]*$)')
_ATTACHED = re.compile(rf"(?P<letter>[^\W\d_])[\u0591-\u05c7]*[.,:;!?׳’')\"]{{0,2}}(?P<mark>[0-9]{{1,3}}|\*+)(?=[()\].,:;!?…]*$)")
_SEPARATE = re.compile(rf'(?P<mark>\*+|\(?[{_DIGITS}]{{1,3}}[()\]]|\(?[א-תA-Za-z][)\]])[.,:;]?')


def note_start(text):
    """Return a whole leading mark, never a prefix of a year."""
    found = _START.match(text)
    return found['mark'] if found else None


_RAISED_WITH_BRACKET = re.compile(rf'[{_SUPERSCRIPT}]{{1,3}}\)')


def begins_note(text):
    """A raised number with its bracket: no other word of a note looks like it, so one in mid-row begins the next note."""
    return bool(_RAISED_WITH_BRACKET.fullmatch(text))


def note_key(mark):
    return normalize('NFKC', mark).strip('(.])')


def body_mark(text, after_word):
    for pattern in (_RAISED, _ATTACHED):
        if (found := pattern.search(text)) and (pattern is _RAISED or found['letter'].isalpha()):
            return note_key(found['mark']), found.span('mark')
    if after_word and (found := _SEPARATE.fullmatch(text)):
        return note_key(found['mark']), found.span('mark')
    return None
