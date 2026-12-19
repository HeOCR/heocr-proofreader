"""The typed marks in proofread text: **bold**, ^{12} superscript and [^1] footnote markers with "[^1]: note" lines.

Plain text stays plain: a mark that has no partner is ordinary text. The marks are kept in the saved text and in a
contribution (markup version 1); ``strip_marks`` gives the plain text, for the training import and for a plain export.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MARKUP_VERSION = 1

_TOKEN = re.compile(r'\*\*|\^\{([^{}\s]{1,12})\}|\[\^([^\[\]\s]{1,12})\]')
NOTE_LINE = re.compile(r'^\s*\[\^([^\[\]\s]{1,12})\]:\s*(.*)$', re.S)


@dataclass
class Piece:
    text: str
    bold: bool = False
    raised: bool = False
    note: str | None = None  # a footnote marker: the label as typed


def has_marks(text: str) -> bool:
    return bool(_TOKEN.search(text))


def pieces(text: str, bold: bool = False) -> tuple[list[Piece], bool]:
    """The text cut into pieces, and whether bold is still open at its end (it may go on in the next word or line)."""
    out: list[Piece] = []
    at = 0
    for match in _TOKEN.finditer(text):
        if match.start() > at:
            out.append(Piece(text[at:match.start()], bold))
        if match.group() == '**':
            bold = not bold
        elif match.group(1) is not None:
            out.append(Piece(match.group(1), bold, raised=True))
        else:
            out.append(Piece(match.group(2), bold, note=match.group(2)))
        at = match.end()
    if at < len(text):
        out.append(Piece(text[at:], bold))
    return out, bold


def paired(texts) -> bool:
    """Every ** has its partner: with an odd number the stars on the page are plain text (an unpaired mark is never lost)."""
    return sum(t.count('**') for t in texts) % 2 == 0


def strip_marks(text: str) -> str:
    """Plain text: bold stars and footnote markers go, superscript digits stay as digits, a note line keeps its words.

    This is the function the training import applies to a contribution carrying a markup version."""
    out = []
    for line in text.split('\n'):
        if match := NOTE_LINE.match(line):
            line = match.group(2)
        line = _TOKEN.sub(lambda m: '' if m.group() == '**' or m.group(2) is not None else m.group(1), line)
        out.append(line)
    return '\n'.join(out)
