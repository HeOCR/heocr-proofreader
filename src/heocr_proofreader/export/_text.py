"""A plain .txt of the proofread book: the typed marks kept (default) or stripped to plain text."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from heocr_proofreader.marks import plain
from heocr_proofreader.parts import PartError
from heocr_proofreader.pictures import shown
from heocr_proofreader.store import Store

from . import _ready
from ._notes import with_raised

BEN_YEHUDA = 'ben-yehuda'
SKIP = ('running_head', 'page_number')


def export_text(store: Store, target: Path, *, keep_marks: bool = True, preset: str = _ready.LAYOUT, pictures: str = 'mark') -> dict:
    target = Path(target)
    if preset == BEN_YEHUDA:
        from . import _benyehuda
        return _benyehuda.export_text(store, target, keep_marks=keep_marks, pictures=pictures)
    if preset not in _ready.PRESETS:
        raise ValueError(preset)
    book, undone, pages = store.book(), [], []
    if preset == _ready.READY:
        blocks, undone, _ = _ready.ready_pages(store)
        pages = [''.join(block.text + ('\n\n\n' if block.last else '\n\n') for block in page).rstrip('\n') for page in blocks]
        book_pages = len(book.pages)
        return _write(target, pages, book_pages, undone, keep_marks)
    for page in book.pages:
        if store.page(page).state != 'done':
            undone.append(page)
        text = store.text(page)
        rows = [with_raised(line).text for line in (shown(text).lines if text else []) if line.text.strip() and line.kind not in SKIP]
        if rows:
            pages.append('\n'.join(rows))
    return _write(target, pages, len(book.pages), undone, keep_marks)


def _write(target: Path, pages: list[str], count: int, undone: list[str], keep_marks: bool) -> dict:
    body = '\n\n'.join(pages if keep_marks else plain(pages)) + '\n'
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
    return {'pages': count, 'undone': undone, 'marks': keep_marks}
