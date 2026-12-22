"""A book in iCloud that was edited on two computers: the sync client keeps the second text of a page beside the first."""

import json
import threading
from types import SimpleNamespace

import pytest

from heocr_proofreader.workflow import Session
from support import all_read, open_madeup, wait_for

PAGE = "p0002"


@pytest.fixture
def session(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2) and session.store.text(PAGE) and not session._busy)
    session.show(PAGE)
    yield session
    session.close()


def words(session):
    return [token.text for token in session.store.text(PAGE).tokens() if token.text]


def corrected_elsewhere(session, name="text 2.json", word="תיקון"):
    """The page's text as another computer saved it, with its first word corrected there."""
    value = json.loads((session.store.page_folder(PAGE) / "text.json").read_text("utf-8"))
    token = next(token for line in value["lines"] for token in line["tokens"] if token["text"])
    token.update(text=word, by="user", mark="")
    (session.store.page_folder(PAGE) / name).write_text(json.dumps(value, ensure_ascii=False), "utf-8")


def test_a_second_copy_of_a_reading_is_not_another_reader(session):
    folder = session.store.page_folder(PAGE) / "readings"
    (folder / "heocr 2.json").write_bytes((folder / "heocr.json").read_bytes())
    (folder / "heocr-macbook.json").write_bytes((folder / "heocr.json").read_bytes())
    assert sorted(session.store.readings(PAGE)) == ["heocr", "heocr-n2"]
    assert len(session.page_view(PAGE)["readings"]) == 2


@pytest.mark.parametrize("name", ["text 2.json", "text (1).json", "text(1).json", "text (conflicted copy 2026-12-22).json",
                                  "text-MacBook.json", "text.sync-conflict-20261222-101500-ABCDEFG.json"])
def test_the_other_text_is_told_of_shown_and_undone(session, name):
    corrected_elsewhere(session, name)
    mine = words(session)
    assert session.book_view()["other_texts"] == [PAGE]
    assert session.show(PAGE)["other_text"] and not session.show("p0001r")["other_text"]
    session.edit(PAGE, {"do": "other_text"})
    assert words(session)[0] == "תיקון" and words(session)[1:] == mine[1:]
    session.edit(PAGE, {"do": "undo"})
    assert words(session) == mine and session.page_view(PAGE)["other_text"]


def test_a_long_book_opens_without_looking_for_them_and_the_window_is_told_after(session, monkeypatch):
    """Looking opens every page's folder. While the reader starts up, that held the window for a second in a long book."""
    corrected_elsewhere(session)
    store, looking, go_on, told = session.store, threading.Event(), threading.Event(), []
    real = store.has_other_text

    def slow(page):
        looking.set()
        assert go_on.wait(20)
        return real(page)
    monkeypatch.setattr(store, "has_other_text", slow)
    again = Session(store, session.settings, lambda name, data: told.append((name, data)), session.parts)
    try:
        assert looking.wait(20)
        assert again.book_view(count=False)["other_texts"] == []  # the book is there while the pages are looked through
        go_on.set()
        wait_for(lambda: ("other_texts", {"pages": [PAGE]}) in told)
        assert again.book_view(count=False)["other_texts"] == again.book_view()["other_texts"] == [PAGE]
    finally:
        go_on.set()
        again.close()


@pytest.mark.parametrize("error", [PermissionError("held by a sync client"), TypeError("a text of a form not known here")])
def test_the_window_is_told_also_when_a_page_can_not_be_counted_but_not_of_a_page_settled_meanwhile(session, monkeypatch, error):
    corrected_elsewhere(session)
    other = session.store.page_folder("p0001r") / "text 2.json"
    other.write_text((session.store.page_folder(PAGE) / "text 2.json").read_text("utf-8").replace(PAGE, "p0001r"), "utf-8")
    store, told, real = session.store, [], session.store.has_other_text
    monkeypatch.setattr(Session, "_page_counts", lambda *_args: (_ for _ in ()).throw(error))

    def look(page):
        found = real(page)
        if page == "p0001r":
            store.settle_other_texts(page)  # "keep" was pressed
        return found
    monkeypatch.setattr(store, "has_other_text", look)
    again = Session(store, session.settings, lambda name, data: told.append((name, data)), session.parts)
    try:
        wait_for(lambda: any(name == "other_texts" for name, _ in told))
        assert ("other_texts", {"pages": [PAGE]}) in told
    finally:
        again.close()


