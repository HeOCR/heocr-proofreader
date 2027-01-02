"""The "proofreading-ready" export: the text a proofreader or typesetter can use directly.

* Hard paragraph breaks only, never soft line breaks: prose lines of one paragraph are joined into one paragraph, and every
  line of a poem is a paragraph of its own.
* The printed page number is a separate marker at the end of its page, never in the text of the page. The page's lines come
  in the reading order of the draft, so a two-column page flows from its first column into the next.
* A word split at the end of a line by a hyphen or a maqaf is joined when the two halves form a word of the lexicon. A real
  maqaf compound keeps its maqaf.
* No space before ? ! : ; . , ) and none after (.
* Letter-spaced emphasis (מ ו ד ג ש) is one word marked bold.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from heocr_proofreader import marks as typed
from heocr_proofreader.pictures import shown

from ._structure import structured

READY = 'proofreading-ready'
LAYOUT = 'layout'
PRESETS = (READY, LAYOUT)
REF_OPEN, REF_CLOSE = '\ue010', '\ue011'  # the place of a note in the text
_REF = re.compile(f'{REF_OPEN}(\\d+)\\|(\\^?)([^{REF_CLOSE}]*){REF_CLOSE}')

_SKIP = ('running_head', 'page_number')
_DASHES = r'־‐‑\-'
_TAIL = re.compile(rf'([^\s{_DASHES}]+)([{_DASHES}])$')
_TRAILING = '.,;:!?)]}"\'”’״׳»…'
_NIQQUD = '֑-ׇ'
_SPACED = re.compile(rf'(?<![\w{_NIQQUD}])(?:[א-ת][{_NIQQUD}]*[  ]){{3,}}[א-ת][{_NIQQUD}]*(?![\w{_NIQQUD}])')
_BEFORE = re.compile(r'[ \t ]+(?=[?!:;.,)])')
_HYPHEN = re.compile(rf'(?<=[א-ת{_NIQQUD}])["\'״׳]?[-‐‑](?=["\'״׳]?[א-ת])')
_AFTER_OPEN = re.compile(r'\([ \t ]+')


@dataclass
class Block:
    kind: str  # 'text', 'heading', 'verse', 'footnote' or 'marker'
    text: str
    last: bool = False  # the last line of a stanza, with another stanza under it


def known(word: str) -> bool:
    from heocr_proofreader.deciding._doubt import _known, unpointed

    word = unpointed(word)
    return len(word) > 1 and _known(word)


def _core(word: str) -> str:
    return word.strip(_TRAILING + '([{"\'“‘„«*')


# Words that stand before a maqaf ("על־ידי", "אי־אפשר"), also with a prefix ("שעל־ידי"). Only those with which some compound is a word
# without its maqaf too: "עלידי" and "קולנוע" are in the lexicon, "ביתספר" is not.
_BEFORE_MAQAF = frozenset("""אב אי אל אף את בא בו בי בן בר בת גב גם גן דו די דם דק הא הן זה זו חד חי טל יד יש כד כה כח כי כך כל כן כף לא לב לו לי מה מי מן מס
נא עד עז על עם עץ פה פי צו קו קל רב רם רע שב שם שר תא תו תל תת אין אנטי בין בלי בלתי חוץ חצי כדור פרו קול שאר תלת""".split())

# Words that stand after a maqaf ("שודד־ים", "זמן־מה", "אחרי־כן"). With the word before them they can spell another word.
_AFTER_MAQAF = frozenset('ים מה כן נא עשר עשרה קן הן זה זו יורק'.split())


def _broken(left: str, right: str) -> bool:
    """Whether a word that is in the lexicon, printed with a maqaf where the line ends, is one word that the line broke, although
    each half could be a word too: the lexicon has many short fragments."""
    from heocr_proofreader.deciding._doubt import unpointed

    left = unpointed(left)
    if len(left) < 2 or left[-1:] in "םןץףך":
        return False  # a final letter ends a word
    return not any(left[n:] in _BEFORE_MAQAF for n in range(len(left) - 1) if n < 4 and not left[:n].strip("ושהבכלמ"))


class BookWords:
    """What the lines of a book hold away from their ends: its words, and the pairs that it joins by a maqaf. A name or a rare word that
    a line broke is in no lexicon, but often it stands whole elsewhere in the book."""

    def __init__(self, lines=()):
        from heocr_proofreader.deciding._doubt import unpointed

        self.words, self.pairs = set(), set()
        for line in lines:
            for at, text in enumerate(words := line.split()):
                if at + 1 == len(words) and _TAIL.search(text):
                    continue
                pieces = [unpointed(_core(piece)) for piece in re.split(f'[{_DASHES}]', _core(text))]
                if len(pieces) == 1:
                    self.words.add(pieces[0])
                self.pairs.update(zip(pieces, pieces[1:]))

    def _whole(self, word: str) -> bool:
        """The word itself, or the word with or without one letter such as ו or ה before it."""
        return word in self.words or len(word) > 5 and (
            word[0] in 'ושהבכלמ' and word[1:] in self.words or any(letter + word in self.words for letter in 'ושהבכלמ'))

    def broken(self, left: str, right: str) -> bool | None:
        """Whether the line broke this word, or None when the book doesn't tell."""
        if (left, right) in self.pairs:
            return False
        return True if len(left + right) > 3 and left[-1:] not in 'םןץףך' and self._whole(left + right) else None


