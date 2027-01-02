"""A cut, another cut, a join or a step back is one step on the disk: stopped or refused at any file operation, and with a second window
at work, the book opens with all that the person had."""

import json
import os
import shutil
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

from heocr_proofreader.model import Note, Page, PageText, Picture, TextLine, Token
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import PageGone, Store
from heocr_proofreader.workflow import Session

_told = None  # what to do before each file operation that changes the disk, of the thread that set it


def _hook(event, args):
    global _told
    if _told is None or _told[0] != threading.get_ident():
        return
    if event == "open":
        mode, flags = args[1], args[2]
        if not (isinstance(mode, str) and set(mode) & set("wax+")) and not (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            return
    elif event not in ("os.rename", "os.mkdir", "os.remove", "os.rmdir", "os.link", "os.truncate"):
        return
    told, _told = _told, None  # its own file operations are not asked about
    try:
        told[1](event, args[0])
    finally:
        _told = told


sys.addaudithook(_hook)  # there is no way to take it out again; with nothing told it does nothing


@contextmanager
def before_each(what):
    global _told
    _told = threading.get_ident(), what
    try:
        yield
    finally:
        _told = None


def make(folder):
    """One wide page with words on both halves and over the middle, notes, marks, pictures and frames, and a page after it."""
    store = Store.create(folder, "ספר")
    store.save_page(Page("p0001", state="open"))
    store.save_page(Page("p0002", 1, state="open"))
    store.change_book(pages=["p0001", "p0002"])
    lines = []
    for n in range(9):
        left, top = (.64, .07, .31)[n % 3], .05 + n * .06
        tokens = [Token(f"t{n}{k}", f"מילה{n}{k}", by="user", box=(left + .21 - k * .07, top, left + .27 - k * .07, top + .03),
                        sup=[[0, 1]] if k == 1 else [], mark="strong" if k == 2 else "", why="letters" if k == 2 else "") for k in range(4)]
        lines.append(TextLine(f"l{n}", tokens, box=(left, top, left + .28, top + .03), frame=f"f{n}" if n % 2 else "", frame_align="center"))
    store.save_text(PageText("p0001", lines, notes=[Note("n1", "גשם", "t01"), Note("n2", "ברק")],
                             pictures=[Picture("a", (.06, .78, .24, .9)), Picture("b", (.71, .78, .84, .9))]), {"do": "type", "token": "t00"})
    store.save_text(PageText("p0002", [TextLine("m", [Token("mt", "אחריו", by="user")])]), {"do": "type", "token": "mt"})
    store.save_reference("עוד מהדורה", {"p0001": "עוד מהדורה"})
    store.save_second_pass(["p0001", "p0002"])
    return store


def work(store):
    """All that a person would miss, wherever it stands. Each page has to be there."""
    pages = store.book().pages
    found = [store.text(page) for page in pages]
    assert all(found) and pages[-1] == "p0002" and {store.page(page).state for page in pages} == {"open"}
    tokens = [token for text in found for token in text.tokens()]
    return (sorted((t.text, t.by, str(t.sup)) for t in tokens), sorted(t.text for t in tokens if t.mark and t.why == "letters"),
            sorted(note.text for text in found for note in text.notes), sorted(p.id for text in found for p in text.pictures),
            sorted((t.text, line.frame_align) for text in found for line in text.lines if line.frame for t in line.tokens),
            sorted("".join(store.reference(page) or "" for page in pages)), set(store.second_pass()) == set(pages),
            [any(store.changed(page) for page in pages[:-1]), store.changed("p0002")])


def opened(store):
    return Session(store, Settings(library=str(store.folder.parent), consent="no", updates="no"))


STEPS = {"cut": ([], lambda s: s.set_split(0, .5)), "cut elsewhere": ([.5], lambda s: s.set_split(0, .42)),
         "join": ([.5], lambda s: s.set_split(0, None)), "take back a cut": ([.5], lambda s: s.undo_split(s.store.book().pages[0])),
         "take back another": ([.5, .42], lambda s: s.undo_split(s.store.book().pages[0])),
         "take back a join": ([.5, None], lambda s: s.undo_split(s.store.book().pages[0]))}


def at(tmp_path, name):
    """A session in which everything before the step has been done."""
    session = opened(make(tmp_path))
    for cut in STEPS[name][0]:
        session.set_split(0, cut)
    return session


@pytest.mark.parametrize("name", STEPS)
def test_the_computer_stops_before_any_file_operation(tmp_path, name):
    session = at(tmp_path / "book", name)
    store, had, stops, seen = session.store, work(session.store), [], set()
    pages = store.book().pages

    def stop(event, path):
        stops.append(event)
        for kind in ("as it is", "half a file", "no book.json"):
            frozen = tmp_path / "frozen"
            shutil.copytree(store.folder, frozen)
            if kind == "half a file":  # what was being written is not whole
                for new in frozen.rglob("*.new"):
                    if new.is_file():
                        new.write_bytes(new.read_bytes()[:new.stat().st_size // 2])
            if kind == "no book.json":
                (frozen / "book.json").unlink()
                (frozen / "book.json.new").unlink(missing_ok=True)
            again = Store(frozen)
            assert work(again) == had, (kind, len(stops), event, path)
            seen.add(tuple(again.book().pages))
            shutil.rmtree(frozen)

    with before_each(stop):
        STEPS[name][1](session)
    assert work(store) == work(Store(store.folder)) == had
    assert seen == {tuple(pages), tuple(store.book().pages)} and len(stops) > (3 if name.startswith("take") else 20)
    session.close(wait=.2)


@pytest.mark.parametrize("stays", [False, True], ids=["once", "stays full"])
@pytest.mark.parametrize("name", STEPS)
def test_a_full_disk_at_any_file_operation(tmp_path, name, stays):
    for step in range(1, 500):
        session = at(tmp_path / str(step), name)
        store, calls = session.store, []
        other, had, pages = Store(store.folder), work(store), store.book().pages
        done = False

        def full(event, path, calls=calls, step=step):
            calls.append(event)
            if len(calls) == step or stays and len(calls) > step:
                raise OSError(28, "No space left on device", str(path))

        with before_each(full):
            try:
                STEPS[name][1](session)
                done = True
            except OSError:
                pass
        assert work(store) == work(other) == work(Store(store.folder)) == had, step
        assert done or store.book().pages == pages  # what was refused was not made
        if not done:
            STEPS[name][1](session)  # with room on the disk again
            assert work(store) == had and store.book().pages != pages
        session.close(wait=.2)
        shutil.rmtree(tmp_path / str(step))
        if len(calls) < step:
            break
    assert len(calls) < step and step > (3 if name.startswith("take") else 20)


def word(store):
    return {token.text for page in store.book().pages for token in store.text(page).tokens()}


@pytest.mark.parametrize("name", ["cut", "cut elsewhere", "join"])
@pytest.mark.parametrize("times", [1, 9])
def test_a_second_window_saves_while_the_first_one_cuts(tmp_path, monkeypatch, name, times):
    first = at(tmp_path, name)
    second, saved = opened(Store(first.store.folder)), []
    replace = first.store.replace_pages

    def late(old, sheets):
        if len(saved) < times:
            saved.append(f"תיקון{len(saved)}")
            token = next(second.store.text(old[0]).tokens())
            second.edit(old[0], {"do": "type", "token": token.id, "text": saved[-1]})
        return replace(old, sheets)

    monkeypatch.setattr(first.store, "replace_pages", late)
    pages = first.store.book().pages
    if times == 1:
        assert STEPS[name][1](first) != pages
    else:  # it never stops: rather no cut
        with pytest.raises(PartError, match="stale_page"):
            STEPS[name][1](first)
        assert first.store.book().pages == pages
    assert saved[-1] in word(Store(first.store.folder))
    first.close(wait=.2)
    second.close(wait=.2)


def test_a_second_window_saves_while_the_first_one_takes_the_cut_back(tmp_path, monkeypatch):
    first = at(tmp_path, "join")
    second, back = opened(Store(first.store.folder)), first.store.put_back

    def late(now, old):
        token = next(second.store.text(now[1]).tokens())
        second.edit(now[1], {"do": "type", "token": token.id, "text": "תיקון"})
        return back(now, old)

    monkeypatch.setattr(first.store, "put_back", late)
    with pytest.raises(PartError, match="cut_changed"):
        first.undo_split(first.store.book().pages[0])
    assert "תיקון" in word(Store(first.store.folder))
    first.close(wait=.2)
    second.close(wait=.2)


def test_a_window_that_still_shows_the_old_page_is_told(tmp_path):
    first = at(tmp_path, "cut")
    second = opened(Store(first.store.folder))
    text = second.store.text("p0001")
    first.set_split(0, .5)
    with pytest.raises(PartError, match="cut_elsewhere"):
        second.edit("p0001", {"do": "type", "token": "t00", "text": "אבוד"})
    with pytest.raises(PageGone):
        second.store.save_text(text)
    second.store.change_book(title="שם אחר")  # and it does not bring the old pages back
    assert len(first.store.book().pages) == 3 and Store(first.store.folder).book().title == "שם אחר"
    first.undo_split(first.store.book().pages[0])
    second.edit("p0001", {"do": "type", "token": "t00", "text": "נשמר"})
    assert "נשמר" in word(first.store)
    first.close(wait=.2)
    second.close(wait=.2)


def test_two_windows_at_once(tmp_path):
    """One cuts and takes back again and again, the other corrects: each word it was told is saved is in the book."""
    first = at(tmp_path, "cut")
    store, saved, failed = Store(first.store.folder), [], []

    def correct():
        try:
            for n in range(60):
                page = store.book().pages[0]
                text = store.text(page)
                token = next((t for t in text.tokens() if t.id == "t00"), None) if text else None
                if token is None:
                    continue
                token.text = f"גרסה{n}"
                try:
                    store.save_text(text, {"do": "type", "token": "t00"}, check_revision=True)
                    saved.append(token.text)
                except Exception as error:  # noqa: BLE001
                    if type(error).__name__ not in ("StaleText", "PageGone"):
                        raise
        except BaseException as error:  # noqa: BLE001
            failed.append(error)

    other = threading.Thread(target=correct)
    other.start()
    while other.is_alive():
        try:
            first.set_split(0, .5)
            first.undo_split(first.store.book().pages[0])
        except PartError as error:
            assert str(error) in ("stale_page", "cut_changed")
            if str(error) == "cut_changed":
                first.set_split(0, None)
    other.join()
    assert not failed and saved and saved[-1] in word(Store(first.store.folder))
    first.close(wait=.2)


def test_a_page_nobody_corrected_is_cut_beside_what_was_put_aside(tmp_path):
    """Its cut deletes the page's files: never those of a page that gave its place to others, and never what a second window typed."""
    session = at(tmp_path, "cut")
    store = session.store
    session.set_split(0, .5)
    kept = {p: p.read_bytes() for p in store.page_folder("p0001").rglob("*.json")}
    for page in store.book().pages[:2]:  # as if they had only been read
        for name in ("text.json", "log.jsonl"):
            (store.page_folder(page) / name).unlink(missing_ok=True)
        store.change_page(page, state="ready")
    for cut, count in ((.45, 2), (None, 1), (.5, 2)):
        new = session.set_split(0, cut)
        assert len(new) == count and store.book().pages == [*new, "p0002"] and "p0001" not in new
    assert {p: p.read_bytes() for p in store.page_folder("p0001").rglob("*.json")} == kept
    session.close(wait=.2)


def test_a_damaged_note_of_a_cut_hides_nothing(tmp_path):
    session = at(tmp_path, "join")
    store = session.store
    note, = (store.folder / "cuts").glob("*.json")
    assert json.loads(note.read_text("utf-8"))["made"] is True
    note.write_text("{", "utf-8")
    assert len(Store(store.folder).book().pages) == 3
    (store.folder / "book.json").unlink()
    assert set(Store(store.folder).as_found().pages) >= {"p0001", "p0002"} and len(Store(store.folder).as_found().pages) == 4
    session.close(wait=.2)
