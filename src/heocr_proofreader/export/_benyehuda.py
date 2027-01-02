"""The Ben-Yehuda Word export: a Word file that follows the Project Ben-Yehuda rules for digitised text.

The rules and the way the Word file is put together are adapted from ``scan2word``, a browser tool by Boris Segal (a Ben-Yehuda
volunteer) that turns a Gemini reading into a Word file. His code is MIT licensed, and so is this adaptation (see
``NOTICE-scan2word.md`` in the repository). All of the Gemini part is left out: the input here is heocr's reading as the
proofreader corrected it.

Copyright (c) 2026 Boris Segal (scan2word); adapted by the HeOCR maintainers. MIT licence.

What the file has:

* paragraphs by the source, joined over a page break when the paragraph is not finished, and no running heads or page numbers;
* real Word footnotes, anchored where the page refers to them;
* poetry: every line a paragraph of its own, stanzas apart, printed line numbers ``{5}`` kept in the margin;
* a word cut at the end of a line is joined (with the lexicon, as in the proofreading-ready export);
* one kind of quotation marks, gershayim, maqaf and dash; no space before ``, . ; : ! ?``;
* bold (``**bold**``, and light words on a dark box), superscript (``^{12}``) and Rashi script (``<r>text</r>``, the font Noto Rashi Hebrew);
* a ruled table as a Word table, when most of its cells were read;
* a picture with its caption, on a green background, next to it: never inside a paragraph, and a sentence goes on past them; Latin text as its own left-to-right run;
* right-to-left throughout, in the font Narkisim.
"""
from __future__ import annotations

import os
import re
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from statistics import median
from xml.sax.saxutils import escape

from heocr_proofreader import marks as typed
from heocr_proofreader.deciding._margin import folio_value
from heocr_proofreader.imported import strong_places
from heocr_proofreader.model import another_block
from heocr_proofreader.parts import PartError
from heocr_proofreader.pictures import found_apart, marked, shown

from . import _emphasis, _frames, _ready
from ._verse import stanza_breaks
from ._notes import linked, note_text, part_notes, raised
from ._paragraphs import continues_page, opens_page, picture_fraction, printed_body
from ._structure import structured
from ._tables import cells_of

BEN_YEHUDA = 'ben-yehuda'
# The mark at the place of a picture (section 10 of the typing guidelines), red in the Word file: the one place to change it.
# ``page`` is the page number printed in the book (``?`` when it can't be known), ``file`` the number of the scan.
PICTURE_MARK, PICTURE_COLOR = 'תמונה {page} קובץ {file}', 'FF0000'
TABLE_MARK = 'טבלה {page} קובץ {file}'  # a ruled table that was not read: the guidelines ask to type it

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006/relationships'
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
FONT = 'Narkisim'
RASHI = 'Noto Rashi Hebrew'
REF_OPEN, REF_CLOSE = '\ue010', '\ue011'  # a footnote reference in the text: REF_OPEN n REF_CLOSE
_SKIP = ('running_head', 'page_number')
_NIQQUD = '\u0591-\u05c7'
_LTR = re.compile(r"[A-Za-z\u00c0-\u024f][A-Za-z0-9\u00c0-\u024f]*(?:[ .,:;/'\u2019&@%+\-\u2013_()]+[A-Za-z0-9\u00c0-\u024f]+)*")
_REF = re.compile(f'{REF_OPEN}(\\d+){REF_CLOSE}')
_NUMBER = re.compile(r'^\s*\{(\d{1,4})\}\s*')
_OPEN_END = re.compile(r'[.!?:;\u2026"\u05f4\'\u2019)\]]$')
_MAQAF_AFTER = re.compile(rf'([\u05d0-\u05ea][{_NIQQUD}]*)-(?=[\u05d0-\u05ea0-9A-Za-z])')
_MAQAF_BEFORE = re.compile(r'(?<=[0-9A-Za-z])-(?=[\u05d0-\u05ea])')


@dataclass
class Blk:
    kind: str  # 'text', 'heading', 'verse', 'caption', 'figure' or 'table'
    text: str
    starts: bool | None = None  # the line opened a paragraph (printed indent), when the draft knows
    joins: bool | None = None  # a page's first text: it goes on from the page before, or not, when the margins or the person tell
    stanza: int = 0
    beside: bool = False  # a picture's caption or a caption's picture: nothing stands between it and the block before
    note: bool = False  # a note at the foot of its page that has no place in the text
    last: bool = False  # the last line of a stanza
    y: float | None = None  # where the block opens on its page (0 to 1), when the lines have places
    x: tuple[float, float] | None = None  # the first line's left and right edge (0 to 1)
    rows: int = 1  # how many lines the block has been joined from
    end: float = 0.0  # a 'figure': where it ends on the page (0 to 1)
    image: bytes = b''  # a 'figure': the picture as JPEG; empty when its place is marked with the text
    table: bool = False  # a 'figure': a ruled table that was not read
    size: tuple[int, int] = (0, 0)  # and its size in pixels
    fraction: float | None = None  # picture width relative to the printed column
    frame_align: str = ''  # a single cell around framed prose, in its printed alignment
    frame_rows: list[list[list[Blk]]] = field(default_factory=list)  # a frame whose lines differ: rows of cells of paragraphs, each with its side
    cells: list[list[tuple[str, int, str]]] = field(default_factory=list)  # a 'table': of each row, from the right: text, columns, and '', 'restart' or 'continue' (rows)
    printed: list[tuple[str, tuple[bool, bool] | None]] = field(default_factory=list)
    widths: list[float] = field(default_factory=list)  # and how wide the columns are, from the right


# -- foreign letters ---------------------------------------------------------------------------------------------------------
# (from the HeOCR Word export prototype: look-alike letters of other scripts inside Hebrew words, and odd characters)

# Foreign letters that stand for a Hebrew letter inside a mostly-Hebrew word (Arabic, Cyrillic, Latin look-alikes).
_FOR2HE = {
    **{"ا": "א", "أ": "א", "إ": "א", "آ": "א", "ٱ": "א", "ب": "ב", "پ": "פ", "ت": "ת", "ح": "ח", "د": "ד", "ر": "ר",
       "ز": "ז", "ش": "ש", "ص": "צ", "ط": "ט", "ع": "ע", "ف": "פ", "ق": "ק", "ك": "כ", "ک": "כ", "ل": "ל", "م": "מ",
       "ن": "נ", "ه": "ה", "ہ": "ה", "ھ": "ה", "و": "ו", "ؤ": "ו", "ي": "י", "ى": "י", "ی": "י", "ئ": "י", "گ": "ג",
       "چ": "צ"},
    **{"б": "ב", "г": "ג", "д": "ד", "з": "ז", "и": "י", "й": "י", "л": "ל", "м": "מ", "н": "נ", "о": "ו", "п": "פ",
       "р": "ר", "у": "ו", "ф": "פ", "ц": "צ", "ш": "ש"},
    **{"u": "ו", "o": "ו", "i": "י", "y": "י", "m": "מ", "n": "נ", "d": "ד", "b": "ב", "r": "ר", "p": "פ", "g": "ג",
       "z": "ז", "h": "ה"},
}
_FINAL = {"כ": "ך", "מ": "ם", "נ": "ן", "פ": "ף", "צ": "ץ"}
_FORLET = re.compile("[a-zA-Z\u0370-\u058f\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")
_WORD = re.compile("[\u0590-\u05ffa-zA-Z\u0370-\u058f\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]+")


_MIXED = re.compile(f"[\u05d0-\u05ea][^\\s]*{_FORLET.pattern}|{_FORLET.pattern}[^\\s]*[\u05d0-\u05ea]")
_KEPT = 0xF0000  # a letter that stays as it is, until ``tidy``: this far from itself, in a plane of Unicode for private use


def mixed(text: str) -> bool:
    """The word has Hebrew letters and letters of another script."""
    return bool(_MIXED.search(text))


def _settled(token) -> bool:
    """The proofreader typed, chose or confirmed the word, here or for the same word elsewhere, or two readers have its foreign letters."""
    if token.by == 'user' or token.settled_by or token.review_source:
        return True
    foreign = _FORLET.findall(token.text)
    return len({reader for choice in token.choices if _FORLET.findall(choice.text) == foreign for reader in choice.readers}) > 1


