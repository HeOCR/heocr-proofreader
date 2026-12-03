"""Export proofread text as a small, self-contained Word document."""
from __future__ import annotations

import os
import re
import tempfile
import zipfile
from pathlib import Path
from unicodedata import category
from xml.sax.saxutils import escape

from heocr_proofreader.model import TextLine, Token
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import Store

from ._verse import printed_rows

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
RPR = '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:rtl/><w:lang w:bidi="he-IL"/></w:rPr>'
LINE_BREAK = f'<w:r>{RPR}<w:br/></w:r>'
TAB = f'<w:r>{RPR}<w:tab/></w:r>'


def run(text: str, *, review: bool = False) -> str:
    props = RPR.replace('<w:rtl/>', '<w:highlight w:val="yellow"/><w:rtl/>') if review else RPR
    return f'<w:r>{props}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def page_number(number: str) -> str:
    """The printed page number appears where that page begins."""
    return run(f'[{number}] ') if number else ''


def footnote_reference(ident: int, mark: str | None) -> str:
    if not mark:
        return f'<w:r>{RPR}<w:footnoteReference w:id="{ident}"/></w:r>'
    return (f'<w:r>{RPR}<w:footnoteReference w:id="{ident}" w:customMarkFollows="1"/>'
            f'<w:t>{escape(mark)}</w:t></w:r>')


def paragraph(content: str, kind: str = "text") -> str:
    heading = {'heading': 'Heading1', 'poem_title': 'Heading2'}.get(kind)
    style = f'<w:pStyle w:val="{heading}"/>' if heading else ''
    # The tab stop is measured from the right edge of the RTL text area.
    tabs = '<w:tabs><w:tab w:val="left" w:pos="4500"/></w:tabs>' if kind == 'verse' else ''
    spacing = '<w:spacing w:after="200"/>' if kind == "verse" else ''
    return f'<w:p><w:pPr>{style}{tabs}<w:bidi/>{spacing}</w:pPr>{content}</w:p>'


def _heading(level: int, size: int) -> str:
    return (f'<w:style w:type="paragraph" w:styleId="Heading{level}"><w:name w:val="heading {level}"/>'
            f'<w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/>'
            f'<w:outlineLvl w:val="{level - 1}"/></w:pPr>'
            f'<w:rPr><w:b/><w:bCs/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr></w:style>')


_BODY_KINDS = ('text', 'verse')


_SENTENCE_END = re.compile(r'''[.?!:…]["'”’״»)\]]*$''')
_MARGIN_TOLERANCE = .01  # allow small differences in measured edges


def _same_paragraph(before: TextLine | None, after: TextLine, pages: tuple[list[TextLine], list[TextLine]] | None = None) -> bool:
    """``pages``: the lines of the page that ends with ``before`` and of the one that begins with ``after``."""
    if before is None or before.kind != after.kind or after.kind not in _BODY_KINDS or after.starts is True:
        return False
    if pages is None:
        return before.paragraph == after.paragraph
    if after.starts is False:
        return True
    # Without the proofreader's word, only prose goes on, and only when all three say so: the last line doesn't end a
    # sentence and is a full one, and the next page's first line isn't indented.
    if after.kind != 'text' or not before.box or not after.box or _SENTENCE_END.search(before.text.rstrip()):
        return False

    def edges(lines, side):
        return [line.box[side] for line in lines if line.kind == 'text' and line.box and line is not before and line is not after]

    left, right = edges(pages[0], 0), edges(pages[1], 2)
    return bool(left and right and before.box[0] <= min(left) + 3 * _MARGIN_TOLERANCE and after.box[2] >= max(right) - _MARGIN_TOLERANCE)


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


def _printed_mark(note: TextLine, body: list[TextLine]) -> str | None:
    """The mark a footnote begins with, when nobody noted it apart (the proofreader said that the line is a footnote) and a
    word of the page carries the same mark."""
    found = re.match(r'\(?(\*+|\d{1,3})[).\]]?\s*\S', note.text.strip())
    if not found:
        return None
    mark = found[1]
    carried = re.compile(r'[^\W\d]\W{0,2}(?<![\d*])' + re.escape(mark) + r'(?![\d*])')
    return mark if any(carried.search(token.text) for line in body for token in line.tokens) else None


