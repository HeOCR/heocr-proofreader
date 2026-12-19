"""A plain .txt of the proofread book: the typed marks kept (default) or stripped to plain text."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from heocr_proofreader.marks import strip_marks
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import Store

SKIP = ('running_head', 'page_number')


def export_text(store: Store, target: Path, *, keep_marks: bool = True) -> dict:
    target = Path(target)
    book, undone, pages = store.book(), [], []
    for page in book.pages:
        if store.page(page).state != 'done':
            undone.append(page)
        text = store.text(page)
        rows = [line.text for line in (text.lines if text else []) if line.text.strip() and line.kind not in SKIP]
        if rows:
            pages.append('\n'.join(rows))
    body = '\n\n'.join(pages) + '\n'
    if not keep_marks:
        body = strip_marks(body)
    fd, temp = tempfile.mkstemp(prefix='.' + target.name + '.', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(body)
        try:
            os.replace(temp, target)
        except PermissionError as exc:
            raise PartError('file_open') from exc
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {'pages': len(book.pages), 'undone': undone, 'marks': keep_marks}
