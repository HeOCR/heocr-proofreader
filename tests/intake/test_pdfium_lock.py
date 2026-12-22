"""Two threads are never inside PDFium at once, and a long PDF being added does not keep the open book's pages waiting."""
import threading
import time

import pypdfium2 as pdfium
import pytest

from heocr_proofreader import intake


def pdf(path, pages, size=(300, 200)):
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(*size).close()
    document.save(path)
    document.close()
    return path


@pytest.fixture
def inside(monkeypatch):
    """Every PDFium call the app makes is slowed a little; the list has each time a second thread came in."""
    within, met, guard = [], [], threading.Lock()

    def watched(whole):
        def call(*args, **kwargs):
            me = threading.get_ident()
            with guard:
                if any(other != me for other in within):
                    met.append(whole.__name__)
                within.append(me)
            try:
                time.sleep(.002)
                return whole(*args, **kwargs)
            finally:
                with guard:
                    within.remove(me)
        return call

    for kind, names in ((pdfium.PdfDocument, ("__init__", "__len__", "get_page", "__getitem__", "close")),
                        (pdfium.PdfPage, ("render", "get_width", "get_height", "close"))):
        for name in names:
            monkeypatch.setattr(kind, name, watched(getattr(kind, name)))
    return met


def test_a_book_is_made_while_another_books_pages_are_rendered(tmp_path, inside):
    opened = intake.create_book([pdf(tmp_path / "open.pdf", 12, (200, 300))], tmp_path / "books")
    long = pdf(tmp_path / "long.pdf", 40)
    made, finished = [], {}

    def add():
        made.append(intake.create_book([long], tmp_path / "books"))
        finished["book"] = time.monotonic()

    def render(pages):
        for page in pages:
            intake.prepare_scan(opened, page)
        finished[pages[0]] = time.monotonic()

    pages = opened.book().pages
    threads = [threading.Thread(target=add), *(threading.Thread(target=render, args=(pages[n::2],)) for n in range(2))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert inside == []
    assert len(made[0].book().pages) >= 40 and all(opened.scan(page).is_file() for page in pages)


def test_the_lock_is_free_between_two_pages_of_a_long_book(tmp_path):
    opened = intake.create_book([pdf(tmp_path / "open.pdf", 1, (200, 300))], tmp_path / "books")
    done = []

    def progress(_count):  # as the window is told of each page, another thread wants a page of the open book
        if not done:
            thread = threading.Thread(target=lambda: done.append(intake.prepare_scan(opened, opened.book().pages[0])))
            thread.start()
            thread.join(10)
            assert done, "the open book's page waited for the whole new book"

    intake.create_book([pdf(tmp_path / "long.pdf", 3)], tmp_path / "books", on_pages=progress)
    assert done