def join(before: str, after: str, *, broken: bool | BookWords = False) -> str:
    """The text of two printed lines of one paragraph. With ``broken``, a known word is also made whole when both halves could be
    words, but for the words that take a maqaf. The words of the book, given there, decide first."""
    from heocr_proofreader.deciding._doubt import unpointed

    before, after = before.rstrip(), after.lstrip()
    if not before or not after:
        return before + after
    tail = _TAIL.search(before)
    if tail:
        left, dash = _core(tail.group(1)), tail.group(2)
        first = after.split(None, 1)[0]
        right = re.split(f'[{_DASHES}]', _core(first))[0]  # a second maqaf may follow
        if left and right:
            whole = known(left + right)
            seen = broken.broken(unpointed(left), unpointed(right)) if isinstance(broken, BookWords) else None
            if seen is not None:
                whole = seen
            elif whole and broken:
                whole = _broken(left, right)
            elif dash == '־':
                whole = whole and not (known(left) and known(right))
            if whole and not (unpointed(right) in _AFTER_MAQAF and known(left)):
                return before[:tail.start(2)] + after
        return before + after  # not joined: the dash stays and there is no space after it
    return before + ' ' + after


def doubtful_split(before: str, after: str, book: BookWords) -> str | None:
    """The word cut by the end of a line, as ``join`` writes it, when that may be wrong. With a maqaf, when nothing tells that it has one:
    not the book, not a final letter, and not two halves that are words and make none together. Whole, when it is not in the lexicon."""
    from heocr_proofreader.deciding._doubt import unpointed

    before, after = before.rstrip(), after.lstrip()
    tail = _TAIL.search(before)
    if not tail or not after:
        return None
    left, right = _core(tail.group(1)), re.split(f'[{_DASHES}]', _core(after.split(None, 1)[0]))[0]
    if not all(re.fullmatch(f'[א-ת{_NIQQUD}"\'״׳]+', half) for half in (left, right)):
        return None
    if not join(before, after, broken=book).startswith(before):
        return None if known(left + right) else left + right
    if unpointed(left)[-1:] in 'םןץףך':
        return None
    if book.broken(unpointed(left), unpointed(right)) is not None or known(left) and known(right) and not known(left + right):
        return None
    return f'{left}־{right}'


def _spaced_bold(text: str) -> str:
    """Letter-spaced emphasis is one bold word. Inside bold that the proofreader typed it is bold already."""
    if not typed.paired([text]):
        return text
    parts = typed.split_bold(text)
    for i, part in enumerate(parts):
        mark = '' if i % 2 else '**'
        parts[i] = _SPACED.sub(lambda m: mark + re.sub(r'[ \u00a0]', '', m.group()) + mark, part)
    return '**'.join(parts)


def tidy(text: str, *, bold: bool = True) -> str:
    """Letter-spaced emphasis becomes one bold word (not without ``bold``: the page's stars are plain text); the spaces
    before ? ! : ; . , ) and after ( go. Hebrew words are joined by a maqaf, which the readers often give as a hyphen, and a long dash
    is the one dash of Hebrew."""
    text = _HYPHEN.sub(lambda m: m.group()[:-1] + '־', text)
    text = re.sub('[—―]', '–', text)
    if bold:
        text = _spaced_bold(text)
    return _AFTER_OPEN.sub('(', _BEFORE.sub('', text))


def page_blocks(lines) -> list[Block]:
    """One page's paragraphs, then its printed page number as a marker."""
    lines = [line for line in lines if line.text.strip()]
    blocks: list[Block] = []
    previous = None
    for line in lines:
        if line.kind in _SKIP:
            continue
        same = (previous is not None and line.kind in ('text', 'footnote', 'caption') and previous.kind == line.kind
                and line.starts is not True and previous.paragraph == line.paragraph)
        text = line.text.strip()
        if same:
            blocks[-1].text = join(blocks[-1].text, text)
        else:
            if (previous is not None and previous.kind == line.kind == 'verse'
                    and (line.starts is True or previous.paragraph != line.paragraph)):
                blocks[-1].last = True
            blocks.append(Block('text' if line.kind == 'caption' else line.kind, text))
        previous = line
    bold = typed.paired(block.text for block in blocks)
    for block in blocks:
        block.text = tidy(block.text, bold=bold)
    numbers = [line.text.strip() for line in lines if line.kind == 'page_number']
    if numbers:
        blocks.append(Block('marker', f'[עמ׳ {" ".join(numbers)}]'))
    return blocks


