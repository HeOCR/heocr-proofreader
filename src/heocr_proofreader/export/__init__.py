"""Export proofread text as a small, self-contained Word document."""
from __future__ import annotations

from contextlib import contextmanager
import os
import re
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from heocr_proofreader.model import TextLine, Token
from heocr_proofreader.parts import PartError
from heocr_proofreader.pictures import shown
from heocr_proofreader.store import Store

from heocr_proofreader import marks as typed
from ._notes import linked, note_mark, part_notes, raised as with_marks, without_label
from ._structure import structured
from . import _ready, _benyehuda, _emphasis
from ._text import export_text  # noqa: F401
from ._changes import export_changes, write_file  # noqa: F401
from ._paragraphs import BODY_KINDS, MARGIN_KINDS, page_breaks, printed_body
from ._speakers import inline_end, label_end, standalone
from ._verse import printed_rows, stanza_breaks

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
RPR = '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:rtl/><w:lang w:bidi="he-IL"/></w:rPr>'
LINE_BREAK = f'<w:r>{RPR}<w:br/></w:r>'
TAB = f'<w:r>{RPR}<w:tab/></w:r>'
NOTE_LABEL_CONTROL = '\u200b'


def run(text: str, raised: bool = False, bold: bool = False, italic: bool = False) -> str:
    props = RPR
    if bold:
        props = props.replace('<w:rtl/>', '<w:b/><w:bCs/><w:rtl/>')
    if italic:
        props = props.replace('<w:rtl/>', '<w:i/><w:iCs/><w:rtl/>')
    if raised:
        props = props.replace('<w:rtl/>', '<w:vertAlign w:val="superscript"/><w:rtl/>')
    return f'<w:r>{props}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _raised_runs(value: str, sup: list[list[int]]) -> list[str]:
    """The text in runs, the proofreader's superscript letters raised."""
    parts, end = [], 0
    for start, stop in sup:
        if 0 <= end <= start < stop <= len(value):
            if start > end:
                parts.append(run(value[end:start]))
            parts.append(run(value[start:stop], True))
            end = stop
    if end < len(value):
        parts.append(run(value[end:]))
    return parts


def footnote_reference(ident: int, mark: str, raised: bool = False) -> str:
    # Word uses one label at both ends of a note, even when the printed
    # superscript and the label at the foot use different signs. Reserve
    # the native label for layout and render each printed mark once.
    return (f'<w:r>{RPR}<w:footnoteReference w:id="{ident}" w:customMarkFollows="1"/>'
            f'<w:t>{NOTE_LABEL_CONTROL}</w:t></w:r>'
            f'<w:hyperlink w:anchor="ProofreaderFootnote_{ident}">{run(mark, raised)}</w:hyperlink>')


def paragraph(content: str, kind: str = "text") -> str:
    heading = {'heading': 'Heading1', 'poem_title': 'Heading2'}.get(kind)
    style = f'<w:pStyle w:val="{heading}"/>' if heading else ''
    # The tab stop is measured from the right edge of the RTL text area.
    tabs = '<w:tabs><w:tab w:val="left" w:pos="4500"/></w:tabs>' if kind == 'verse' else ''
    spacing = '<w:spacing w:after="200"/>' if kind in ("verse", "stanza") else ''
    return f'<w:p><w:pPr>{style}{tabs}<w:bidi/>{spacing}</w:pPr>{content}</w:p>'


def _heading(level: int, size: int) -> str:
    return (f'<w:style w:type="paragraph" w:styleId="Heading{level}"><w:name w:val="heading {level}"/>'
            f'<w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/>'
            f'<w:outlineLvl w:val="{level - 1}"/></w:pPr>'
            f'<w:rPr><w:b/><w:bCs/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr></w:style>')


def _same_paragraph(before: TextLine | None, after: TextLine) -> bool:
    return (before is not None and before.kind == after.kind and after.kind in (*BODY_KINDS, 'footnote')
            and after.starts is not True and before.paragraph == after.paragraph)


def _verse_subtitle(title: TextLine, line: TextLine | None, following: TextLine | None) -> bool:
    if (not line or not following or following.kind != 'verse'
            or line.kind not in ('text', 'heading') or line.by == 'user'):
        return False
    if re.fullmatch(r'\[[^\[\]]{1,60}\]', line.text.strip()):
        return True
    if line.kind != 'text' or not line.box or not title.box:
        return False
    left, top, right, bottom = line.box
    title_left, title_top, title_right, title_bottom = title.box
    return (right - left < .6 * (title_right - title_left)
            and bottom - top <= title_bottom - title_top
            and abs(left + right - title_left - title_right) < .08
            and 0 < top - title_top <= .10)


