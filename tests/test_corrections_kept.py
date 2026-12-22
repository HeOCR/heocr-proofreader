"""A correction someone typed is not lost when a synced book, a full disk or a damaged file gets in the way."""

import json

import pytest

import support
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import PAGES, all_read, open_madeup, wait_for

PAGE = "p0002"


@pytest.fixture
def session(tmp_path):
    found = open_madeup(tmp_path, services=False)
    found.read_all()
    wait_for(lambda: all_read(found, 2) and all(found.store.text(p) for p in PAGES) and not found._busy)
    found.show(PAGE)
    yield found
    found.close()


def typed(session, at, text):
    token = [t for t in session.store.text(PAGE).tokens() if t.text][at]
    return session.edit(PAGE, {"do": "type", "token": token.id, "text": text})


def words(session):
    return [t.text for t in session.store.text(PAGE).tokens() if t.text]


def another_computers_text(session, at, text, steps):
    """The page as another computer saved it after ``steps`` changes, one of them this word. Written as a sync client does."""
    path = session.store.page_folder(PAGE) / "text.json"
    other = json.loads(path.read_text("utf-8"))
    found = [t for line in other["lines"] for t in line["tokens"] if t["text"]]
    found[at].update(text=text, by="user", mark="")
    other["revision"] += steps

    def arrives():
        path.write_text(json.dumps(other, ensure_ascii=False), "utf-8")
    return arrives


@pytest.mark.parametrize("step", ["undo", "redo"])
def test_undo_and_redo_leave_another_computers_correction_alone(session, step):
    typed(session, 0, "כאן")
    if step == "redo":
        session.edit(PAGE, {"do": "undo"})
    arrives = another_computers_text(session, 3, "שם", 0)  # as many changes there as here: the revision is the same
    arrives()
    with pytest.raises(PartError) as refused:
        session.edit(PAGE, {"do": step})
    assert refused.value.code == "undo_changed" and "שם" in words(session)
    typed(session, 1, "אחר")  # the work goes on from the other computer's text
    session.edit(PAGE, {"do": "undo"})
    assert "שם" in words(session) and "אחר" not in words(session)


def test_a_word_only_looked_at_does_not_bring_the_old_undo_back(session):
    typed(session, 0, "כאן")
    another_computers_text(session, 3, "שם", 0)()
    session.looked(PAGE, [t.id for t in session.store.text(PAGE).tokens()][:4])
    session.edit(PAGE, {"do": "undo"})  # nothing to undo any more
    assert "שם" in words(session)


def test_undo_still_works_on_this_computers_own_text(session):
    before = words(session)
    typed(session, 0, "כאן")
    session.looked(PAGE, [t.id for t in session.store.text(PAGE).tokens()][:4])
    session.edit(PAGE, {"do": "undo"})
    assert words(session) == before
    session.edit(PAGE, {"do": "redo"})
    assert words(session)[0] == "כאן"


def test_a_page_saved_on_a_full_disk_is_not_thrown_away_by_a_new_cut(session, monkeypatch):
    with monkeypatch.context() as full:
        full.setattr(session.store, "change_page", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
        with pytest.raises(OSError):
            typed(session, 0, "מתוקן")
    assert session.store.page(PAGE).state == "ready"  # the text was saved, the page's state was not
    with pytest.raises(PartError) as refused:
        session.set_split(session.store.page(PAGE).source_index, 0.5)
    assert refused.value.code == "page_open" and "מתוקן" in words(session)


@pytest.mark.parametrize("closed", [False, True])
def test_a_damaged_page_that_was_never_finished_is_drafted_again(session, closed):
    draft = words(session)
    typed(session, 0, "מתוקן")
    path = session.store.page_folder(PAGE) / "text.json"
    cut = path.read_bytes()[:500]
    path.write_bytes(cut)
    again = session
    if closed:
        session.close()
        again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
    try:
        assert again.page_view(PAGE)["text"] is not None
        assert words(again) == draft and path.with_name("text.json.damaged").read_bytes() == cut  # kept beside it
        typed(again, 1, "שוב")  # and it can be corrected
    finally:
        if closed:
            again.close()


def test_an_export_has_a_damaged_page_that_was_not_opened(session):
    (session.store.page_folder(PAGE) / "text.json").write_bytes(b"")
    assert session._reviewed(PAGE).lines
