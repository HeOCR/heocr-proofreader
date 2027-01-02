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


# No bold opens at the end of a word or before a space: these are the stars of a printed note ("הסירה** יצאה", "** שם.").
_NOT_OPENING = re.compile(r'\*\*(?=\s|$)|(?<=[\w\u0591-\u05c7])\*\*(?=\W)')


def stars(text: str, bold: bool = False) -> list[int]:
    """Where the ** that open and close bold are in the text. The others are plain text."""
    out = []
    for match in re.finditer(r'\*\*', text):
        if bold or not _NOT_OPENING.match(text, match.start()):
            out.append(match.start())
            bold = not bold
    return out


def split_bold(text: str, bold: bool = False) -> list[str]:
    """The text cut at the stars of bold: plain, bold, plain and so on."""
    cuts = stars(text, bold)
    return [text[a:b] for a, b in zip([0, *(at + 2 for at in cuts)], [*cuts, len(text)])]


def pieces(text: str, bold: bool = False, then: str = '') -> tuple[list[Piece], bool]:
    """The text cut into pieces, and whether bold is still open at its end (it may go on in the next word or line). ``then``: what
    stands right behind the text, when it is part of a word."""
    out: list[Piece] = []
    at, real = 0, set(stars(text + then, bold))
    for match in _TOKEN.finditer(text):
        if match.group() == '**' and match.start() not in real:
            continue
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
    """Every ** of bold has its partner: with an odd number the stars on the page are plain text (an unpaired mark is never lost)."""
    return len(stars(' '.join(texts))) % 2 == 0


def across(pages: list[str]) -> list[tuple[bool, bool]]:
    """For each page's text: its ** are marks, and bold goes on from the page before. A page's bold can end on the next one."""
    out = [(paired([page]), False) for page in pages]
    for at in range(len(pages) - 1):
        if out[at] == (False, False):
            cuts = stars(pages[at + 1], True)
            if len(cuts) % 2 and pages[at + 1][:cuts[0]][-1:].strip():  # it ends right behind a word
                out[at], out[at + 1] = (True, False), (True, True)
    return out


def plain(pages: list[str]) -> list[str]:
    """``strip_marks`` for an export, each text on its own: a mark that has no partner there is text, and stays."""
    notes = {match[1] for page in pages for line in page.split('\n') if (match := NOTE_LINE.match(line))}
    out = []
    for page, (marks, bold) in zip(pages, across(pages)):
        if marks:
            page = ''.join(part.replace('**', '\ue012') for part in split_bold(page, bold))
        else:
            page = page.replace('**', '\ue012')
        page = _TOKEN.sub(lambda m: m[0] if m[2] is None or m[2] in notes else f'\ue013{m[2]}\ue014', page)
        page = strip_marks(page)
        out.append(page.replace('\ue012', '**').replace('\ue013', '[^').replace('\ue014', ']'))
    return out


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
