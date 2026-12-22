"""A book edited on two computers: undo and redo never take out the other computer's correction."""

import json

import pytest

from heocr_proofreader.parts import PartError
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


def test_after_a_conflict_both_corrections_can_still_be_reached(session):
    """What iCloud does: one computer's text becomes text.json and the other's is put beside it. Undo never drops either."""
    folder = session.store.page_folder(PAGE)
    arrives = another_computers_text(session, 3, "שם", 1)
    typed(session, 0, "כאן")
    (folder / "text 2.json").write_bytes((folder / "text.json").read_bytes())  # this computer's text
    arrives()  # with the same revision
    view = session.page_view(PAGE)
    assert view["other_text"] and "שם" in words(session) and "כאן" not in words(session)
    with pytest.raises(PartError):
        session.edit(PAGE, {"do": "undo"})
    assert "שם" in words(session)
    session.edit(PAGE, {"do": "other_text"})  # "Show the other text": ours is back
    assert "כאן" in words(session)
    session.edit(PAGE, {"do": "undo"})  # and undo goes back to the other computer's
    assert "שם" in words(session) and "כאן" not in words(session)
    session.edit(PAGE, {"do": "redo"})
    assert "כאן" in words(session)
    session.keep_text(PAGE)
    kept = " ".join(path.read_text("utf-8") for path in folder.glob("text*"))
    assert "שם" in kept and "כאן" in kept  # both are still in the book's folder
