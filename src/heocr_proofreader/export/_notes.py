"""Find the printed notes of a book and the places in its text that they belong to.

A note is linked only when one place and one note carry the same mark; everything else stays in the text, where it was read. The
rules for a note that runs over the page, for its further paragraphs and for a mark that was not read come from HeOCR_Join, a
script that a volunteer proofreader (GitHub: ehud-s) wrote and shared in issue 291; the code here is new.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
import re

from heocr_proofreader import marks as typed
from heocr_proofreader.layout_marks import begins_note, body_mark, note_key, note_start

from ._ready import join

_AFTER = ('page_number', 'running_head')
_MARGIN = ('page_number', 'running_head', 'footnote')
_TYPED_REF = re.compile(r'\[\^([^\[\]\s]{1,12})\](?!:)')
_RAISED_REF = re.compile(r'\^\{(\d{1,3}|\*+)\}')
_RAISED_START = re.compile(r'^\s*\(?\^\{(\d{1,3}|\*+)\}\)?')
_LABEL = re.compile(r'[0-9⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}|\*+')
_ENDED = re.compile(r'[.!?…׃]["\'”’״׳»)\]]*$')


def part_notes(lines):
    """Give every note its own rows where the print sets one behind the other: "¹) שם. ²) כתב יד"."""
    out = []
    for line in lines:
        starts = [i for i, token in enumerate(line.tokens) if i and begins_note(token.text)] if line.kind == 'footnote' else []
        if not starts:
            out.append(line)
            continue
        edges = [0, *starts, len(line.tokens)]
        out += [replace(line, id=f'{line.id}/{k}' if k else line.id, tokens=line.tokens[a:b], starts=True if k else line.starts)
                for k, (a, b) in enumerate(zip(edges, edges[1:]))]
    return out


@dataclass
class Ref:
    """A note's mark in the text: letters ``start`` to ``stop`` of a word."""

    page: int
    row: int
    col: int  # among the row's words that are not empty
    start: int
    stop: int
    shown: str  # the mark as the page shows it
    raised: bool = False  # the proofreader raised it: its letters are ordinary ones
    typed: bool = False
    sure: bool = True  # nothing but a note's mark looks like it

    @property
    def place(self):
        return self.page, self.row, self.col, self.start


@dataclass
class Note:
    refs: list[Ref]
    paragraphs: list[list[tuple[int, int]]]  # of each paragraph, its rows as (page, row)
    label: int = 0  # how many letters at the head of the first row are the note's mark
    typed: bool = False  # the mark is the proofreader's [^1]:, which is not printed


@dataclass
class _Group:
    rows: list[int]
    key: str | None = None
    label: int = 0
    typed: bool = False
    note: Note | None = field(default=None, repr=False)


def _start(line):
    """The key of the mark that opens a note, how many letters it takes, and whether it is a typed one."""
    text = line.text
    if found := typed.NOTE_LINE.match(text):
        bracket = re.match(r'[()]\s+', found.group(2))  # of the printed mark, whose number was typed anew
        return note_key(found.group(1)), found.start(2) + (bracket.end() if bracket else 0), True
    if mark := note_start(text):
        return note_key(mark), text.index(mark) + len(mark), False
    if found := _RAISED_START.match(text):
        return found.group(1), found.end(), False
    first = next((token for token in line.tokens if token.text), None)
    for start, stop in first.sup if first else ():  # a raised number that touches the note's first word
        if first.text[:start] in ('', '(') and _LABEL.fullmatch(first.text[start:stop]):
            return note_key(first.text[start:stop]), stop + (first.text[stop:stop + 1] == ')'), False
    return None, 0, False


