"""A typed file that is laid over a book while its pages are still being read is matched again after the last page."""

import threading
from types import SimpleNamespace

import pytest

from heocr_proofreader import intake, typed_word
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import parts, wait_for
from test_typed_pages import ByImage, docx, scans

NAMES = "אבן ברז גשר דלת הגה וילון זית חלון טבעת יער כפר לוח מגדל נמל סולם עוגן פנס צדף קיר רציף שער תיבה"
WORDS = NAMES.split()
BOOK = [[" ".join(f"{WORDS[(n * 5 + k) % 22]}{WORDS[(n * 3 + row * 7 + k * k) % 22]}" for k in range(8)) for row in range(3)] for n in range(5)]


class Slow(ByImage):
    """Reads an image only once it may."""

    def __init__(self, images, may):
        super().__init__(images)
        self.may = may

    def read(self, job, cancel):
        self.may[int(job.page[1:5]) - 1].wait(20)
        return super().read(job, cancel)


@pytest.fixture
def slow(tmp_path):
    opened = []

    def start(images=BOOK, read=2):
        may = [threading.Event() for _ in images]
        for event in may[:read]:
            event.set()
        used = parts(services=False, reading=SimpleNamespace(local_readers=lambda: [Slow(images, may)]))
        store = intake.create_book(sorted(scans(tmp_path / "in", len(images)).iterdir()), tmp_path, "ספר")
        session = Session(store, Settings(), parts=used)
        opened.append((session, may))
        session.read_all()
        wait_for(lambda: len(session._to_read(store.book().pages)) == len(images) - read)
        return session, may, used

    yield start
    for session, may in opened:
        for event in may:
            event.set()
        session.close()


def lay(session, pages=BOOK, how="none"):
    data = docx(pages, how)
    typed = typed_word.read(data)
    return session.import_transcription(typed.text, typed=typed, typed_file=data)


def typed_on(session):
    found = [session.store.transcription(page) for page in session.store.book().pages]
    return [part and part[0].split() for part in found]


ALL = [" ".join(page).split() for page in BOOK]


def test_only_pages_that_were_read_get_text_and_the_rest_after_the_last_one(slow):
    session, may, _ = slow()
    match = lay(session)["match"]
    assert match["waits"] == {"read": 2, "pages": 5}
    assert (match["look"], match["unsure"], match["empty"], match["left"]) == (False, [], 0, 0)
    assert typed_on(session)[0] == ALL[0] and typed_on(session)[2:] == [None] * 3
    may[2].set()
    wait_for(lambda: session.typed_match()["waits"]["read"] == 3)
    assert typed_on(session)[2:] == [None] * 3
    may[3].set()
    may[4].set()
    wait_for(lambda: not session.typed_match()["waits"] and not session._to_lay)
    match = session.typed_match()
    assert typed_on(session) == ALL and (match["look"], match["unsure"], match["empty"]) == (False, [], 0)
    assert not any(t.mark for page in session.store.book().pages for t in session.store.text(page).tokens())


def test_a_page_finished_meanwhile_keeps_its_text_and_is_asked_about_when_the_match_changes_it(slow):
    session, may, _ = slow()
    lay(session)
    first, second = session.store.book().pages[:2]
    part = "רק המילים האלה"
    text, pages = session.store.typed_text(), {first: session.store.transcription(first)[0], second: part}
    session.store.save_transcription(text, pages, match=session.store.typed_match())
    session.store.change_page(second, state="done")
    for event in may:
        event.set()
    wait_for(lambda: not session.typed_match()["waits"] and not session._to_lay)
    assert typed_on(session) == [ALL[0], part.split(), *ALL[2:]]
    match = session.typed_match()
    assert match["look"] and match["unsure"] == [2]


def test_an_image_that_cannot_be_read_does_not_hold_the_match_up(slow):
    session, may, _ = slow([*BOOK[:3], None, BOOK[4]])
    lay(session)
    for event in may:
        event.set()
    wait_for(lambda: not session.typed_match()["waits"] and not session._to_lay)
    assert typed_on(session)[4] == ALL[4]


def test_a_book_closed_before_the_last_page_is_matched_when_it_was_read(slow):
    session, may, used = slow()
    lay(session)
    session.close(wait=.1)
    for event in may:
        event.set()
    again = Session(Store(session.store.folder), Settings(), parts=used)
    try:
        assert again.typed_match()["waits"]
        again.read_all()
        wait_for(lambda: not again.typed_match()["waits"] and not again._to_lay)
        assert typed_on(again) == ALL
    finally:
        again.close()


def test_the_match_cannot_be_changed_by_hand_before_it_is_made_again(slow):
    session, may, _ = slow()
    lay(session)
    with pytest.raises(PartError, match="laying"):
        session.match_typed("none", session.store.book().pages[0])
    for event in may:
        event.set()
    wait_for(lambda: not session.typed_match()["waits"] and not session._to_lay)
    session.match_typed("none", session.store.book().pages[4])
    assert typed_on(session)[4] is None


def test_with_as_many_page_breaks_as_images_nothing_waits(slow):
    session, _, _ = slow()
    assert lay(session, how="break")["match"]["waits"] is None
    assert typed_on(session) == ALL
