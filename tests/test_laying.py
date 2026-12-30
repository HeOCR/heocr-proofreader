"""A typed file is laid over a book page by page while the window goes on working, and no page is worked on without it."""

import threading

import pytest

from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import PAGES, all_read, open_madeup, parts, wait_for


def words(store, page):
    return [t.text for t in store.text(page).tokens() if t.text]


@pytest.fixture
def book(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2))
    wait_for(lambda: not session._busy)
    yield session
    session.close()


def typed(session):
    """The book as typed: as it was read, with "הקלדה" for each page's ninth word."""
    pages = []
    for page in PAGES:
        rows = [w for w in (t.text for line in session.store.text(page).lines if line.kind not in ("running_head", "page_number") for t in line.tokens) if w]
        pages.append(" ".join([*rows[:8], "הקלדה", *rows[9:]]))
    return "\n".join(pages)


def test_the_window_can_use_the_book_between_two_pages(book, monkeypatch):
    text, laid, draft = typed(book), [], book._draft
    monkeypatch.setattr(book, "_draft", lambda page, **more: laid.append(page) or draft(page, **more))
    pause, go = threading.Event(), threading.Event()
    wait = book._closing.wait
    monkeypatch.setattr(book._closing, "wait", lambda seconds=None: (pause.set(), go.wait(20)) if seconds == .002 else wait(seconds))
    laying = threading.Thread(target=book.import_transcription, args=(text,))
    laying.start()
    try:
        assert pause.wait(20)
        assert laid == [PAGES[0]]  # the page on the screen is first
        answers = []
        asked = threading.Thread(target=lambda: answers.append(book.show(PAGES[2])))
        asked.start()
        asked.join(10)
        assert answers, "the window waited for the whole book"
        assert "הקלדה" in words(book.store, PAGES[2]) and "הקלדה" not in words(book.store, PAGES[1])  # laid as it was shown
        for whole_book in (book.review_changes, lambda: book.export("x.docx"), lambda: book.replace_words("א", "ב", None)):
            with pytest.raises(PartError, match="laying"):
                whole_book()
    finally:
        go.set()
        laying.join(20)
    assert all(words(book.store, page).count("הקלדה") == 1 for page in PAGES)
    assert book.review_changes()["pages"] == len(PAGES)


def test_a_book_closed_on_the_way_goes_on_when_it_opens_again(book, monkeypatch):
    text, wait = typed(book), book._closing.wait
    monkeypatch.setattr(book._closing, "wait", lambda seconds=None: book._closing.set() if seconds == .002 else wait(seconds))
    book.import_transcription(text)
    assert [("הקלדה" in words(book.store, page)) for page in PAGES] == [True, False, False]
    again = Session(Store(book.store.folder), Settings(), parts=parts(False))
    try:
        wait_for(lambda: not again._to_lay)
        assert all("הקלדה" in words(again.store, page) for page in PAGES)
        assert not (again.store.folder / "laying.json").exists()
    finally:
        again.close()


def test_the_last_way_of_marking_chosen_is_the_one_laid(book):
    book.import_transcription(typed(book))
    for choice in ("hide", "show", "after", "hide"):
        book.settings.review_small = choice
        book.remark_soon()
    wait_for(lambda: not any(t.is_alive() for t in book._threads[-4:]))
    kept = {page: book.store.text(page) for page in PAGES}
    assert book.remark_transcription() == []  # nothing left to change
    assert {page: book.store.text(page) for page in PAGES} == kept


def test_a_book_marked_by_other_settings_is_marked_anew_once_when_it_opens(book):
    book.import_transcription(typed(book))
    folder, now = book.store.folder, book._marks_now()
    assert book.store.laid_marks() == now
    book.close()
    again = Session(Store(folder), Settings(), parts=parts(False))
    assert again._to_lay == {}
    again.close()
    other = Session(Store(folder), Settings(review_niqqud="show"), parts=parts(False))
    try:
        wait_for(lambda: not other._to_lay and other.store.laid_marks() == other._marks_now())
        assert other.store.laid_marks() != now
    finally:
        other.close()