def _kept_letters(line):
    """The line with the foreign letters of its settled words out of the reach of ``fix_foreign_letters``. No word changes its length."""
    if not any(mixed(token.text) and _settled(token) for token in line.tokens):
        return line
    return replace(line, tokens=[
        replace(token, text=_FORLET.sub(lambda m: chr(_KEPT + ord(m.group())), token.text)) if mixed(token.text) and _settled(token) else token
        for token in line.tokens])


def _as_kept(text: str) -> str:
    return re.sub('[\U000f0000-\U000fffff]', lambda m: chr(ord(m.group()) - _KEPT), text)


def fix_foreign_letters(text: str) -> str:
    """Inside a word that is mostly Hebrew, replace an unambiguous look-alike letter of another script."""

    def word(m: re.Match) -> str:
        w = m.group(0)
        he = sum(1 for c in w if "\u05d0" <= c <= "\u05ea")
        fo = sum(1 for c in w if _FORLET.match(c))
        if not fo or he <= fo:
            return w
        src = list(w)
        out = []
        for c in src:
            n = unicodedata.normalize("NFKC", c)
            low = n.lower()
            if n in _FOR2HE:
                out.append(_FOR2HE[n])
            elif low in _FOR2HE:
                out.append(_FOR2HE[low])
            elif c == "\u0640":
                out.append("")
            else:
                out.append(c)
        k = len(src) - 1
        while k >= 0 and not ("\u05d0" <= out[k] <= "\u05ea") and not _FORLET.match(out[k] or " "):
            k -= 1
        if k >= 0 and out[k] in _FINAL and out[k] != src[k]:
            out[k] = _FINAL[out[k]]
        return "".join(out)

    return _WORD.sub(word, text)


_FS = ((0x370, 0x58F), (0x600, 0x6FF), (0x750, 0x77F), (0x900, 0xDFF), (0xE00, 0xE7F), (0x10A0, 0x10FF))
_ALLOWED = (
    (0x20, 0x7E), (0xA0, 0xA0), (0xA7, 0xA7), (0xA9, 0xA9), (0xAE, 0xAE), (0xB0, 0xB1), (0xB7, 0xB7),
    (0xC0, 0x24F), (0x370, 0x3FF), (0x400, 0x4FF), (0x590, 0x5FF), (0x600, 0x6FF), (0x750, 0x77F),
    (0x2013, 0x2013), (0x2022, 0x2023), (0x2043, 0x2043), (0x2219, 0x2219), (0x25A0, 0x25FF),
    (0x200C, 0x200D), (0x200F, 0x200F), (0x20AA, 0x20AA), (0x20AC, 0x20AC),
)


def _in(c: str, ranges) -> bool:
    o = ord(c)
    return any(a <= o <= b for a, b in ranges)


def _is_he(c: str) -> bool:
    return "\u0590" <= c <= "\u05ff"


def suspect_flags(t: str) -> list[bool]:
    """Per character: a letter of a foreign script stuck to Hebrew, or a character outside the allowed set."""
    n = len(t)
    flags = [not _in(c, _ALLOWED) for c in t]
    i = 0
    while i < n:
        if _in(t[i], _FS):
            j = i
            while j < n and _in(t[j], _FS):
                j += 1
            if (i > 0 and _is_he(t[i - 1])) or (j < n and _is_he(t[j])):
                for k in range(i, j):
                    flags[k] = True
            i = j
        else:
            i += 1
    return flags



ODD = [0]  # characters highlighted by the export in progress
# four or more single letters with one space between: printed letter-spaced. Not inside ** **, so it is never bolded twice.
_SPACED = re.compile(rf'(?<![\w*{_NIQQUD}])(?:[א-ת][{_NIQQUD}]* ){{3,}}[א-ת][{_NIQQUD}]*(?![\w*{_NIQQUD}])')


# -- text rules --------------------------------------------------------------------------------------------------------------

def _unligate(text: str) -> str:
    text = re.sub('[\ufb1d-\ufb4f]', lambda m: unicodedata.normalize('NFKD', m.group()), text)
    text = re.sub(f'[\u05d0-\u05ea][{_NIQQUD}]{{2,}}', lambda m: unicodedata.normalize('NFD', m.group()), text)
    return re.sub(f'([{_NIQQUD}])\\1+', r'\1', text)


def _simplify(text: str) -> str:
    text = re.sub('[\u201c\u201d\u201e\u201f\u2033\u05f4]', '"', text)
    text = re.sub('[\u2018\u2019\u201a\u201b\u2032\u05f3]', "'", text)
    text = text.replace('\u2026', '...').replace('\u2014', '\u2013').replace('\u2015', '\u2013')
    return re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\u2060\ufeff\u00ad]', '', text)


def _dashes(text: str) -> str:
    text = re.sub('[\u2010\u2011\u2012\u2212]', '-', text)
    text = _MAQAF_AFTER.sub('\\1\u05be', text)
    text = _MAQAF_BEFORE.sub('\u05be', text)
    text = re.sub(r'\s+-\s+', ' \u2013 ', text)
    text = re.sub(r'\d+(?:[-\u2013]\d+)+', lambda m: '\u2013'.join(re.split('[-\u2013]', m.group())) if len(re.split('[-\u2013]', m.group())) == 2 else m.group(), text)
    text = re.sub(r'^[-\u2013]\s*(?=[^\s\d])', '\u2013 ', text)

    def between(match):
        before, after = match.group(1), text[match.end():match.end() + 1]
        return before + '\u2013' if before.isdigit() and after.isdigit() else before + ' \u2013 '

    text = re.sub(r'(\S)\s*\u2013\s*(?=\S)', between, text)
    return re.sub(r'\s*\u05be\s*', '\u05be', text)


def _spaced_bold(text: str) -> str:
    """Letter-spaced emphasis (מ ו ד ג ש) is one bold word, the Ben-Yehuda way of giving it. Already bold stays as it is."""
    if not typed.paired([text]):
        return text
    parts = typed.split_bold(text)
    for i, part in enumerate(parts):
        mark = '' if i % 2 else '**'
        parts[i] = _SPACED.sub(lambda m: mark + m.group().replace(' ', '') + mark, part)
    return '**'.join(parts)


def tidy(text: str) -> str:
    """The Ben-Yehuda rules for the characters of one paragraph."""
    text = _simplify(_unligate(_as_kept(fix_foreign_letters(text))))
    text = re.sub('[\u200e\u200f\u202a-\u202e]', '', text)
    text = re.sub(r'\s*\n\s*', ' ', text)
    text = re.sub('[\t\u00a0\u2000-\u200a]+', ' ', text)
    text = re.sub(' {2,}', ' ', text)
    text = _spaced_bold(text)
    text = _dashes(text)
    text = re.sub(r' +([,.;:!?)\]}])', r'\1', text)
    text = re.sub(r'([(\[{]) +', r'\1', text)
    return re.sub(' {2,}', ' ', text).strip()


def _open(text: str) -> bool:
    """A paragraph that has not ended: no closing mark at its end (bold stars and note references do not count)."""
    text = re.sub(f'(?:{REF_OPEN}\\d+{REF_CLOSE}|\\*\\*)+\\s*$', '', text.strip()).strip()
    return bool(text) and not _OPEN_END.search(text)


# -- the pages ---------------------------------------------------------------------------------------------------------------

def _open_brackets(lines, row: int, col: int, start: int) -> int:
    """How many brackets of the paragraph are open before a mark in it. The bracket of another mark, as in ¹), is none."""
    text = ''
    for index in range(row, -1, -1):
        line = lines[index]
        if index != row and (line.kind != lines[row].kind or line.paragraph != lines[row].paragraph):
            break
        words = [token.text for token in line.tokens if token.text.strip()]
        text = ' '.join(words if index != row else [*words[:col], words[col][:start]]) + ' ' + text
    depth = 0
    for match in re.finditer(r'[()]', re.sub(r'\(?(?:[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\[\^[^\[\]\s]+\])\)', '', text)):
        depth = depth + 1 if match.group() == '(' else max(0, depth - 1)
    return depth


