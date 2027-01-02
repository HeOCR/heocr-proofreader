"""A book in a synced folder: its files are copied in place while the app reads them, and two windows can have it open."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

import support
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import PAGES, all_read, open_madeup, wait_for

PAGE = "p0002"


@pytest.fixture
def session(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2) and all(session.store.text(p) for p in PAGES) and not session._busy)
    session.show(PAGE)
    yield session
    session.close()


def words(session):
    return [t.text for t in session.store.text(PAGE).tokens() if t.text]


def typed(session, at, text):
    """The text file as it is after the word was typed."""
    token = [t for t in session.store.text(PAGE).tokens() if t.text][at]
    session.edit(PAGE, {"do": "type", "token": token.id, "text": text})
    return (session.store.page_folder(PAGE) / "text.json").read_bytes()


def copied(path, data, pieces=4, gap=.1):
    """A program that copies ``data`` into the file in place, a piece at a time."""
    def run():
        with open(path, "wb") as f:
            for i in range(pieces):
                f.write(data[len(data) * i // pieces:len(data) * (i + 1) // pieces])
                f.flush()
                time.sleep(gap)
    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(gap / 2)
    return thread


def test_a_book_file_that_is_still_being_copied_is_not_damaged(session):
    session.store.change_book(title="שם הספר")
    path = session.store.folder / "book.json"
    copying = copied(path, path.read_bytes())
    seen = session.store.book().title
    copying.join()
    assert seen == session.store.book().title == "שם הספר"
    assert not list(path.parent.glob("book.json.*"))


@pytest.mark.parametrize("since", [{}, {"instructions": "לשמור על הכתיב"}], ids=["nothing typed", "something typed"])
def test_the_details_of_a_late_book_file_come_back(session, since):
    """It was put aside, and is whole a little later. What was typed meanwhile stands."""
    store = session.store
    store.change_book(title="שם הספר", public_domain="yes")
    path = store.folder / "book.json"
    data = path.read_bytes()
    path.write_bytes(data[:80])
    assert store.book().public_domain == "unknown"
    if since:
        store.change_book(**since)
    late = path.with_name("book.json.damaged")
    late.write_bytes(data)
    again = Store(store.folder).book()
    assert (again.title, again.public_domain) == (("שם הספר", "yes") if not since else (store.folder.stem, "unknown"))
    assert again.instructions == since.get("instructions", "") and again.pages == PAGES
    assert not late.exists() and path.with_name("book.json.kept").read_bytes() == data


def no_links(monkeypatch):
    """Like a USB stick: exFAT has no second names for a file."""
    def link(*_args, **_kwargs):
        raise OSError("no links here")
    monkeypatch.setattr(os, "link", link)


def test_a_slow_copy_of_the_book_file_on_a_drive_without_links(session, monkeypatch):
    no_links(monkeypatch)
    session.store.change_book(title="שם הספר", public_domain="yes")
    path = session.store.folder / "book.json"
    copying = copied(path, path.read_bytes(), pieces=2, gap=.6)
    assert session.store.book().pages == PAGES
    copying.join()
    again = Store(session.store.folder).book()
    assert (again.title, again.public_domain) == ("שם הספר", "yes")
    assert json.loads(path.read_text("utf-8"))["title"] == "שם הספר"
    assert not path.with_name("book.json.ready").exists()


def test_a_book_file_that_cannot_be_replaced_stays_in_its_place(session, monkeypatch):
    """Without book.json the library would not list the book."""
    no_links(monkeypatch)
    path = session.store.folder / "book.json"
    damaged = path.read_bytes()[:80]
    path.write_bytes(damaged)
    replace = os.replace

    def refuses(new, target):
        if str(new).endswith("book.json.ready"):
            raise OSError("the drive is full")
        replace(new, target)
    monkeypatch.setattr(os, "replace", refuses)
    assert session.store.book().pages == PAGES
    assert path.read_bytes() == damaged and [p.name for p in path.parent.glob("book.json*")] == ["book.json"]
    assert Store.books(path.parent.parent) == [path.parent]


@pytest.mark.parametrize("before, since", [("ready", "done"), ("done", "ready")], ids=["finished", "opened again"])
def test_a_late_book_file_does_not_bring_back_older_page_states(session, before, since):
    """The library shows how much of a book is done from these."""
    store = session.store
    store.change_page(PAGE, state=before)
    store.change_book(title="שם הספר")
    path = store.folder / "book.json"
    copying = copied(path, path.read_bytes(), pieces=2, gap=.6)
    store.book()
    store.change_page(PAGE, state=since)
    copying.join()
    book = store.book()
    assert book.title == "שם הספר"
    assert (book.progress.states.get(PAGE) == "done") == (since == "done") and book.progress.done == (since == "done")


def test_a_page_finished_on_another_computer_is_finished_here(session):
    """Its files arrive while this window still remembers the page as it was."""
    store = session.store
    page, path = store.page_folder(PAGE) / "page.json", store.folder / "book.json"
    store.change_page(PAGE, state="ready")
    before = page.read_bytes(), path.read_bytes()
    store.change_page(PAGE, state="done")
    after = page.read_bytes(), path.read_bytes()
    page.write_bytes(before[0])
    path.write_bytes(before[1])
    assert store.page(PAGE).state == "ready"
    copying = copied(path, after[1], pieces=2, gap=.6)
    store.book()
    page.write_bytes(after[0])
    copying.join()
    assert store.book().progress.states.get(PAGE) == "done"


@pytest.mark.parametrize("name", ["page.json", "text.json"])
@pytest.mark.parametrize("later", [0, .1])
def test_two_windows_open_a_damaged_page(session, name, later):
    session.close()
    path = session.store.page_folder(PAGE) / name
    code = ("import sys, time; from heocr_proofreader.store import Store; s = Store(sys.argv[1]);"
            "time.sleep(max(0, float(sys.argv[2]) - time.time())); (s.page if sys.argv[3] == 'page.json' else s.text)('p0002')")
    for _ in range(2):
        path.write_bytes(b"{")
        at = time.time() + 1.5
        windows = [subprocess.Popen([sys.executable, "-c", code, str(session.store.folder), str(at + wait), name],
                                    stderr=subprocess.PIPE, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
                   for wait in (0, later)]
        assert [window.communicate()[1] for window in windows] == [b"", b""]


@pytest.mark.parametrize("name", ["page.json", "text.json"])
def test_many_damaged_files_do_not_hold_the_book(session, name, monkeypatch):
    """A copy of the whole book that was cut off."""
    import heocr_proofreader.store as store_module
    session.close()
    for page in PAGES:
        (session.store.page_folder(page) / name).write_bytes(b"")
        os.utime(session.store.page_folder(page) / name, (time.time() - 1,) * 2)
    waits, real = [], time.sleep
    monkeypatch.setattr(store_module.time, "sleep", lambda seconds: (waits.append(seconds), real(seconds)))
    store = Store(session.store.folder)
    for page in PAGES:
        store.page(page) if name == "page.json" else store.text(page)
    assert waits == [.2]  # one wait for all of them


@pytest.mark.parametrize("days", [-1, 1])
def test_a_file_from_another_day_is_not_waited_for(session, monkeypatch, days):
    """Tomorrow's too: the other computer's clock can be wrong."""
    import heocr_proofreader.store as store_module
    session.close()
    path = session.store.page_folder(PAGE) / "text.json"
    path.write_bytes(b"{")
    os.utime(path, (time.time() + days * 86400,) * 2)
    monkeypatch.setattr(store_module.time, "sleep", lambda seconds: pytest.fail("waited"))
    Store(session.store.folder).text(PAGE)


def test_the_same_text_put_aside_is_not_told_of(session):
    path = session.store.page_folder(PAGE) / "text.json"
    path.with_name("text.json.damaged").write_bytes(path.read_bytes())
    assert not session.page_view(PAGE)["other_text"] and session.store.pages_with_other_text() == []


def test_of_two_texts_the_newer_comes_first_and_the_other_is_told_of_next(session):
    path = session.store.page_folder(PAGE) / "text.json"
    draft, shown = path.read_bytes(), words(session)
    old, new = typed(session, 0, "ישן"), typed(session, 1, "חדש")
    session.close()
    path.write_bytes(draft)
    for name, data, age in (("text.json.damaged", old, 60), ("text.json.damaged2", new, 30)):
        path.with_name(name).write_bytes(data)
        os.utime(path.with_name(name), (time.time() - age,) * 2)
    again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
    try:
        again.edit(PAGE, {"do": "other_text"})
        assert words(again) == ["ישן", "חדש", *shown[2:]]
        assert again.keep_text(PAGE)["other_text"]  # the draft was turned down; the older text was not seen yet
        again.edit(PAGE, {"do": "other_text"})
        assert words(again) == ["ישן", *shown[1:]]
        again.edit(PAGE, {"do": "undo"})
        assert not again.keep_text(PAGE)["other_text"] and words(again)[:2] == ["ישן", "חדש"]
        assert again.store.pages_with_other_text() == []
        kept = [json.loads(p.read_text("utf-8")) for p in path.parent.glob("*.kept*")]
        assert len(kept) >= 3  # nothing is deleted
    finally:
        again.close()


def test_a_lost_text_beside_a_newer_file_is_told_of(session):
    path = session.store.page_folder(PAGE) / "text.json"
    draft = path.read_bytes()
    typed(session, 0, "מתוקן")
    path.rename(path.with_name("text.json.damaged-lost"))
    path.write_bytes(draft)
    session.close()
    again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
    try:
        assert again.page_view(PAGE)["other_text"]
    finally:
        again.close()


def test_a_whole_file_is_read_without_asking_the_disk_about_it(session, monkeypatch):
    """While a typed file was laid over a long book, every question to the disk waited its turn, and page turns took a second."""
    from pathlib import Path
    session.close()
    store = Store(session.store.folder)
    store.book()
    asked, real = [], Path.stat
    monkeypatch.setattr(Path, "stat", lambda path, **more: (asked.append(path.name), real(path, **more))[1])
    store.page(PAGE)
    store.book()
    assert asked == []


def test_details_that_another_window_just_brought_back_are_read(session, monkeypatch):
    """This window read book.json without them, and then found nothing to bring back: the other one had been quicker."""
    store = session.store
    store.change_book(title="שם הספר", public_domain="yes")
    path = store.folder / "book.json"
    data = path.read_bytes()
    path.write_bytes(data[:80])
    assert store.book().public_domain == "unknown"
    path.with_name("book.json.damaged").write_bytes(data)
    here, other, arrived = Store(store.folder), Store(store.folder), Store._arrived

    def slower(self, asked):
        found = arrived(self, asked)
        if self is here:
            monkeypatch.setattr(Store, "_arrived", arrived)
            assert other.book().title == "שם הספר"
        return found

    monkeypatch.setattr(Store, "_arrived", slower)
    found = here.book()
    assert (found.title, found.public_domain) == ("שם הספר", "yes")