def ready_pages(store, notes: list[tuple[str, str]] | None = None) -> tuple[list[list[Block]], list[str], int]:
    """With ``notes``, each note that has a place in the text goes there as its mark and its text, and its number stands at the
    place. Without, the notes are lines of the text."""
    book, undone, strong = store.book(), [], 0
    texts = [shown(text) if (text := store.text(page)) else None for page in book.pages]
    for page, text in zip(book.pages, texts):
        if store.page(page).state != 'done':
            undone.append(page)
        strong += sum(t.mark == 'strong' for t in text.tokens()) if text else 0
    rows = [[line for line in text.lines if line.text.strip()] if text else [] for text in texts]
    from ._notes import linked, note_mark, note_text, part_notes, with_raised

    if notes is None:
        rows = [[with_raised(line) for line in lines] for lines in structured(rows)]
    else:
        rows = structured([part_notes(lines) for lines in rows])
        found = linked(rows)
        notes.extend((note_mark(note, rows), note_text(note, rows)) for note in found)
        rows = _with_places(rows, found)
    return [blocks for lines in rows if (blocks := page_blocks(lines))], undone, strong


def _with_places(pages, notes):
    """The pages without the rows of the notes, a note's number and its mark in the place of the mark."""
    from ._notes import raised

    places, gone = {}, set()
    for number, note in enumerate(notes, 1):
        gone.update(place for paragraph in note.paragraphs for place in paragraph)
        for ref in note.refs:
            places.setdefault((ref.page, ref.row), {}).setdefault(ref.col, []).append((ref.start, ref.stop, number, ref))
    out = []
    for page, lines in enumerate(pages):
        out.append([])
        for row, line in enumerate(lines):
            if (page, row) in gone:
                continue
            tokens = []
            for col, token in enumerate(token for token in line.tokens if token.text.strip()):
                text, at = '', 0
                for start, stop, number, ref in sorted(places.get((page, row), {}).get(col, ()), key=lambda place: place[0]):
                    text += f'{raised(token, at, start)}{REF_OPEN}{number}|{"^" if ref.raised else ""}{ref.shown}{REF_CLOSE}'
                    at = stop
                tokens.append(replace(token, text=text + raised(token, at, len(token.text)), sup=[]))
            out[-1].append(replace(line, tokens=tokens))
    return out


def ready_paragraphs(pages, notes) -> tuple[list[tuple[str, str]], list[str]]:
    """Word paragraphs (style kind, content xml) and the footnotes; typed marks become real bold and superscript."""
    from types import SimpleNamespace

    from . import Marking, footnote_reference, paragraph, run

    def marking_of(texts):
        return Marking([SimpleNamespace(tokens=[SimpleNamespace(text=text) for text in texts])])

    out = []
    for blocks, state in zip(pages, typed.across([' '.join(block.text for block in blocks) for blocks in pages])):
        marking = Marking(state=state)
        for block in blocks:
            if block.kind in ('marker', 'footnote') and not typed.has_marks(block.text):  # bold that goes on over the page is not theirs
                out.append(('text', ''.join(Marking().token(block.text))))
                continue
            content, at = [], 0
            for ref in _REF.finditer(block.text):
                if ref.start() > at:
                    content += marking.token(block.text[at:ref.start()], block.text[ref.start():])
                content.append(footnote_reference(int(ref[1]), ref[3], bool(ref[2])))
                at = ref.end()
            if at < len(block.text) or not content:
                content += marking.token(block.text[at:])
            out.append(('heading' if block.kind == 'heading' else 'stanza' if block.last else 'text', ''.join(content)))
    footnotes = []
    for ident, (mark, text) in enumerate(notes, 1):
        parts = [tidy(part, bold=typed.paired([text])) for part in text.split('\n')]
        marking = marking_of(parts)
        first, *more = [''.join(marking.token(part)) for part in parts]
        label = (f'<w:bookmarkStart w:id="{2 * ident - 1}" w:name="ProofreaderFootnote_{ident}"/>'
                 f'<w:bookmarkEnd w:id="{2 * ident - 1}"/>{run(mark)}{run(" ")}')
        footnotes.append(f'<w:footnote w:id="{ident}">{paragraph(label + first)}{"".join(map(paragraph, more))}</w:footnote>')
    return out, footnotes