def _places(lines, notes, page: int = 0) -> dict[tuple[int, int], list[tuple[int, int, int]]]:
    """The marks of the notes in a page's rows: for every word, the letters each one takes, with the bracket that belongs to it,
    and the number of its note."""
    found: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
    for number, note in notes:
        for ref in note.refs:
            if ref.page != page:
                continue
            text = [token for token in lines[ref.row].tokens if token.text.strip()][ref.col].text
            start, stop = ref.start, ref.stop
            if text[start - 1:start] == '(' and text[stop:stop + 1] in (')', ''):
                start, stop = start - 1, stop + (text[stop:stop + 1] == ')')
            elif text[stop:stop + 1] == ')' and not _open_brackets(lines, ref.row, ref.col, start) or text[stop:] == '(':
                stop += 1
            found.setdefault((ref.row, ref.col), []).append((start, stop, number))
    return found


def _frame_paragraphs(values, over=None):
    """Close and reopen a bold span across Word paragraphs. Keep unpaired stars literal. ``over``: the paragraphs are of a page whose
    bold goes on over the page, and says if it is open at the first of them."""
    if over is None and not typed.paired(values):
        return values
    result, bold = [], bool(over)
    for words in values:
        if not words.strip():
            result.append(words)
            continue
        number = _NUMBER.match(words)  # of a line of verse: it stands before the bold
        at = number.end() if number else len(words) - len(words.lstrip())
        words = words[:at] + ('**' if bold else '') + words[at:]
        bold = not typed.paired([words])
        result.append(words + ('**' if bold else ''))
    return result


def _page(lines, notes: list[str], figures=(), boxes=(), tables=(), refs=None, skip=(), book=True, frames=(), styles=None, marked_rows=()) -> list[Blk]:
    """The blocks of a page. ``refs`` and ``skip`` (its marks of notes, and the rows of the notes) come from the whole book, whose
    lines are ready then; a page on its own finds them here."""
    if refs is None:
        lines = structured([part_notes([line for line in lines if line.text.strip()])])[0]
        own = linked([lines])
        refs = _places(lines, enumerate(own, len(notes) + 1))
        notes.extend(note_text(note, [lines]) for note in own)
        skip = {row for note in own for places in note.paragraphs for _, row in places}
    skip = set(skip)
    # Reserve marked lines before assigning automatic table cells or picture captions.
    manual = {}
    for rows in marked_rows:
        if not skip.intersection(rows):
            manual[rows[0]] = rows
            skip.update(rows)
    in_table = {}  # the first line of each table, with the table and all its lines
    for table in tables:
        if own := cells_of(table, lines, skip):
            in_table[min(own)] = table, own
            skip.update(own)
    in_frame = {}
    for rows, alignment, rules in frames:
        if not skip.intersection(rows):
            in_frame[rows[0]] = rows, alignment
            skip.update(rows, rules)
        elif any(i in manual for i in rows):
            skip.update(i for i in rules if not lines[i].frame)
    waiting = []  # the pictures: the row each one goes before, and the rows of its caption
    for figure in figures:
        if not figure.table:  # what was read of a table is text
            skip.update(_labels(lines, figure, skip))
        rows, under = _caption(lines, figure, skip, figures)
        skip.update(rows)
        waiting.append((figure, rows, under))
    for figure, _, _ in waiting:
        if figure.image and not figure.table:
            body = (line for i, line in enumerate(lines) if i not in skip)
            figure.fraction = picture_fraction(body, (figure.x[0], figure.y, figure.x[1], figure.end))
    waiting = sorted(((_row_after(lines, figure, skip), figure, rows, under) for figure, rows, under in waiting), key=lambda item: item[0])

    def words_of(row: int, line) -> list[str]:
        words, tokens = [], [t for t in line.tokens if t.text.strip()]
        # A heading is bold as it is, and bold marks that the proofreader typed count instead.
        typed = line.kind == 'heading' or '**' in line.text or sum(other.text.count('**') for other in lines[:row]) % 2
        strong = [not typed and any(_inside(token.box, box) for box in boxes) for token in tokens]
        for col, token in enumerate(tokens):
            value, at = '', 0
            for start, stop, number in sorted(refs.get((row, col), ())):
                value += f'{raised(token, at, start)}{REF_OPEN}{number}{REF_CLOSE}'
                at = stop
            value += raised(token, at, len(token.text))
            if strong[col]:  # the words of one box are bold together
                value = '**' * (col == 0 or not strong[col - 1]) + value + '**' * (col + 1 == len(tokens) or not strong[col + 1])
            words.append(value)
        return words

    def text_of(row: int, line) -> str:
        return ' '.join(words_of(row, line))

    def table_block(table, own) -> Blk:
        texts: dict[tuple[int, int], list[str]] = {}
        for row, places in own.items():  # the words of one printed line of a cell are joined to those of the line before
            pieces: dict[tuple[int, int], list[str]] = {}
            for place, word in zip(places, words_of(row, lines[row])):
                pieces.setdefault(place, []).append(word)
            for place, words in pieces.items():
                texts.setdefault(place, []).append(' '.join(words))
        cells = []
        for row in range(table.rows):
            cells.append([])
            for first, last in reversed(table.pieces(row)):
                text = ''
                for piece in texts.get((row, first), ()):
                    text = _ready.join(text, piece, broken=book) if text else piece
                top, foot = table.spans[row, first]
                cells[-1].append((tidy(text), last - first + 1, '' if top == foot else 'restart' if row == top else 'continue'))
        x0, y0, x1, y1 = table.box
        middle = table.rows // 2
        widths = [box[2] - box[0] for box in (table.cell_box(middle, col) for col in reversed(range(table.cols)))]
        return Blk('table', '\n'.join(' | '.join(text for text, *_ in row) for row in cells), y=y0, end=y1, x=(x0, x1), cells=cells, widths=widths)

    def frame_block(rows, cells) -> Blk:
        """One border around paragraphs that do not all stand alike, and around a list in two columns."""
        values = dict(zip(rows, _frame_paragraphs([text_of(i, lines[i]) for i in rows])))
        out = []
        for row_cells in cells:
            out.append([])
            for cell in row_cells:
                out[-1].append([])
                for paragraph in cell:
                    text, printed = '', []
                    for piece in paragraph.pieces:
                        words = values[piece.row]
                        tokens = [token for token in lines[piece.row].tokens if token.text.strip()]
                        if piece.start or piece.stop is not None:
                            own = words_of(piece.row, lines[piece.row])
                            words, tokens = ' '.join(own[piece.start:piece.stop]), tokens[piece.start:piece.stop]
                        text = _ready.join(text, words, broken=book) if text else words
                        printed += [(_as_kept(token.text), styles.get(token.id)) for token in tokens] if styles else []
                    part = Blk(lines[paragraph.pieces[0].row].kind, tidy(text), frame_align=paragraph.align)
                    part.printed = printed
                    out[-1][-1].append(part)
        text = '\n'.join(' | '.join('\n'.join(part.text for part in cell) for cell in row) for row in out)
        return Blk('table', text, frame_rows=out)

    blocks: list[Blk] = []

    def place(row: int) -> None:
        while waiting and waiting[0][0] <= row:
            _, figure, rows, under = waiting.pop(0)
            text = ''
            for own in rows:
                text = _ready.join(text, text_of(own, lines[own]).strip(), broken=book) if text else text_of(own, lines[own]).strip()
            box = lines[rows[0]].box if rows else None
            caption = [Blk('caption', text, y=box[1], x=(box[0], box[2]), rows=len(rows))] if box else []
            unit = [figure, *caption] if under else [*caption, figure]
            for block in unit[1:]:
                block.beside = True
            blocks.extend(unit)

    breaks = stanza_breaks(lines)
    previous, previous_row = None, -1
    last_text = max((row for row, line in enumerate(lines) if row not in skip and line.kind not in (*_SKIP, 'footnote')), default=-1)
    for row, line in enumerate(lines):
        if row in manual:
            place(row)
            blocks.append(frame_block(manual[row], _frames.marked_cells(lines, manual[row])))
            previous = None
        if row in in_frame:
            place(row)
            rows, alignment = in_frame[row]
            if not isinstance(alignment, str):
                blocks.append(frame_block(rows, alignment))
                previous = None
                continue
            paragraphs = []
            for i in rows:
                words = text_of(i, lines[i])
                # Every justified row but the last is full, so they are one paragraph, also where the reader took each for its own.
                if paragraphs and alignment != 'center' and lines[i].starts is not True and (
                        alignment == 'both' or lines[i].paragraph == lines[i - 1].paragraph):
                    paragraphs[-1] = _ready.join(paragraphs[-1], words, broken=book)
                else:
                    paragraphs.append(words)
            text = '\n'.join(map(tidy, _frame_paragraphs(paragraphs)))
            blocks.append(Blk('table', text, cells=[[(text, 1, '')]], widths=[1], frame_align=alignment))
            previous = None
        if row in in_table:
            place(row)
            blocks.append(table_block(*in_table[row]))
            previous = None  # what comes after a table is a new paragraph
        if row in skip or line.kind in _SKIP:
            continue
        text = text_of(row, line).strip()
        kind = {'footnote': 'text'}.get(line.kind, line.kind)
        if kind == 'verse':
            if line.id in breaks or not (previous is not None and previous.kind == 'verse' and previous.paragraph == line.paragraph):
                if blocks and blocks[-1].kind == 'verse':
                    blocks[-1].last = True
                place(row)  # never inside a stanza
            blocks.append(Blk('verse', text, stanza=line.paragraph, y=line.box[1] if line.box else None))
        else:
            foot = line.kind == 'footnote' and row > last_text
            same = (previous is not None and kind in ('text',) and previous.kind in ('text', 'footnote') and line.starts is not True
                    and blocks and blocks[-1].kind == 'text' and blocks[-1].note == foot)
            near = next((fig for at, fig, rows, _ in reversed(waiting) if at == row and not rows and _under_picture(line, fig)), None)
            if near:
                same = False  # even an unmarked short row belongs here, not in the unfinished sentence above the picture
            elif same and waiting and waiting[0][0] <= row:  # a picture lies between: only an unfinished sentence goes on after it
                same = line.starts is False or not _other_type(previous, line) and _open(blocks[-1].text) and not _indented(lines, row, skip) and not (
                    previous.box and line.box and another_block(previous.box, line.box))
            elif same:
                # The rows of a caption stood between two columns and were taken out: the sentence goes on in the next column.
                next_column = previous_row + 1 < row and previous.box and line.box and line.box[1] < previous.box[1] \
                    and not another_block(previous.box, line.box)
                same = previous.paragraph == line.paragraph or next_column and line.starts is None and _open(blocks[-1].text) \
                    and not _indented(lines, row, skip)
            if kind == 'caption' and previous is not None and previous.kind == 'caption' and blocks and blocks[-1].kind == 'caption':
                same = previous.paragraph == line.paragraph and line.starts is not True  # the rows of a caption with no picture found
            if same:
                blocks[-1].text = _ready.join(blocks[-1].text, text, broken=book)
                blocks[-1].rows += 1
            else:
                place(row)
                blocks.append(Blk(kind, text, starts=line.starts, note=foot, beside=near is not None and blocks[-1] is near,
                                  y=line.box[1] if line.box else None,
                                  x=(line.box[0], line.box[2]) if line.box else None))
        if styles and kind in ('text', 'verse'):
            blocks[-1].printed.extend((_as_kept(token.text), styles.get(token.id)) for token in line.tokens if token.text.strip())
        previous, previous_row = line, row
    place(len(lines))
    prose = [block for block in blocks if block.kind not in ('figure', 'table')]
    for block, words in zip(prose, _frame_paragraphs([block.text for block in prose])):
        block.text = words  # bold that goes on in the next paragraph
    for index, block in enumerate(blocks):
        if block.kind == 'text' and block.rows > 1:
            block.beside = False  # the short row turned out to open a paragraph
        if block.kind == 'verse' and (index + 1 == len(blocks) or blocks[index + 1].kind != 'verse'
                                      or blocks[index + 1].stanza != block.stanza):
            block.last = True
    return blocks


