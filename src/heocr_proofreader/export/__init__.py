"""Export proofread text as a small, self-contained Word document."""
from __future__ import annotations

import os
import re
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from heocr_proofreader.parts import PartError
from heocr_proofreader.store import Store

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
RPR = '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:rtl/><w:lang w:bidi="he-IL"/></w:rPr>'


def run(text: str) -> str:
    return f'<w:r>{RPR}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def page_number(number: str) -> str:
    """The printed page number appears where that page begins."""
    return run(f'[{number}] ') if number else ''


def paragraph(content: str, kind: str = "text") -> str:
    style = '<w:pStyle w:val="Heading1"/>' if kind == "heading" else ''
    spacing = '<w:spacing w:after="200"/>' if kind == "verse" else ''
    return f'<w:p><w:pPr>{style}<w:bidi/>{spacing}</w:pPr>{content}</w:p>'


def export_docx(store: Store, target: Path) -> dict:
    book, undone, strong = store.book(), [], 0
    paragraphs: list[tuple[str, list[str]]] = []
    footnotes: list[str] = []
    comments: list[str] = []
    previous = None
    previous_page = None
    for page in book.pages:
        text = store.text(page)
        if store.page(page).state != "done":
            undone.append(page)
        if not text:
            previous = None
            continue
        strong += sum(t.mark == "strong" for t in text.tokens())
        number = ' '.join(line.text for line in text.lines if line.kind == 'page_number')
        lines = [line for line in text.lines if line.kind not in ('running_head', 'page_number', 'footnote')]
        # Keep all footnote text, including its printed mark, in the footnote part.
        notes = []
        for line in text.lines:
            if line.kind == 'footnote':
                if notes and line.note is None and notes[-1][0] == line.paragraph:
                    notes[-1][2].append(line.text)
                else:
                    notes.append([line.paragraph, line.note, [line.text]])
        refs = []
        for _, mark, contents in notes:
            ident = len(footnotes) + 1
            footnotes.append(f'<w:footnote w:id="{ident}">{paragraph(run(" ".join(contents)))}</w:footnote>')
            refs.append([mark, ident, False])
        first = True
        page_last = None
        for line in lines:
            same = previous is not None and previous[1] == line.kind and previous[0] == line.paragraph
            # Paragraph numbers are local to each page; a leading zero denotes continuation.
            if previous_page != page:
                same = previous is not None and previous[1] == line.kind == 'text' and line.paragraph == 0
            if not same or line.kind not in ('text', 'verse'):
                paragraphs.append((line.kind, []))
            parts = paragraphs[-1][1]
            if same and parts:
                if line.kind == 'verse':
                    parts.append(f'<w:r>{RPR}<w:br/></w:r>')
                else:
                    last_text = next((i for i in range(len(parts) - 1, -1, -1) if '<w:t ' in parts[i]), None)
                    if last_text is not None and parts[last_text].endswith('-</w:t></w:r>'):
                        parts[last_text] = parts[last_text][:-len('-</w:t></w:r>')] + '</w:t></w:r>'
                    else:
                        parts.append(run(' '))
            if first:
                parts.append(page_number(number))
                first = False
            nonempty = [t for t in line.tokens if t.text]
            for index, token in enumerate(nonempty):
                if index:
                    parts.append(run(' '))
                attached = [n for n in text.notes if n.token == token.id]
                for note in attached:
                    cid = len(comments)
                    comments.append(f'<w:comment w:id="{cid}" w:author="Proofreader">{paragraph(run(note.text))}</w:comment>')
                    parts.append(f'<w:commentRangeStart w:id="{cid}"/>')
                value = token.text
                for ref in refs:
                    mark, ident, used = ref
                    # A numeric mark must not match a digit inside a number.
                    match = re.search(r'(?<!\d)' + re.escape(mark) + r'(?!\d)' if mark and mark.isdigit() else re.escape(mark or '\0'), value) if not used else None
                    if match:
                        parts.append(run(value[:match.end()]))
                        parts.append(f'<w:r>{RPR}<w:footnoteReference w:id="{ident}" w:customMarkFollows="1"/></w:r>')
                        value = value[match.end():]
                        ref[2] = True
                if value:
                    parts.append(run(value))
                for note in attached:
                    cid = len(comments) - len(attached) + attached.index(note)
                    parts.append(f'<w:commentRangeEnd w:id="{cid}"/><w:r>{RPR}<w:commentReference w:id="{cid}"/></w:r>')
            previous, previous_page, page_last = (line.paragraph, line.kind), page, parts
        if first and number:
            paragraphs.append(('text', [page_number(number)]))
            page_last = paragraphs[-1][1]
        if refs and page_last is None:
            paragraphs.append(('text', []))
            page_last = paragraphs[-1][1]
        for mark, ident, used in refs:
            if not used:
                page_last.append(f'<w:r>{RPR}<w:footnoteReference w:id="{ident}"/></w:r>')
        # Page-level notes have no word to anchor to; retain them at the page end.
        for note in (n for n in text.notes if n.token is None or not any(t.id == n.token for t in text.tokens())):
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
        'word/document.xml': f'{XML}<w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>',
        'word/styles.xml': f'{XML}<w:styles xmlns:w="{W}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>',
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