class Marking:
    """One page's typed marks (**bold**, ^{12}): whether they count, and bold still open."""

    def __init__(self, lines=(), state: tuple[bool, bool] | None = None):
        """``state``: the page's place among the others (``marks.across``)."""
        self.on, self.bold = state or (typed.paired(token.text for line in lines for token in line.tokens), False)

    @contextmanager
    def aside(self, apart: bool):
        """Bold that goes on over a page is not that of what stands between: notes, a running head, a page number."""
        bold, self.bold = self.bold, self.bold and not apart
        yield
        if apart:
            self.bold = bold

    def runs(self, found) -> list[str]:
        return [run(f'[^{piece.note}]', bold=piece.bold) if piece.note is not None else run(piece.text, piece.raised, piece.bold)
                for piece in found]

    def token(self, value: str, then: str = '') -> list[str]:
        if not self.on or not (self.bold or typed.has_marks(value)):
            return [run(value)]
        found, self.bold = typed.pieces(value, self.bold, then)
        return self.runs(found)


def _line_runs(line, text, comments, anchored, *, split=None, references=None, cue=0, marking=None, styles=None):
    refs = references or {}
    parts = []
    tokens = [token for token in line.tokens if token.text.strip()]
    if cue and not refs and not any(token.sup for token in tokens) and not (
            marking and marking.on and (marking.bold or typed.has_marks(line.text))) and not any(note.token in {token.id for token in tokens} for note in text.notes):
        # A cue can span several tokens. Keep it in one run and keep the
        # exact separator before any stage direction or speech.
        parts.append(run(line.text[:cue]))
        if line.text[cue:]:
            parts.append(run(line.text[cue:]))
        return parts

    for index, token in enumerate(tokens):
        if index:
            parts.append(TAB if index == split else run(' '))
        attached = [note for note in text.notes if note.token == token.id]
        first_comment = len(comments)
        for note in attached:
            anchored.add(note.id)
            cid = len(comments)
            comments.append(f'<w:comment w:id="{cid}" w:author="Proofreader">{paragraph(run(note.text))}</w:comment>')
            parts.append(f'<w:commentRangeStart w:id="{cid}"/>')
        value = token.text

        def letters(start, stop):
            if start >= stop:
                return []
            if styles and token.id in styles and not refs and not marking.bold and not typed.has_marks(value):
                bold, italic = styles[token.id]
                return [run(value[start:stop], bold=bold, italic=italic)]
            if token.sup and marking and marking.on and (marking.bold or '**' in value):
                return marking.token(with_marks(token, start, stop), value[stop:])  # raised and bold
            if token.sup:
                return _raised_runs(value[start:stop], [[a - start, b - start] for a, b in token.sup if start <= a and b <= stop])
            return marking.token(value[start:stop], value[stop:]) if marking else [run(value[start:stop])]

        end = 0
        for start, stop, ident, shown_mark, raised in refs.get(index, ()):
            parts += letters(end, start)
            parts.append(footnote_reference(ident, shown_mark, raised))
            end = stop
        parts += letters(end, len(value))
        for cid in reversed(range(first_comment, len(comments))):
            parts.append(f'<w:commentRangeEnd w:id="{cid}"/><w:r>{RPR}<w:commentReference w:id="{cid}"/></w:r>')
    return parts


def _check_editor_lock(target: Path) -> None:
    if not target.exists():
        return
    # LibreOffice and Word keep ownership files beside writable documents.
    owners = (f".~lock.{target.name}#", f"~${target.name}", f"~${target.name[2:]}")
    if any(target.with_name(name).exists() for name in owners):
        raise PartError("file_open")