def _other_type(a, b) -> bool:
    """One of two rows in different paragraphs is a quotation or a title in large type: letters both taller and wider."""
    if a.paragraph == b.paragraph or not (a.box and b.box and len(a.text) > 5 and len(b.text) > 5):
        return False
    small, large = sorted((a, b), key=lambda line: line.box[3] - line.box[1])
    tall = (large.box[3] - large.box[1]) / (small.box[3] - small.box[1])
    wide = (large.box[2] - large.box[0]) / len(large.text) / ((small.box[2] - small.box[0]) / len(small.text))
    return tall > 1.5 and wide > 1.25


def _over(line, figure: Blk) -> bool:
    """The line is printed in the picture's column: over it or under it, not beside it."""
    left, _, right, _ = line.box
    return min(right, figure.x[1]) - max(left, figure.x[0]) > .5 * min(right - left, figure.x[1] - figure.x[0])


def _labels(lines, figure: Blk, skip) -> list[int]:
    """The rows of one or two words that the reader found inside the picture: a stray mark or a label, which belongs to the picture.
    Not a word the proofreader typed, and not a short row under a paragraph's rows: the box of a picture with text round it holds both."""
    from . import _figures

    found, above, text = [], None, _figures.in_the_text(lines)
    for row, line in enumerate(lines):
        if row in skip or not line.box or line.kind in _SKIP:
            continue
        left, top, right, _ = line.box
        if (_figures.is_label(line) and id(line) not in text and not _figures.ends_paragraph(line, above)
                and figure.y <= top < figure.end and figure.x[0] <= left and right <= figure.x[1]):
            found.append(row)
        else:
            above = line
    return found


def _row_after(lines, figure: Blk, skip) -> int:
    """The first row that is read after the picture: the next one down its own column."""
    middle = (figure.y + figure.end) / 2
    rows = [(row, line) for row, line in enumerate(lines) if row not in skip and line.box and line.kind not in _SKIP]
    own = [(row, line.box[1] > middle) for row, line in rows if _over(line, figure)]
    if own:
        return next((row for row, below in own if below), own[-1][0] + 1)
    return next((row for row, line in rows if line.box[1] > figure.y), len(lines))


def _indented(lines, row: int, skip) -> bool:
    """The line opens a paragraph: it starts further in than the line under it."""
    line = lines[row]
    after = next((other for index, other in enumerate(lines[row + 1:], row + 1) if index not in skip), None)
    return bool(line.box and after and after.box and after.kind == line.kind and after.box[1] > line.box[1]
                and .012 < after.box[2] - line.box[2] < .1)


def _beside(a, b) -> bool:
    """Two boxes in one printed row."""
    return min(a[3], b[3]) - max(a[1], b[1]) > .5 * min(a[3] - a[1], b[3] - b[1])


def _under_picture(line, figure: Blk, *, strict=False) -> bool:
    """A possible caption. Require a closer fit to promote it than to keep the two empty lines outside it."""
    if figure.table or not line.box or line.kind != 'text' or line.starts is False or len(line.text.split()) > 8:
        return False
    left, top, right, _ = line.box
    width = figure.x[1] - figure.x[0]
    offset = abs(left + right - sum(figure.x)) / 2
    return (-.01 <= top - figure.end <= (.03 if strict else .04) and right - left <= (.7 if strict else .8) * width
            and offset <= (.06 if strict else .15) * width)


def _caption(lines, figure: Blk, skip, figures=()) -> tuple[list[int], bool]:
    """The rows of the picture's caption from the top down, and whether they stand under it. A short row that was read in pieces
    is taken as one row."""
    width = figure.x[1] - figure.x[0]
    loose = sorted((row for row, line in enumerate(lines) if row not in skip and line.box and line.kind == 'text' and line.by != 'user'
                    and _over(line, figure) and (line.box[1] >= figure.end - .01 or line.box[3] <= figure.y + .01)),
                   key=lambda row: -lines[row].box[2])
    joined, pieces = list(lines), {}
    while loose:
        own = [loose.pop(0)]
        box = lines[own[0]].box
        for row in [*loose]:
            other = lines[row].box
            if _beside(box, other) and -.01 <= box[0] - other[2] <= .04 and box[2] - other[0] <= .6 * width:
                own.append(row)
                loose.remove(row)
                box = other[0], min(box[1], other[1]), box[2], max(box[3], other[3])
        if len(own) > 1:
            pieces[min(own)] = own
            joined[min(own)] = replace(lines[min(own)], tokens=[token for row in own for token in lines[row].tokens], box=box)
    found, under = _caption_rows(joined, figure, skip | {row for head, own in pieces.items() for row in own if row != head}, figures)
    if not any(_beside(joined[a].box, joined[b].box) for a, b in zip(found, found[1:])):
        found = sorted(found, key=lambda row: joined[row].box[1])
    return [piece for row in found for piece in pieces.get(row, [row])], under


