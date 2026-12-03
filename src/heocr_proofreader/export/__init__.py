"""Part E: Word. A FIRST VERSION by the architect: joined paragraphs and verse lines, no headings, footnotes or page numbers. Part E replaces this package."""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from heocr_proofreader.store import Store

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
TYPES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" '
         'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')


def export_docx(store: Store, target: Path) -> dict:
    paragraphs: list[str] = []
    book, undone, strong = store.book(), [], 0
    for page in book.pages:
        text = store.text(page)
        if store.page(page).state != "done":
            undone.append(page)
        last = None
        for line in text.lines if text else []:
            strong += sum(t.mark == "strong" for t in line.tokens)
            if line.kind in ("running_head", "page_number"):
                continue
            if line.kind == "text" and last is not None and last == (line.paragraph, "text"):
                paragraphs[-1] += " " + line.text
            else:
                paragraphs.append(line.text)
            last = (line.paragraph, line.kind)
    body = "".join(f'<w:p><w:pPr><w:bidi/></w:pPr><w:r><w:rPr><w:rtl/></w:rPr><w:t xml:space="preserve">{escape(p)}</w:t></w:r></w:p>' for p in paragraphs)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    return {"pages": len(book.pages), "undone": undone, "strong": strong}
