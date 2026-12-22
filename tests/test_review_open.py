"""A book opened for review (its scan, then the typed file made from it) is read whole and the typed file is laid over it."""

import sys
from types import SimpleNamespace

from heocr_proofreader import intake
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import SCANS, all_read, parts, wait_for
from typed_fixture import typed_file


def window(tmp_path, monkeypatch, *answers):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    queue = list(answers)
    api = Api(Settings(library=str(tmp_path / "books")))
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: queue.pop(0))
    return api


def test_the_scan_then_the_typed_file_and_the_typed_text_is_laid_over_once_the_pages_are_read(tmp_path, monkeypatch):
    typed = tmp_path / "מוקלד.docx"
    typed.write_bytes(typed_file())
    api = window(tmp_path, monkeypatch, tuple(map(str, SCANS)), str(typed))
    try:
        book = api.new_review()
        assert book["review"]["state"] in ("reading", "laid") and book["review"]["pages"] == 3
        wait_for(lambda: api.call("book_view")["review"]["state"] == "laid")
        view = api.call("book_view")
        assert view["typed_file"] is True and view["reading_all"] is True
        assert sum(page["strong"] for page in view["pages"]) >= 4  # the typed file's slips are marked
        assert api._session.store.review_file() is None  # the waiting copy went once it was laid
        events = api.updates()
        assert any(event["name"] == "review" and event["state"] == "laid" for event in events)
    finally:
        api._session.close()


def test_a_typed_file_that_cant_be_read_makes_no_book(tmp_path, monkeypatch):
    bad = tmp_path / "broken.docx"
    bad.write_bytes(b"not a Word file")
    api = window(tmp_path, monkeypatch, tuple(map(str, SCANS)), str(bad))
    assert api.new_review() == {"error": "unreadable"}
    assert api._session is None and not list(tmp_path.glob("books/*.heocrbook"))
    assert window(tmp_path, monkeypatch, None).new_review() is None  # nothing chosen


def test_a_book_read_before_the_app_was_closed_is_laid_over_when_it_opens_again(tmp_path):
    store = intake.create_book(SCANS, tmp_path, "ספר לדוגמה")
    first = Session(store, Settings(), parts=parts(services=False))
    first.read_all()
    wait_for(lambda: all_read(first, 2))
    first.close()
    store.start_review(text="פרק ראשון: הספינה\n\nבבוקר יום החמישי נכנסה אל הנמל ספינח קטנה, ודגל")
    again = Session(store, Settings(), parts=parts(services=False))
    try:
        wait_for(lambda: again.review_view()["state"] == "laid")  # behind the window's back
        assert store.has_transcription() and not store.has_typed_file()
        marked = [t.text for t in store.text(store.book().pages[0]).tokens() if t.mark == "strong"]
        assert "ספינח" in marked
    finally:
        again.close()


def test_a_book_not_opened_for_review_has_no_review(tmp_path):
    store = intake.create_book(SCANS, tmp_path, "ספר לדוגמה")
    session = Session(store, Settings(), parts=parts(services=False))
    try:
        assert session.review_view() is None and session.book_view()["review"] is None
        assert session._all is False
    finally:
        session.close()