def test_after_the_choice_both_texts_are_still_in_the_book(session):
    first = next(token for token in session.store.text(PAGE).tokens() if token.text)
    session.edit(PAGE, {"do": "type", "token": first.id, "text": "כאן"})
    corrected_elsewhere(session)
    session.edit(PAGE, {"do": "other_text"})
    assert session.page_view(PAGE)["other_text"]  # now this computer's text is the other one
    assert not session.keep_text(PAGE)["other_text"]
    assert words(session)[0] == "תיקון"
    kept = " ".join(path.read_text("utf-8") for path in session.store.page_folder(PAGE).glob("text*.kept*"))
    assert "תיקון" in kept and "כאן" in kept


def test_a_copy_with_the_same_words_and_a_damaged_one_are_not_told_of(session):
    folder = session.store.page_folder(PAGE)
    (folder / "text 2.json").write_bytes((folder / "text.json").read_bytes())
    (folder / "text 3.json").write_text('{"page": "p00', "utf-8")
    assert not session.page_view(PAGE)["other_text"]
    assert (folder / "text 3.json").is_file()


@pytest.mark.parametrize("change", [
    lambda value: value["notes"].append({"id": "n9", "text": "לבדוק מול הסריקה", "token": None, "created": ""}),
    lambda value: value["lines"][1].update(kind="heading", by="user"),
    lambda value: value["lines"][1].update(starts=True),
], ids=["a note", "a line's kind", "a paragraph"])
def test_a_second_text_with_the_same_words_and_other_work_in_it_is_told_of(session, change):
    folder = session.store.page_folder(PAGE)
    value = json.loads((folder / "text.json").read_text("utf-8"))
    change(value)
    (folder / "text 2.json").write_text(json.dumps(value, ensure_ascii=False), "utf-8")
    assert session.page_view(PAGE)["other_text"]
    session.edit(PAGE, {"do": "other_text"})
    assert len(session.store.text(PAGE).notes) == len(value["notes"])
    assert not session.keep_text(PAGE)["other_text"]


def test_the_page_as_it_was_when_done_is_not_another_computers_text(session):
    session.store.keep_done(PAGE)
    assert session.store.pages_with_other_text() == []


def test_a_text_that_arrives_while_a_draft_is_made_is_not_written_over(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2) and not session._busy)
        page = "p0002"
        path = session.store.page_folder(page) / "text.json"
        value = json.loads(path.read_text("utf-8"))
        value["readings"] = ["heocr"]  # so that there is a new draft to save
        path.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
        deciding = session.parts.deciding

        def decide(*args, **kwargs):
            draft = deciding.decide(*args, **kwargs)
            next(t for line in value["lines"] for t in line["tokens"] if t["text"]).update(text="שמשם", by="user", mark="")
            path.write_text(json.dumps(value, ensure_ascii=False), "utf-8")  # with the same revision
            return draft
        object.__setattr__(session.parts, "deciding", SimpleNamespace(**{**vars(deciding), "decide": decide}))
        with session._lock:
            assert not session._draft(page)
        assert "שמשם" in [t.text for t in session.store.text(page).tokens()]
        object.__setattr__(session.parts, "deciding", deciding)
        with session._lock:
            session._draft(page)  # and the next draft keeps it
        assert "שמשם" in [t.text for t in session.store.text(page).tokens()]
    finally:
        session.close()