def export_docx(store: Store, target: Path, *, preserve_lines: bool = False, preset: str = _ready.LAYOUT, pictures: str = 'mark',
                straighten_pictures: bool = True, frame_text: bool = True) -> dict:
    target = Path(target)
    _check_editor_lock(target)
    if preset == _benyehuda.BEN_YEHUDA:
        return _benyehuda.export(store, target, pictures=pictures, straighten_pictures=straighten_pictures, frame_text=frame_text)
    if preset not in _ready.PRESETS:
        raise ValueError(preset)
    if preset == _ready.READY:
        found: list[tuple[str, str]] = []
        pages, undone, strong = _ready.ready_pages(store, found)
        ready, footnotes = _ready.ready_paragraphs(pages, found)
        paragraphs = [(kind, [content]) for kind, content in ready]
        return _package(target, store, paragraphs, footnotes, [], undone, strong)
    book, undone, strong = store.book(), [], 0
    paragraphs: list[tuple[str, list[str]]] = []
    footnotes: list[str] = []
    comments: list[str] = []
    pages = [shown(text) if (text := store.text(page)) else None for page in book.pages]
    rows = structured([part_notes([line for line in text.lines if line.text.strip()]) if text else [] for text in pages])
    layouts = [printed_rows(lines) for lines in rows]
    notes = linked([lines for lines, _, _ in layouts])
    anchored_on = [set() for _ in pages]
    bodies = [printed_body(lines) for lines, _, _ in layouts]
    # The printed order stays here: a caption at either end of the page, or an empty page, parts the two halves.
    continued = [joins and bool(at and bodies[at - 1] and bodies[at]) and bodies[at - 1][-1].kind == bodies[at][0].kind
                 for at, joins in enumerate(page_breaks(rows))]
    previous_line = None
    open_parts = None  # the paragraph of the body that may go on
    bold_over = typed.across([' '.join(token.text for line in lines for token in line.tokens) for lines, _, _ in layouts])
    for page_index, (page, text, layout) in enumerate(zip(book.pages, pages, layouts)):
        if store.page(page).state != "done":
            undone.append(page)
        if not text:
            previous_line = None
            continue
        strong += sum(t.mark == "strong" for t in text.tokens())
        lines, splits, markers = layout
        styles = _emphasis.styles(store.scan(page), lines)
        breaks = stanza_breaks(lines)
        anchored = anchored_on[page_index]
        references, printed_notes = {}, {}
        for ident, note in enumerate(notes, 1):
            for ref in note.refs:
                if ref.page == page_index:
                    references.setdefault(ref.row, {}).setdefault(ref.col, []).append((ref.start, ref.stop, ident, ref.shown, ref.raised))
            own = [place for places in note.paragraphs for place in places]
            printed_notes.update((row, None) for at, row in own if at == page_index)
            if own[0][0] != page_index:
                continue
            printed_notes[own[0][1]] = ident
            label = (f'<w:bookmarkStart w:id="{2 * ident - 1}" w:name="ProofreaderFootnote_{ident}"/>'
                     f'<w:bookmarkEnd w:id="{2 * ident - 1}"/>')
            if note.typed:  # the print's own mark is in the note's first row
                label += run(note_mark(note, [lines for lines, _, _ in layouts])) + run(' ')
            note_marking = Marking([layouts[at][0][row] for at, row in own])
            content = []
            for places in note.paragraphs:  # those that stand on the next page too
                content.append(LINE_BREAK.join(''.join(_line_runs(
                    without_label(layouts[at][0][row], note.label) if note.typed and (at, row) == own[0] else layouts[at][0][row],
                    pages[at], comments, anchored_on[at], marking=note_marking)) for at, row in places))
            footnotes.append(f'<w:footnote w:id="{ident}">{paragraph(label + content[0])}{"".join(map(paragraph, content[1:]))}</w:footnote>')
        marking = Marking(state=bold_over[page_index])
        speakers = standalone(lines)
        body = bodies[page_index]
        first_body = body[0] if body else None
        last_body = body[-1] if body else None
        before_body = True
        after_body = False
        page_last = None
        note_line, note_parts = None, None
        for line_index, line in enumerate(lines):
            if line_index in printed_notes:
                if (ident := printed_notes[line_index]) and page_last is not None:
                    # Preserve the original location in the draft's reading
                    # order, even if a printed folio follows this note.
                    page_last.append(f'<w:bookmarkStart w:id="{2 * ident}" w:name="ProofreaderNote_{ident}"/>'
                                     f'<w:bookmarkEnd w:id="{2 * ident}"/>')
                continue
            if (line.kind == 'footnote' and after_body and open_parts is not None
                    and page_index + 1 < len(continued) and continued[page_index + 1]):
                # The paragraph above goes on overleaf. Its notes follow the whole of it.
                if note_line is not None and _same_paragraph(note_line, line):
                    note_parts.append(LINE_BREAK if preserve_lines else run(' '))
                else:
                    note_parts = []
                    paragraphs.append((line.kind, note_parts))
                with marking.aside(not typed.has_marks(line.text)):
                    note_parts.extend(_line_runs(line, text, comments, anchored, references={}, cue=0, marking=marking))
                note_line, page_last = line, note_parts
                continue
            following = lines[line_index + 1] if line_index + 1 < len(lines) else None
            after_following = lines[line_index + 2] if line_index + 2 < len(lines) else None
            after_cue = line_index > 0 and previous_line is not None and previous_line.id in speakers
            margin = line.kind in MARGIN_KINDS and line.kind != 'footnote'
            through_margin = (margin and after_body and page_index + 1 < len(continued) and continued[page_index + 1])
            continued_opening = (before_body and continued[page_index] and previous_line is not None
                                 and (line is first_body or margin))
            same = (through_margin or continued_opening or after_cue and line.starts is not True
                    or line_index > 0 and line.id not in speakers and line.id not in breaks and _same_paragraph(previous_line, line))
            if not same:
                kind = line.kind
                if previous_line and previous_line.kind == 'heading' and _verse_subtitle(previous_line, line, following):
                    kind = 'text'
                elif kind == 'heading' and following and (following.kind == 'verse' or _verse_subtitle(line, following, after_following)):
                    kind = 'poem_title'
                open_parts = []
                paragraphs.append((kind, open_parts))
            parts = open_parts
            if same and parts:
                line_break = (preserve_lines or margin or previous_line.kind in MARGIN_KINDS
                              or line.kind == 'verse' or after_cue)
                parts.append(LINE_BREAK if line_break else run(' '))
            if (all(token.id in markers for token in line.tokens) and line.box
                    and .4 <= (line.box[0] + line.box[2]) / 2 <= .6):
                parts.append(TAB)
            cue = (label_end(line.text) if line.id in speakers else inline_end(line.text)
                   if line.kind == 'text' and line.id not in splits else 0)
            with marking.aside(line.kind in MARGIN_KINDS and not typed.has_marks(line.text)):
                parts.extend(_line_runs(line, text, comments, anchored, split=splits.get(line.id),
                                        references={col: sorted(spans) for col, spans in references.get(line_index, {}).items()},
                                        cue=cue, marking=marking, styles=styles))
            previous_line, page_last = line, parts
            before_body = before_body and line is not first_body
            after_body = after_body or line is last_body
        if not lines:
            previous_line = None
        # User annotations are Word comments, separate from the printed text.
        for note in (n for n in text.notes if n.id not in anchored):
            if page_last is None:
                paragraphs.append(('text', []))
                page_last = paragraphs[-1][1]
            cid = len(comments)
            comments.append(f'<w:comment w:id="{cid}" w:author="Proofreader">{paragraph(run(note.text))}</w:comment>')
            page_last.append(f'<w:commentRangeStart w:id="{cid}"/>{run(" ")}<w:commentRangeEnd w:id="{cid}"/><w:r>{RPR}<w:commentReference w:id="{cid}"/></w:r>')
    return _package(target, store, paragraphs, footnotes, comments, undone, strong)