def _groups(lines):
    """The notes at the foot of a page, and the typed notes that stand anywhere else."""
    edge = len(lines)
    while edge and lines[edge - 1].kind in _AFTER:
        edge -= 1
    first = edge
    while first and lines[first - 1].kind == 'footnote':
        first -= 1
    foot, apart = [], []
    for row in range(first):
        line, before = lines[row], lines[row - 1] if row else None
        if typed.NOTE_LINE.match(line.text):
            apart.append(_Group([row], *_start(line)))
        elif (apart and apart[-1].rows[-1] == row - 1 and line.kind == before.kind and line.kind in ('text', 'footnote')
                and line.paragraph == before.paragraph and line.starts is not True and not _start(line)[0]):
            apart[-1].rows.append(row)
    for row in range(first, edge):
        line = lines[row]
        key, label, own = _start(line)
        if key is not None or not foot or line.starts is True or lines[row - 1].paragraph != line.paragraph:
            foot.append(_Group([row], key, label, own))
        else:
            foot[-1].rows.append(row)
    return foot, apart


def _refs(page, lines, taken):
    found = defaultdict(list)
    for row, line in enumerate(lines):
        if row in taken or line.kind in _MARGIN:
            continue
        for col, token in enumerate(token for token in line.tokens if token.text.strip()):
            text, spans = token.text, []

            def add(key, start, stop, shown, **more):
                if not any(start < b and a < stop for a, b in spans):
                    spans.append((start, stop))
                    found[note_key(key)].append(Ref(page, row, col, start, stop, shown, **more))

            for match in _TYPED_REF.finditer(text):
                add(match.group(1), *match.span(), match.group(1), typed=True)
            for match in _RAISED_REF.finditer(text):
                add(match.group(1), *match.span(), match.group(1), raised=True)
            for start, stop in token.sup:
                if _LABEL.fullmatch(text[start:stop]) and not (text[start - 1:start].isdigit() or text[stop:stop + 1].isdigit()):
                    add(text[start:stop], start, stop, text[start:stop], raised=True)
            if line.kind in ('text', 'verse'):
                for word in re.finditer(r'\S+', text):
                    if match := body_mark(word[0], col > 0 or word.start() > 0):
                        key, (start, stop) = match
                        mark = word[0][start:stop]
                        add(key, word.start() + start, word.start() + stop, mark, sure=any(ch in '⁰¹²³⁴⁵⁶⁷⁸⁹' for ch in mark))
    return found


def _between(foot, refs):
    """The mark of a note was not read, but the notes before and after it are 4 and 6 and the text has one 4, 5 and 6."""
    keys = Counter(group.key for group in foot)
    for left, group, right in zip(foot, foot[1:], foot[2:]):
        if group.key is not None or not (left.key and right.key and left.key.isdecimal() and right.key.isdecimal()):
            continue
        run = [str(int(left.key) + step) for step in range(3)]
        if run[2] == right.key and not keys[run[1]] and all(len(refs.get(key, ())) == 1 for key in run) \
                and sorted(run, key=lambda key: refs[key][0].place) == run:
            group.key = run[1]