def _caption_rows(lines, figure: Blk, skip, figures=()) -> tuple[list[int], bool]:
    """The rows of the picture's caption, and whether they stand under it. Without a clear sign that it is one, a line stays text."""
    text = [line for line in lines if line.box and line.kind == 'text' and len(line.text.split()) >= 3]
    height = median(line.box[3] - line.box[1] for line in text) if text else 1.0
    steps = [step for a, b in zip(text, text[1:]) if 0 < (step := b.box[1] - a.box[1]) < 4 * height]
    pitch = median(steps) if steps else 1.5 * height
    width = figure.x[1] - figure.x[0]
    near = [row for row, line in enumerate(lines) if row not in skip and line.box and _over(line, figure)
            and (line.kind == 'caption' or line.kind == 'text' and line.by != 'user')]  # what the proofreader calls text is text

    def tall(line):
        return line.box[3] - line.box[1]

    def broad(line):
        return (line.box[2] - line.box[0]) / len(line.text)

    letter = median(map(broad, text)) if text else 1.0

    def small(line):
        """Smaller type than the page's. The letters' width tells it best: one low letter makes a row of small type tall."""
        return bool(text) and (tall(line) < .75 * height or len(line.text) >= 12 and broad(line) < .82 * letter and tall(line) < 1.1 * height)

    def cut_short(row):
        """The text before the row stops in the middle of a sentence. One letter alone is no text: a stamp or a stain was read as one."""
        before = next((line for index, line in reversed([*enumerate(lines[:row])]) if index not in skip and line.kind not in _SKIP
                       and not (index in group and line.box[1] > lines[row].box[1])  # the caption's lower row, given first
                       and (line.by == 'user' or len(line.text.strip()) > 1)), None)
        return before is not None and before.kind == 'text' and _open(before.text)

    for under in (True, False):
        rows = sorted((row for row in near if (lines[row].box[1] >= figure.end - .01 if under else lines[row].box[3] <= figure.y + .01)),
                      key=lambda row: lines[row].box[1], reverse=not under)
        marked = next((row for row in rows if lines[row].kind == 'caption'), None)
        if marked is not None and not any(min(lines[row].box[2], lines[marked].box[2]) > max(lines[row].box[0], lines[marked].box[0])
                                          for row in rows[:rows.index(marked)]):
            rows = [row for row in rows if lines[row].kind == 'caption']  # what stands nearer is the other column's text
        if not rows or (lines[rows[0]].box[1] > figure.end + .09 if under else lines[rows[0]].box[1] < figure.y - .09):
            continue
        group, after = rows[:1], None
        for row in rows[1:]:
            a, b = lines[group[-1]], lines[row]
            if (a.kind != b.kind or abs(b.box[1] - a.box[1]) > 1.35 * pitch or (b if under else a).starts is True
                    or small(lines[group[0]]) and not small(b) and tall(b) > .9 * height):
                after = row
                break
            group.append(row)
        group.sort()
        first = lines[group[0]]
        if first.kind == 'caption':
            return group, under
        nearest = lines[rows[0]]
        if nearest.starts is False:
            continue  # an explicit continuation of the paragraph
        # A short line centred directly under a picture may end in a full stop even in the middle of a sentence.
        if under and _under_picture(nearest, figure, strict=True) and (len(rows) == 1 or
                lines[rows[1]].box[1] - nearest.box[3] > tall(nearest) or
                lines[rows[1]].box[2] - lines[rows[1]].box[0] > .8 * width):
            return rows[:1], True
        wide = any(line.box[0] < figure.x[0] - .03 or line.box[2] > figure.x[1] + .03 for line in (lines[row] for row in group))
        if len(group) <= 6 and not wide and sum(small(lines[row]) for row in group) * 2 > len(group):
            return group, under  # smaller type

        def centred(line):
            return (line.box[2] - line.box[0] <= .6 * width
                    and abs((line.box[0] + line.box[2]) / 2 - (figure.x[0] + figure.x[1]) / 2) <= min(.1, .15 * width))
        # A row in the text's own type that has a full stop is the text's, if the sentence before it had none, or if only white marks it.
        if len(nearest.text.split()) <= 6 and not (cut_short(rows[0]) and not _open(nearest.text)) and centred(nearest):
            if len(group) <= 3 and after is None and all(centred(lines[row]) for row in group):
                return group, under  # a few short lines in the middle, and no text beyond them
            return rows[:1], under  # a short line in the middle
        last = lines[group[-1]].box[1]
        parted = after is not None and any(last < other.y < lines[after].box[1] and _over(lines[group[-1]], other) for other in figures)
        if under and not parted and _open(lines[group[-1]].text) and after is not None and len(group) <= 3 and not wide and lines[after].box[1] - last > 1.35 * pitch:
            return group, under  # white under it, and not only the next picture
        if under and _open(first.text) and len(rows) > 1 and first.box[2] - first.box[0] <= .6 * width:
            if lines[rows[1]].paragraph == first.paragraph or not cut_short(group[0]):
                return group[:1], under  # a short line that no paragraph ends with
    return [], True


def _inside(word, box) -> bool:
    return bool(word) and box[0] < (word[0] + word[2]) / 2 < box[2] and box[1] < (word[1] + word[3]) / 2 < box[3]


def _page_boxes(scan) -> list[tuple[float, float, float, float]]:
    """The dark boxes with light words on a page's scan; none when there is no scan or it cannot be read."""
    from PIL import Image

    from heocr_proofreader import boxed

    try:
        with Image.open(scan) as image:
            return boxed.find(image)
    except Exception:  # like the pictures: the text is exported whatever goes wrong with one scan
        return []


def _page_tables(scan) -> list:
    """The ruled tables of a page; none when there is no scan or it cannot be read."""
    from PIL import Image

    from heocr_proofreader import tables

    try:
        with Image.open(scan) as image:
            return tables.find(image)
    except Exception:  # like the pictures: the text is exported whatever goes wrong with one scan
        return []


def _page_figures(scan, text, tables=(), cut=True, *, straighten=False) -> list[Blk]:
    """The pictures of a page as blocks, cut from its scan or (without ``cut``) only their places; none when there is no scan
    or it cannot be read. What the proofreader marked on the scan goes before what is found there."""
    from . import _figures

    try:
        if not scan.is_file():
            return []
        by_hand = marked(text)
        blocks = []
        found = _figures.classified(scan, text.lines, tables)
        for box in sorted(found_apart(found, text) + by_hand, key=lambda box: box[1]):
            table = box not in by_hand and found[box]
            data, size = _figures.crop(scan, box, straighten=straighten and not table) if cut else (b'', (0, 0))
            blocks.append(Blk('figure', '', y=box[1], end=box[3], x=(box[0], box[2]), image=data, size=size,
                              table=table))
        return blocks
    except Exception:  # the pictures are a bonus: whatever goes wrong with one scan, the text is still exported
        return []


def found_on(scan, text) -> list[dict]:
    """The pictures and unread tables found on a scan, without those at a place the proofreader spoke about: for the window."""
    text = shown(text)
    return [{'box': [block.x[0], block.y, block.x[1], block.end], 'table': block.table}
            for block in _page_figures(scan, replace(text, pictures=[own for own in text.pictures if own.kind == 'none']), _page_tables(scan), cut=False)
            if found_apart([(block.x[0], block.y, block.x[1], block.end)], text)]


def _numbers(text) -> list[tuple[str, object]]:
    """The page numbers printed on a page, as text, with their places."""
    return [(folio_value(line.text) or line.text.strip(' -‐‑–—−.'), line.box) for line in (text.lines if text else ())
            if line.kind == 'page_number' and line.text.strip()]


