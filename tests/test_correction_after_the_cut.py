"""A page is corrected on a second computer that is offline, and is cut here meanwhile. The correction is told of and shown, never put in."""

import json
import shutil

import pytest

from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from test_cut_is_one_step import make, work

P = "p0001"


@pytest.fixture
def session(tmp_path):
    session = opened(make(tmp_path / "here"))
    yield session
    session.close(wait=.2)


def opened(store):
    return Session(store, Settings(library=str(store.folder.parent), consent="no", updates="no"))


def away(session, tmp_path, page, word="מרחוק"):
    """The same page corrected in a copy of the book: the file that the sync client will bring."""
    copy = tmp_path / f"away-{page}-{word}"
    shutil.copytree(session.store.folder, copy)
    other = Store(copy)
    text = other.text(page)
    next(text.tokens()).text = word
    other.save_text(text, {"do": "type", "token": "t00", "text": word})
    return other.page_folder(page) / "text.json"


def arrives(session, page, path, name):
    shutil.copyfile(path, session.store.page_folder(page) / name)


@pytest.mark.parametrize("name", ["text.json", "text 2.json", "text (1).json"])
def test_it_is_told_of_shown_and_not_put_in(session, tmp_path, name):
    late = away(session, tmp_path, P)
    new = session.set_split(0, .5)
    assert session.book_view()["late_texts"] == []
    had = work(session.store)
    arrives(session, P, late, name)
    told, = session.book_view()["late_texts"]
    assert told["page"] == P and told["now"] == new
    view = session.late_text(P, told["mark"])
    assert [w["text"] for line in view["lines"] for w in line if w["missing"]] == ["מרחוק"] and sorted(view["notes"]) == ["ברק", "גשם"]
    assert work(session.store) == had and work(Store(session.store.folder)) == had
    kept = session.store.page_folder(P) / name
    assert session.settle_late_text(P, told["mark"])["late_texts"] == [] and kept.read_bytes() == late.read_bytes()
    assert Store(session.store.folder).late_texts() == []  # also after the book is opened again
    with pytest.raises(PartError):
        session.late_text(P, told["mark"])
    arrives(session, P, later(late), name)
    assert len(session.store.late_texts()) == 1  # a further one is


def later(path):
    found = json.loads(path.read_text("utf-8"))
    found["lines"][0]["tokens"][0]["text"] = "שוב"
    path.with_name("later.json").write_text(json.dumps(found), "utf-8")
    return path.with_name("later.json")


def test_after_undo_it_is_about_the_halves(session, tmp_path):
    right, _ = session.set_split(0, .5)
    late = away(session, tmp_path, right)
    assert session.undo_split(right) == [P] and session.store.late_texts() == []
    arrives(session, right, late, "text.json")
    told, = session.book_view()["late_texts"]
    assert told["page"] == right and told["now"] == [P]


def test_after_undo_and_another_cut_the_old_page_s_own_work_is_not_news(session, tmp_path):
    right, _ = session.set_split(0, .5)
    session.undo_split(right)
    session.edit(P, {"do": "type", "token": "t00", "text": "כאן"})
    late = away(session, tmp_path, P)
    session.set_split(0, .45)
    assert session.store.late_texts() == []
    arrives(session, P, late, "text.json")
    assert [page for page, *_ in session.store.late_texts()] == [P]


def test_half_a_file_waits_and_an_old_note_says_nothing(session, tmp_path):
    late = away(session, tmp_path, P)
    session.set_split(0, .5)
    path = session.store.page_folder(P) / "text 2.json"
    path.write_bytes(late.read_bytes()[:200])
    assert session.store.late_texts() == []
    arrives(session, P, late, path.name)
    assert len(session.store.late_texts()) == 1
    for note in (session.store.folder / "cuts").glob("*.json"):
        cut = json.loads(note.read_text("utf-8"))
        del cut["texts"]
        note.write_text(json.dumps(cut), "utf-8")
    assert session.store.late_texts() == []


def test_the_window_is_told_when_the_book_is_opened(session, tmp_path):
    late = away(session, tmp_path, P)
    session.set_split(0, .5)
    arrives(session, P, late, "text.json")
    told = []
    session._notify = lambda name, event: told.append((name, event))
    session._look_for_other_texts()
    (name, event), = told
    api = Api(Settings())
    api._session = session
    one, = event["texts"]
    assert name == "late_texts" and api.call("late_text", one["page"], one["mark"])["lines"]
    assert api.call("settle_late_text", one["page"], one["mark"])["late_texts"] == []