def _package(target, store, paragraphs, footnotes, comments, undone, strong) -> dict:
    book = store.book()
    body = ''.join(paragraph(''.join(content), kind) for kind, content in paragraphs)
    types = [('document', 'document.main'), ('styles', 'styles'), ('footnotes', 'footnotes'), ('comments', 'comments')]
    overrides = ''.join(f'<Override PartName="/word/{name}.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.{typ}+xml"/>' for name, typ in types)
    relations = ''.join(f'<Relationship Id="r{i}" Type="{R}/{name}" Target="{name}.xml"/>' for i, name in enumerate(('styles', 'footnotes', 'comments'), 1))
    files = {
        '[Content_Types].xml': f'{XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>{overrides}</Types>',
        '_rels/.rels': f'{XML}<Relationships xmlns="{P}"><Relationship Id="r1" Type="{R}/officeDocument" Target="word/document.xml"/></Relationships>',
        'word/_rels/document.xml.rels': f'{XML}<Relationships xmlns="{P}">{relations}</Relationships>',
        'word/document.xml': f'{XML}<w:document xmlns:w="{W}"><w:body>{body}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/><w:bidi/></w:sectPr></w:body></w:document>',
        'word/styles.xml': f'{XML}<w:styles xmlns:w="{W}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>{_heading(1, 32)}{_heading(2, 28)}</w:styles>',
        'word/footnotes.xml': f'{XML}<w:footnotes xmlns:w="{W}">{"".join(footnotes)}</w:footnotes>',
        'word/comments.xml': f'{XML}<w:comments xmlns:w="{W}">{"".join(comments)}</w:comments>',
    }
    fd, temp = tempfile.mkstemp(prefix='.' + target.name + '.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w+b') as f, zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, content in files.items():
                z.writestr(name, content)
        try:
            _check_editor_lock(target)
            os.replace(temp, target)
        except PermissionError as exc:
            raise PartError('file_open') from exc
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {'pages': len(book.pages), 'undone': undone, 'strong': strong}