def _book_page(store, page: str, figure: Blk) -> str:
    """The number of the book's page that a picture is on: the one printed there, else by the numbers before and after it. A plate
    between pages 12 and 13 has no number, and neither has a page whose neighbours do not fit together: ``?``."""
    pages, read = getattr(store, 'all_pages', store.book().pages), getattr(store, 'any_text', store.text)
    at = pages.index(page)
    own = _numbers(store.text(page))
    if len(own) > 1 and all(box for _, box in own):  # a spread that was not cut
        middle = sum(figure.x) / 2
        own.sort(key=lambda number: abs((number[1][0] + number[1][2]) / 2 - middle))
    if own and (store.page(page).state == 'done' or not own[0][0].isdecimal()):
        return own[0][0]

    def near(steps):
        found = []
        for i in steps:
            values = {value for value, _ in _numbers(read(pages[i])) if value.isdecimal()}
            if len(values) == 1:
                found.append((i, int(values.pop())))
                if len(found) == 2:
                    break
        return found

    before, after = near(range(at - 1, max(-1, at - 11), -1)), near(range(at + 1, min(len(pages), at + 11)))
    for (i, a), (j, b) in ([(before[0], after[0])] if before and after else [pair for pair in (before, after) if len(pair) == 2]):
        step, rest = divmod(b - a, j - i)
        number = a + step * (at - i)
        if not rest and step in (1, 2) and number > 0:  # 2: only every second page has its number, or a scan has two pages
            return str(number)
    return own[0][0] if own and own[0][0].strip('0') else '?'  # no page has the number 0: it was misread


def pages_of(store, pictures: str = 'mark', *, straighten_pictures=False, frame_text=False, emphasis=False) -> tuple[list[list[Blk]], list[str], int, list[str]]:
    """``pictures``: what stands at the place of a picture: a ``mark``, the ``picture`` itself, or ``none`` (not permitted)."""
    book, undone, strong, pages = store.book(), [], 0, []
    texts = [shown(text) if (text := store.text(page)) else None for page in book.pages]
    rows = structured([part_notes([_kept_letters(line) for line in text.lines if line.text.strip()]) if text else [] for text in texts])
    found = linked(rows)
    seen = _ready.BookWords(line.text for lines in rows for line in lines)
    notes = [note_text(note, rows) for note in found]
    before: list = []
    for index, (page, text, lines) in enumerate(zip(book.pages, texts, rows)):
        if store.page(page).state != 'done':
            undone.append(page)
        if not text:
            continue
        strong += strong_places(text)
        scan = store.scan(page)
        tables = _page_tables(scan)
        figures = _page_figures(scan, text, tables, cut=pictures == 'picture', straighten=straighten_pictures)
        frames = marked_rows = ()
        if frame_text:
            marked_rows = _frames.marked_rows(lines)
            if marked_rows:
                # A broken rule may have been taken for a picture. The person's text takes precedence.
                figures = [fig for fig in figures if not _frames.covers_marked_text(fig, lines)]
            frames = _frames.find(scan, lines, figures, tables)
            # A heavy frame was taken for a picture too.
            figures = [fig for fig in figures if not any(_frames.covers(fig, lines[i]) for rows, *_ in frames for i in rows)]
        blocks = _page(lines, notes, figures, _page_boxes(scan), tables, _places(lines, enumerate(found, 1), index),
                       {row for note in found for places in note.paragraphs for at, row in places if at == index}, seen, frames,
                       _emphasis.styles(scan, lines) if emphasis else None, marked_rows)
        if pictures == 'none':
            blocks = [block for block in blocks if block.kind != 'figure' or block.table]
            for block in blocks:  # the captions stay, without their pictures
                block.beside = block.beside and block.kind == 'figure'
        file = store.page(page).source_index + 1
        for block in blocks:
            if block.kind == 'figure':
                block.text = (TABLE_MARK if block.table else PICTURE_MARK).format(page=_book_page(store, page, block), file=file)
        body = [line for line in printed_body(lines) if line.kind != 'caption']
        if first := next((block for block in blocks if block.kind not in ('figure', 'caption') and not block.note), None):
            first.joins = True if continues_page(before, body) else False if opens_page(before, body) else None
        before = body or before
        if blocks:
            pages.append(blocks)
    if complete := getattr(store, 'complete', None):  # a book that can change while the pictures are looked for
        complete()
    return pages, undone, strong, notes


def _bold_over(pages: list[list[Blk]]) -> set[int]:
    """Bold that is open at the end of a page and ends on the next one is closed and reopened there. Pictures, captions, tables and
    notes in between have no part in it. Returns the pages on which it ends."""
    bodies = [[block for block in blocks if block.kind not in ('figure', 'caption', 'table') and not block.note] for blocks in pages]
    opened = {at for at, (_, bold) in enumerate(typed.across([' '.join(block.text for block in body) for body in bodies])) if bold}
    for at in opened:
        for page, bold in ((at - 1, False), (at, True)):
            for block, words in zip(bodies[page], _frame_paragraphs([block.text for block in bodies[page]], bold)):
                block.text = words
    return opened


def paragraphs(pages: list[list[Blk]]) -> list[Blk]:
    """All the pages' blocks in order; an unfinished paragraph goes on over the page break."""
    out: list[Blk] = []
    beside = 'figure', 'caption'
    book = _ready.BookWords(block.text for blocks in pages for block in blocks)
    opened = _bold_over(pages)
    for index, blocks in enumerate(pages):
        before = next((block for block in reversed(out) if block.kind not in beside and not block.note), None)
        first = next((block for block in blocks if block.kind not in beside and not block.note), None)
        goes_on = (before and first and before.kind == first.kind == 'text' and first.starts is not True and not first.beside and not before.beside
                   and (first.joins or first.joins is None and _open(before.text)))
        for block in blocks:
            if goes_on and block is first:
                if index in opened and before.text.endswith('**') and block.text.startswith('**'):  # one paragraph, one bold
                    before.text, block.text = before.text[:-2], block.text[2:]
                before.text = _ready.join(before.text, block.text, broken=book)
                before.printed.extend(block.printed)
            else:
                out.append(block)
    kept = []
    for block in out:
        if block.kind in ('figure', 'table'):  # the cells are tidy already
            kept.append(block)
            continue
        if block.kind != 'verse':
            block.text = tidy(block.text)
        if tidy(_NUMBER.sub('', block.text)):
            kept.append(block)
    return kept


def _set_apart(blocks: list[Blk]) -> set[int]:
    """The blocks before which two lines stay empty: a picture and its caption are one unit, with two empty lines on each side."""
    apart: set[int] = set()
    at = 0
    while at < len(blocks):
        end = at + 1
        while end < len(blocks) and blocks[end].beside:
            end += 1
        if any(block.kind == 'figure' and not block.table for block in blocks[at:end]):
            apart |= {at, end}
        at = end
    return apart - {0, len(blocks)}


# -- Word --------------------------------------------------------------------------------------------------------------------

def _rpr(bold=False, raised=False, rashi=False, italic=False, latin=False, odd=False, color='') -> str:
    props = ''
    if rashi:
        props += f'<w:rFonts w:ascii="{RASHI}" w:hAnsi="{RASHI}" w:cs="{RASHI}"/>'
    if bold:
        props += '<w:b/><w:bCs/>'
    if italic:
        props += '<w:i/><w:iCs/>'
    if color:
        props += f'<w:color w:val="{color}"/>'
    if odd:
        props += '<w:highlight w:val="yellow"/>'
    if raised:
        props += '<w:vertAlign w:val="superscript"/>'
    language = '<w:lang w:val="en-US"/>' if latin else '<w:rtl/>'
    return f'<w:rPr>{props}{language}</w:rPr>'


def _run(text: str, **style) -> str:
    """One run; characters of a foreign script stuck to Hebrew, or outside the allowed set, get a yellow highlight."""
    flags, out, at = suspect_flags(text), '', 0
    while at < len(text):
        stop = at
        while stop < len(text) and flags[stop] == flags[at]:
            stop += 1
        ODD[0] += (stop - at) if flags[at] else 0
        out += f'<w:r>{_rpr(odd=flags[at], **style)}<w:t xml:space="preserve">{escape(text[at:stop])}</w:t></w:r>'
        at = stop
    return out or f'<w:r>{_rpr(**style)}<w:t xml:space="preserve"></w:t></w:r>'


def _runs(text: str, **style) -> str:
    """Text as runs: Latin text is a left-to-right run with a right-to-left mark on each side, so the line stays right-to-left."""
    out, at = '', 0
    for match in _LTR.finditer(text):
        if match.start() > at:
            out += _run(text[at:match.start()], **style)
        out += _run('\u200f', **style) + _run(match.group(), latin=True, **{k: v for k, v in style.items() if k != 'latin'}) + _run('\u200f', **style)
        at = match.end()
    return out + (_run(text[at:], **style) if at < len(text) or not out else '')