def _word(text: str) -> str:
    word = text.strip('.,?!:;()[]{}"\'“”‘’״׳*…«»')
    if word and word[0].isalpha() and all(ch.isalpha() or category(ch).startswith('M') for ch in word):
        return word
    return ''


def _hyphen_action(last: Token, following: TextLine | None, known_words: set[str]) -> tuple[bool, bool]:
    """Return whether to remove a hyphen or highlight it for review."""
    tail = last.text.split()[-1]
    stem = _word(tail[:-1]) if tail.endswith('-') else ''
    if last.by == 'user' or not stem:
        return False, False
    next_token = next((token for token in following.tokens if token.text.strip()), None) if following else None
    if next_token is not None and next_token.by != 'user':
        fragment = next_token.text.split()[0]
        ending = _word(fragment)
        if fragment[0].isalpha() and ending and stem + ending in known_words:
            return True, False
    return False, True


def export_docx(store: Store, target: Path) -> dict:
    book, undone, strong = store.book(), [], 0
    paragraphs: list[tuple[str, list[str]]] = []
    footnotes: list[str] = []
    comments: list[str] = []
    pages = [store.text(page) for page in book.pages]
    printed_lines = [[line for line in text.lines if line.text.strip()] if text else [] for text in pages]
    layouts = [
        printed_rows([line for line in lines if line.kind not in ('running_head', 'page_number', 'footnote')])
        for lines in printed_lines
    ]
    body_lines = [lines for lines, _, _ in layouts]
    # Intact words in the book supply local evidence. Unresolved readings
    # and line-ending fragments cannot establish that a word is known.
    known_words = {
        word
        for lines in body_lines for line in lines if line.kind in _BODY_KINDS
        for token in line.tokens if token.by == 'user' or not token.mark
        for raw in token.text.split() if (word := _word(raw))
    }
    previous_line = None
    joined_next = False
    for page_index, (page, text, lines) in enumerate(zip(book.pages, pages, body_lines)):
        if store.page(page).state != "done":
            undone.append(page)
        if not lines:
            previous_line = None
            joined_next = False
        if not text:
            continue
        strong += sum(t.mark == "strong" for t in text.tokens())
        page_lines = printed_lines[page_index]
        number = ' '.join(line.text for line in page_lines if line.kind == 'page_number')
        anchored = set()
        # Keep all footnote text, including its printed mark, in the footnote part.
        notes = []
        for line in page_lines:
            if line.kind == 'footnote':
                mark = line.note or _printed_mark(line, lines)
                if notes and mark is None and notes[-1][0] == line.paragraph:
                    notes[-1][2].append(line.text)
                else:
                    notes.append([line.paragraph, mark, [line.text]])
        refs = []
        for _, mark, contents in notes:
            ident = len(footnotes) + 1
            content = " ".join(contents)
            # Word renders the note's reference mark. Keep the printed mark in the reference
            # and remove its duplicate at the start of the note text.
            if mark:
                pattern = r'^\(?' + re.escape(mark) + (r'(?!\d)' if mark.isdigit() else '') + r'[)\]]?'
                content = re.sub(pattern, '', content, count=1).lstrip()
            note_body = f'<w:r>{RPR}<w:footnoteRef/></w:r>{run(" " + content)}'
            footnotes.append(f'<w:footnote w:id="{ident}">{paragraph(note_body)}</w:footnote>')
            refs.append([mark, ident, False])
        first = True
        page_last = None
        _, splits, markers = layouts[page_index]
        next_page = body_lines[page_index + 1] if page_index + 1 < len(body_lines) else []
        for line_index, line in enumerate(lines):
            following = lines[line_index + 1] if line_index + 1 < len(lines) else (next_page[0] if next_page else None)
            same = _same_paragraph(previous_line, line, (body_lines[page_index - 1], lines) if first and page_index else None)
            if not same:
                kind = line.kind
                after_following = lines[line_index + 2] if line_index + 2 < len(lines) else None
                if previous_line and previous_line.kind == 'heading' and _verse_subtitle(previous_line, line, following):
                    kind = 'text'
                elif kind == 'heading' and following and (following.kind == 'verse' or _verse_subtitle(line, following, after_following)):
                    kind = 'poem_title'
                paragraphs.append((kind, []))
            parts = paragraphs[-1][1]
            if same and parts:
                if line.kind == 'verse':
                    parts.append(LINE_BREAK)
                elif not joined_next:
                    parts.append(run(' '))
            if first:
                parts.append(page_number(number))
                first = False
            nonempty = [t for t in line.tokens if t.text.strip()]
            if (all(token.id in markers for token in nonempty) and line.box
                    and .4 <= (line.box[0] + line.box[2]) / 2 <= .6):
                parts.append(TAB)
            joined_next = review_end = False
            if line.kind == 'text' and nonempty:
                if following is not None and not _same_paragraph(line, following, (lines, next_page) if line_index + 1 == len(lines) else None):
                    following = None
                joined_next, review_end = _hyphen_action(nonempty[-1], following, known_words)
            for index, token in enumerate(nonempty):
                if index:
                    parts.append(TAB if index == splits.get(line.id) else run(' '))
                attached = [n for n in text.notes if n.token == token.id]
                first_comment = len(comments)
                anchored.update(n.id for n in attached)
                for note in attached:
                    cid = len(comments)
                    comments.append(f'<w:comment w:id="{cid}" w:author="Proofreader">{paragraph(run(note.text))}</w:comment>')
                    parts.append(f'<w:commentRangeStart w:id="{cid}"/>')
                last = index == len(nonempty) - 1
                value = token.text.rstrip()[:-1] if last and joined_next else token.text
                for ref in (() if token.id in markers else refs):
                    mark, ident, used = ref
                    # A numeric mark must not match a digit inside a number.
                    match = re.search(r'(?<!\d)' + re.escape(mark) + r'(?!\d)' if mark and mark.isdigit() else re.escape(mark or '\0'), value) if not used else None
                    if match:
                        if match.start():
                            parts.append(run(value[:match.start()], review=last and review_end))
                        parts.append(footnote_reference(ident, mark))
                        value = value[match.end():]
                        ref[2] = True
                if value:
                    parts.append(run(value, review=last and review_end))
                for cid in reversed(range(first_comment, len(comments))):
                    parts.append(f'<w:commentRangeEnd w:id="{cid}"/><w:r>{RPR}<w:commentReference w:id="{cid}"/></w:r>')
            previous_line, page_last = line, parts
        if first and number:
            paragraphs.append(('text', [page_number(number)]))
            page_last = paragraphs[-1][1]
        if refs and page_last is None:
            paragraphs.append(('text', []))
            page_last = paragraphs[-1][1]
        for mark, ident, used in refs:
            if not used:
                page_last.append(footnote_reference(ident, mark))
        # Keep notes without a surviving word anchor at the end of the page.
        for note in (n for n in text.notes if n.id not in anchored):
            if page_last is None:
                paragraphs.append(('text', []))
                page_last = paragraphs[-1][1]
            cid = len(comments)
            comments.append(f'<w:comment w:id="{cid}" w:author="Proofreader">{paragraph(run(note.text))}</w:comment>')
            page_last.append(f'<w:commentRangeStart w:id="{cid}"/>{run(" ")}<w:commentRangeEnd w:id="{cid}"/><w:r>{RPR}<w:commentReference w:id="{cid}"/></w:r>')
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
    target = Path(target)
    fd, temp = tempfile.mkstemp(prefix='.' + target.name + '.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w+b') as f, zipfile.ZipFile(f, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, content in files.items():
                z.writestr(name, content)
        try:
            os.replace(temp, target)
        except PermissionError as exc:
            raise PartError('file_open') from exc
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {'pages': len(book.pages), 'undone': undone, 'strong': strong}
