"""Progress belongs to the work a particular export actually does."""
from types import SimpleNamespace

import pytest
from PIL import Image

from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.parts import PartError, Parts
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session


@pytest.fixture
def book(tmp_path):
    store = Store.create(tmp_path, 'מחברת')
    store.change_book(pages=['first', 'blank', 'last'])
    for page in store.book().pages:
        store.save_page(Page(page, state='ready'))
        Image.new('L', (100, 100), 'white').save(store.scan(page))
        if page != 'blank':
            store.save_text(PageText(page, [TextLine('row', [Token('word', 'מילה')])]))
    parts = Parts(reading=SimpleNamespace(local_readers=lambda: ()), services=SimpleNamespace(service_readers=lambda: ()))
    session = Session(store, Settings(), parts=parts)
    try:
        yield session
    finally:
        session.close()


def test_layout_includes_scan_work_and_only_finishes_once(book, tmp_path):
    for write, name, options, steps in [
        (book.export, 'layout.docx', {'preserve_lines': True}, 6),
        (book.export, 'ready.docx', {'preset': 'proofreading-ready'}, 3),
        (book.export_text, 'text.txt', {}, 3),
    ]:
        events = []
        write(tmp_path / name, progress=events.append, **options)
        assert events == [i / steps for i in range(1, steps + 1)]


def test_late_cancel_and_missing_earlier_scan_preserve_existing_file(book, tmp_path):
    target = tmp_path / 'layout.docx'
    target.write_bytes(b'previous')

    def cancel(done):
        if done > .7:
            raise PartError('export_cancelled')

    def remove(done):
        if done == 1:
            book.store.scan('first').unlink()

    for callback, error in [(cancel, PartError), (remove, FileNotFoundError)]:
        with pytest.raises(error):
            book.export(target, progress=callback)
        assert target.read_bytes() == b'previous'