_MARKS = re.compile(r'\*\*|\^\{([^{}\s]{1,12})\}|</?r>')


def _printed(text, block, used):
    """Only style words still at the same place after joining and tidying. Do not insert marks into the text."""
    if not any(style for _, style in block.printed) or _MARKS.search(text) or _REF.search(text):
        return _inline(text, used)
    if [word.strip('\u200e\u200f') for word, _ in block.printed] != text.split():
        return _inline(text, used)
    out, at = [], 0
    for match, (_, style) in zip(re.finditer(r'\S+', text), block.printed):
        if style:
            bold, italic = style
            out.append(_inline(text[at:match.start()], used))
            out.append(_inline(match.group(), used, bold=bold, italic=italic))
            at = match.end()
    return ''.join(out) + _inline(text[at:], used)


def _inline(text: str, notes_in: list, *, italic=False, bold=False) -> str:
    """A paragraph's runs: bold, superscript and Rashi script from the typed marks, and the footnote references."""
    out, rashi, at, begin = '', False, 0, 0
    real = set(typed.stars(text)) if typed.paired([text]) else set()
    pieces = re.split(f'({REF_OPEN}\\d+{REF_CLOSE})', text)
    for piece in pieces:
        if found := _REF.fullmatch(piece):
            number = int(found.group(1))
            notes_in.append(number)
            out += f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/><w:rtl/></w:rPr><w:footnoteReference w:id="{number}"/></w:r>'
            begin += len(piece)
            continue
        at = 0
        for match in _MARKS.finditer(piece):
            if match.start() > at:
                out += _runs(piece[at:match.start()], bold=bold, rashi=rashi, italic=italic)
            token = match.group()
            if token == '**':
                if begin + match.start() in real:
                    bold = not bold
                else:
                    out += _runs(token, bold=bold, rashi=rashi, italic=italic)
            elif token == '<r>':
                rashi = True
            elif token == '</r>':
                rashi = False
            else:
                out += _run(match.group(1), raised=True, bold=bold, italic=italic)
            at = match.end()
        if at < len(piece):
            out += _runs(piece[at:], bold=bold, rashi=rashi, italic=italic)
        begin += len(piece)
    return out


def _para(content: str, style='', jc='', after=None, shade=False, indent='', keep=False) -> str:
    pstyle = {'FT': '<w:pStyle w:val="FootnoteText"/>', 'H1': '<w:pStyle w:val="Heading1"/>'}.get(style, '')
    together = '<w:keepNext/>' if keep else ''
    shading = '<w:shd w:val="clear" w:color="auto" w:fill="E2F0D9"/>' if shade else ''
    spacing = f'<w:spacing w:after="{after}"/>' if after is not None else ''
    indent = indent or '<w:ind w:left="0" w:right="0" w:firstLine="0"/>'
    align = f'<w:jc w:val="{jc}"/>' if jc else ''
    return f'<w:p><w:pPr>{pstyle}{together}{shading}<w:bidi/>{spacing}{indent}{align}</w:pPr>{content}</w:p>'


NUMBER_WIDTH = 680


EMU = 9525  # per pixel at 96 dpi
MAX_WIDTH, MAX_HEIGHT = 5_700_000, 7_000_000  # the text area of the page, in EMU


def _drawing(number: int, size: tuple[int, int], fraction: float | None = None) -> str:
    width, height = size[0] * EMU, size[1] * EMU
    target = MAX_WIDTH * fraction if fraction is not None else min(width, MAX_WIDTH)
    scale = min(target / width, MAX_HEIGHT / height)
    width, height = round(width * scale), round(height * scale)
    return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
            f'<wp:extent cx="{width}" cy="{height}"/><wp:docPr id="{number}" name="Picture {number}"/>'
            '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:nvPicPr><pic:cNvPr id="{number}" name="image{number}.jpg"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="img{number}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{width}" cy="{height}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')


TEXT_WIDTH = 9026  # of the page, in twentieths of a point


def _frame(block: Blk, used: list) -> str:
    """One border around paragraphs, each on its own side. The two columns of a list are two cells of a row, with no rule between."""
    half, rows = TEXT_WIDTH // 2, ''
    columns = max(len(row) for row in block.frame_rows)
    for row in block.frame_rows:
        rows += '<w:tr>'
        for cell in row:
            span = columns // len(row)
            content = ''.join(_para(_inline(line.text, used, bold=line.kind == 'heading', italic=line.kind == 'caption')
                                    if line.kind in ('heading', 'caption') else _printed(line.text, line, used), jc=line.frame_align, after=0)
                              for line in cell) or _para('', after=0)
            wide = f'<w:gridSpan w:val="{span}"/>' if span > 1 else ''
            rows += f'<w:tc><w:tcPr><w:tcW w:w="{half * 2 // columns * span}" w:type="dxa"/>{wide}</w:tcPr>{content}</w:tc>'
        rows += '</w:tr>'
    rules = ''.join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>' for side in ('top', 'left', 'bottom', 'right'))
    grid = f'<w:gridCol w:w="{half * 2 // columns}"/>' * columns
    return (f'<w:tbl><w:tblPr><w:bidiVisual/><w:tblW w:w="{half * 2}" w:type="dxa"/><w:tblBorders>{rules}</w:tblBorders></w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid>{rows}</w:tbl>' + _para('', after=0))


def _table(block: Blk, used: list) -> str:
    """A Word table, its first column on the right, with a rule around every cell."""
    widths = [round(width / sum(block.widths) * TEXT_WIDTH) for width in block.widths]
    rows = ''
    for row in block.cells:
        rows, at = rows + '<w:tr>', 0
        for text, columns, rows_on in row:
            span = f'<w:gridSpan w:val="{columns}"/>' if columns > 1 else ''
            span += f'<w:vMerge w:val="{rows_on}"/>' if rows_on else ''
            content = ''.join(_para(_inline(part, used), jc=block.frame_align, after=0) for part in text.split('\n'))
            rows += f'<w:tc><w:tcPr><w:tcW w:w="{sum(widths[at:at + columns])}" w:type="dxa"/>{span}</w:tcPr>{content}</w:tc>'
            at += columns
        rows += '</w:tr>'
    rules = ''.join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>' for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
    return (f'<w:tbl><w:tblPr><w:bidiVisual/><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{rules}</w:tblBorders></w:tblPr>'
            f'<w:tblGrid>{"".join(f"""<w:gridCol w:w="{width}"/>""" for width in widths)}</w:tblGrid>{rows}</w:tbl>'
            + _para('', after=0))  # Word joins two tables that have nothing between them