def linked(pages):
    """The notes of consecutive pages (each a list of lines) that have a place in the text, page after page."""
    notes = []
    before = None  # the last note of the page before, when its page ends in the middle of it
    for page, lines in enumerate(pages):
        foot, apart = _groups(lines)
        groups = [*foot, *apart]
        refs = _refs(page, lines, {row for group in groups for row in group.rows})
        _between(foot, refs)
        keys = Counter(group.key for group in groups)
        pairs = []
        for group in groups:
            places = refs.get(group.key, []) if group.key is not None and keys[group.key] == 1 else []
            if group.typed and (own := [ref for ref in places if ref.typed]):
                places = own  # the person may refer to one note twice
            elif len(places) != 1:
                continue
            pairs.append((places, group))
        # Word places the notes in reference order. Keep their exact print order
        # as ordinary text if the marks contradict that order.
        printed = [(places, group) for places, group in pairs if not group.typed]
        if [places[0].place for places, _ in printed] != sorted(places[0].place for places, _ in printed):
            pairs = [pair for pair in pairs if pair[1].typed]
        for places, group in pairs:
            group.note = Note(places, [[(page, row) for row in group.rows]], group.label, group.typed)
            notes.append(group.note)
        have = {group.key for group in groups if group.note}
        settled = not any(ref.sure or _LABEL.fullmatch(key) for key, own in refs.items() if key not in have for ref in own)

        opening = next((i for i, group in enumerate(foot) if group.key is not None), len(foot))
        if before and opening and _goes_on(before[1], foot[opening].key if opening < len(foot) else None, settled):
            note = before[0]
            for i, group in enumerate(foot[:opening]):
                rows = [(page, row) for row in group.rows]
                if i:
                    note.paragraphs.append(rows)
                else:
                    note.paragraphs[-1].extend(rows)
                group.note = note
        if settled:  # no mark of the page is without its note, so a paragraph without a mark belongs to the note over it
            for above, group in zip(foot, foot[1:]):
                if group.key is None and group.note is None and above.note:
                    above.note.paragraphs.append([(page, row) for row in group.rows])
                    group.note = above.note
        last, key = (foot[-1].note, next((group.key for group in reversed(foot) if group.key is not None), before and before[1])) if foot else (None, None)
        before = (last, key) if last and not _ENDED.search(lines[foot[-1].rows[-1]].text.rstrip()) else None
    return notes


def _goes_on(key, following, settled):
    """The rows without a mark that open the foot of a page belong to the note that the page before did not end: the next note there
    has the next number, or it is the first of its page and no mark in the text looks for a note."""
    if following is None:
        return settled
    if key.isdecimal() and following == str(int(key) + 1):
        return True
    return settled and following in ('1', '*')


def without_label(line, letters):
    """The line without so many letters at its head."""
    tokens = []
    for token in line.tokens:
        if letters <= 0:
            tokens.append(token)
            continue
        if not token.text:
            continue
        rest = token.text[letters:].lstrip()
        cut = len(token.text) - len(rest)
        letters -= len(token.text) + 1  # and the space after it
        if rest:
            tokens.append(replace(token, text=rest, sup=[[max(0, a - cut), b - cut] for a, b in token.sup if b > cut]))
    return replace(line, tokens=tokens)


def raised(token, start, stop):
    """Part of a word, with the letters that the proofreader raised in the typed form ^{2}. It takes up to 12 letters and vowel marks
    (``marks``), so a longer part has more than one."""
    out, at = '', start
    for a, b in token.sup:
        if at <= a < b <= stop and not re.search(r'[\s{}]', token.text[a:b]):
            pieces = re.findall(r'.{1,12}(?![\u0591-\u05c7])', token.text[a:b])
            out, at = f'{out}{token.text[at:a]}{"".join(f"^{{{piece}}}" for piece in pieces)}', b
    return out + token.text[at:stop]


def with_raised(line):
    """The line with its raised letters in the typed form, for a text file."""
    if not any(token.sup for token in line.tokens):
        return line
    return replace(line, tokens=[replace(token, text=raised(token, 0, len(token.text)), sup=[]) for token in line.tokens])


def note_text(note, pages):
    """A note without its mark, a line for each of its paragraphs."""
    paragraphs = []
    for places in note.paragraphs:
        text = ''
        for page, row in places:
            line = pages[page][row]
            if (page, row) == note.paragraphs[0][0]:
                line = without_label(line, note.label)
            words = ' '.join(raised(token, 0, len(token.text)) for token in line.tokens if token.text.strip()).strip()
            text = join(text, words) if text else words
        paragraphs.append(text)
    return '\n'.join(paragraphs)


def note_mark(note, pages):
    """The mark at the head of a note, as the print or the proofreader has it."""
    page, row = note.paragraphs[0][0]
    return not note.typed and pages[page][row].text[:note.label].strip() or note.refs[0].shown