def document_parts(blocks: list[Blk], notes: list[str], media: list[bytes] | None = None) -> tuple[str, list[str]]:
    """The body xml and the footnotes' xml, one footnote per reference, in the order of the references. The pictures' bytes are
    added to ``media``: picture n is ``word/media/image{n}.jpg``, related as ``img{n}``."""
    numbered = any(_NUMBER.match(block.text) for block in blocks if block.kind == 'verse')
    body, used = [], []
    media = media if media is not None else []
    apart = _set_apart(blocks)
    for at, block in enumerate(blocks):
        close = 0 if at + 1 < len(blocks) and blocks[at + 1].beside else None  # its picture or caption comes right after it
        if at in apart:
            body += [_para('', after=0)] * 2
        if block.kind == 'figure' and not block.image:
            body.append(_para(_run(block.text, color=PICTURE_COLOR), jc='center', after=close, keep=close == 0))
        elif block.kind == 'figure':
            media.append(block.image)
            body.append(_para(_drawing(len(media), block.size, block.fraction), jc='center', after=60 if close is None else close, keep=close == 0))
        elif block.kind == 'table':
            body.append(_frame(block, used) if block.frame_rows else _table(block, used))
        elif block.kind == 'verse':
            match = _NUMBER.match(block.text)
            line = tidy(_NUMBER.sub('', block.text))
            after = 240 if block.last else 0
            content = _printed(line, block, used)
            if not numbered:
                body.append(_para(content, after=after))
            elif match:
                body.append(_para(_run(match.group(1)) + '<w:r><w:tab/></w:r>' + content, after=after,
                                  indent=f'<w:ind w:left="{NUMBER_WIDTH}" w:right="0" w:hanging="{NUMBER_WIDTH}"/>'))
            else:
                body.append(_para(content, after=after, indent=f'<w:ind w:left="{NUMBER_WIDTH}" w:right="0" w:firstLine="0"/>'))
        elif block.kind == 'caption':
            body.append(_para(_inline(block.text, used, italic=True), shade=True, jc='center', after=close, keep=close == 0))
        elif block.kind == 'heading':
            body.append(_para(_inline(block.text, used, bold=True), 'H1'))
        else:
            body.append(_para(_printed(block.text, block, used), jc='both'))
    order = {number: index + 1 for index, number in enumerate(dict.fromkeys(used))}
    xml = ''.join(body)
    xml = re.sub(r'<w:footnoteReference w:id="(\d+)"/>', lambda m: f'<w:footnoteReference w:id="{order[int(m.group(1))]}"/>', xml)
    footnotes = []
    for number in dict.fromkeys(used):
        first, *more = [tidy(text) for text in notes[number - 1].split('\n')]
        footnotes.append(f'<w:footnote w:id="{order[number]}">'
                         + _para('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>' + _run(' ')
                                 + _inline(first, []), 'FT')
                         + ''.join(_para(_inline(text, []), 'FT') for text in more) + '</w:footnote>')
    return xml, footnotes


STYLES = (
    f'<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:cs="{FONT}"/>'
    '<w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:bidi="he-IL"/></w:rPr></w:rPrDefault>'
    '<w:pPrDefault><w:pPr><w:bidi/><w:spacing w:after="120"/></w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/><w:pPr><w:bidi/></w:pPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
    '<w:uiPriority w:val="9"/><w:qFormat/><w:pPr><w:keepNext/><w:bidi/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr>'
    '<w:rPr><w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr></w:style>'
    '<w:style w:type="paragraph" w:styleId="FootnoteText"><w:name w:val="footnote text"/><w:basedOn w:val="Normal"/><w:uiPriority w:val="99"/>'
    '<w:pPr><w:bidi/><w:spacing w:after="0"/></w:pPr><w:rPr><w:sz w:val="20"/><w:szCs w:val="20"/></w:rPr></w:style>'
    '<w:style w:type="character" w:styleId="FootnoteReference"><w:name w:val="footnote reference"/><w:uiPriority w:val="99"/>'
    '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style></w:styles>'
)


def export(store, target: Path, *, pictures: str = 'mark', straighten_pictures=True, frame_text=True) -> dict:
    """Write the book as a Ben-Yehuda Word file. Returns {"pages", "undone", "strong"} like the other Word exports.
    ``pictures`` as in ``pages_of``."""
    from . import _check_editor_lock

    target = Path(target)
    _check_editor_lock(target)
    ODD[0] = 0
    pages, undone, strong, notes = pages_of(store, pictures, straighten_pictures=straighten_pictures, frame_text=frame_text, emphasis=True)
    media: list[bytes] = []
    body, footnotes = document_parts(paragraphs(pages), notes, media)
    ns = (f'xmlns:w="{W}" xmlns:r="{R}"')
    content_types = 'application/vnd.openxmlformats-officedocument.wordprocessingml.'
    files = {
        '[Content_Types].xml': (f'{XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                                '<Default Extension="xml" ContentType="application/xml"/>'
                                '<Default Extension="jpg" ContentType="image/jpeg"/>'
                                f'<Override PartName="/word/document.xml" ContentType="{content_types}document.main+xml"/>'
                                f'<Override PartName="/word/styles.xml" ContentType="{content_types}styles+xml"/>'
                                f'<Override PartName="/word/footnotes.xml" ContentType="{content_types}footnotes+xml"/>'
                                f'<Override PartName="/word/settings.xml" ContentType="{content_types}settings+xml"/></Types>'),
        '_rels/.rels': f'{XML}<Relationships xmlns="{P}"><Relationship Id="r1" Type="{R}/officeDocument" Target="word/document.xml"/></Relationships>',
        'word/_rels/document.xml.rels': (f'{XML}<Relationships xmlns="{P}">'
                                         f'<Relationship Id="s" Type="{R}/styles" Target="styles.xml"/>'
                                         f'<Relationship Id="f" Type="{R}/footnotes" Target="footnotes.xml"/>'
                                         f'<Relationship Id="t" Type="{R}/settings" Target="settings.xml"/>'
                                         + ''.join(f'<Relationship Id="img{n}" Type="{R}/image" Target="media/image{n}.jpg"/>'
                                                   for n in range(1, len(media) + 1)) + '</Relationships>'),
        'word/settings.xml': f'{XML}<w:settings {ns}><w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr></w:settings>',
        'word/styles.xml': XML + STYLES,
        'word/footnotes.xml': (f'{XML}<w:footnotes {ns}><w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
                               '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
                               + ''.join(footnotes) + '</w:footnotes>'),
        'word/document.xml': (f'{XML}<w:document {ns}><w:body>{body}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                              '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/><w:bidi/></w:sectPr></w:body></w:document>'),
    }
    fd, temp = tempfile.mkstemp(prefix='.' + target.name + '.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w+b') as handle, zipfile.ZipFile(handle, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
            for number, data in enumerate(media, 1):
                archive.writestr(f'word/media/image{number}.jpg', data)
        try:
            _check_editor_lock(target)
            os.replace(temp, target)
        except PermissionError as error:
            raise PartError('file_open') from error
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {'pages': len(store.book().pages), 'undone': undone, 'strong': strong, 'odd': ODD[0]}


def text_of(blocks: list[Blk], notes: list[str]) -> str:
    """The same paragraphs, joins and tidying as the Word file, as plain text: a blank line between paragraphs, a heading
    and a caption on lines of their own, verse a line each with a blank line between stanzas, a footnote reference as ``[n]``
    and the notes listed after the text, numbered in the order of their references. A picture is its mark. A table has a line for each
    row, with ``|`` between the cells."""
    body, used = [], []

    def refs(text: str) -> str:
        def number(match):
            n = int(match.group(1))
            if n not in used:
                used.append(n)
            return f'[{used.index(n) + 1}]'
        return _REF.sub(number, text)

    verse = []
    apart = _set_apart(blocks)
    gaps: dict[int, str] = {}  # what stands before a part of the text, where it is not one empty line
    for at, block in enumerate(blocks):
        if at in apart or block.beside:
            if verse:
                body.append('\n'.join(verse))
                verse = []
            gaps[len(body)] = '\n\n\n' if at in apart else '\n'
        if block.kind == 'verse':
            match = _NUMBER.match(block.text)
            line = refs(tidy(_NUMBER.sub('', block.text)))
            verse.append(f'{{{match.group(1)}}} {line}' if match else line)
            if block.last:
                body.append('\n'.join(verse))
                verse = []
            continue
        if verse:
            body.append('\n'.join(verse))
            verse = []
        body.append(refs(block.text))
    if verse:
        body.append('\n'.join(verse))
    for index, number in enumerate(used, 1):
        body.append(f'[{index}] ' + '\n'.join(tidy(text) for text in notes[number - 1].split('\n')))
    out = ''
    for n, part in enumerate(body):
        if part.strip():
            out += (gaps.get(n, '\n\n') if out else '') + part
    return out + '\n'


def export_text(store, target: Path, *, keep_marks: bool = True, pictures: str = 'mark') -> dict:
    """Write the book as a Ben-Yehuda text file: what the Word file holds, in plain text (see ``text_of``).
    ``pictures`` is ``none`` to leave out the marks at their places."""
    target = Path(target)
    ODD[0] = 0
    pages, undone, strong, notes = pages_of(store, 'none' if pictures == 'none' else 'mark')
    body = text_of(paragraphs(pages), notes)
    if not keep_marks:
        body = '\n'.join(typed.plain(body.split('\n')))
    fd, temp = tempfile.mkstemp(prefix='.' + target.name + '.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(body)
        try:
            os.replace(temp, target)
        except PermissionError as error:
            raise PartError('file_open') from error
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {'pages': len(store.book().pages), 'undone': undone, 'marks': keep_marks, 'strong': strong}
