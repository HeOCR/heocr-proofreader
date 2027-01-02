"""A full disk or a damaged file never costs the corrections of a page, or the page."""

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


def test_a_page_saved_on_a_full_disk_is_not_thrown_away_by_a_new_cut(session, monkeypatch):
    with monkeypatch.context() as full:
        full.setattr(session.store, "change_page", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
        with pytest.raises(OSError):
            typed(session, 0, "מתוקן")
    assert session.store.page(PAGE).state == "ready"  # the text was saved, the page's state was not
    halves = session.set_split(session.store.page(PAGE).source_index, 0.5)
    assert "מתוקן" in [t.text for page in halves for t in session.store.text(page).tokens()]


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


@pytest.mark.parametrize("what", ["note", "kind", "paragraph", "superscript"])
@pytest.mark.parametrize("log", [True, False])
def test_other_work_saved_on_a_full_disk_is_not_thrown_away_either(session, monkeypatch, what, log):
    text = session.store.text(PAGE)
    token, line = next(t for t in text.tokens() if len(t.text) > 2), text.lines[1]
    change = {"note": {"do": "note", "token": token.id, "text": "לבדוק"}, "kind": {"do": "kind", "line": line.id, "kind": "heading"},
              "paragraph": {"do": "paragraph", "line": line.id, "start": True},
              "superscript": {"do": "superscript", "token": token.id, "start": 0, "end": 1}}[what]
    with monkeypatch.context() as full:
        full.setattr(session.store, "change_page", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
        with pytest.raises(OSError):
            session.edit(PAGE, change)
    saved = session.store.text(PAGE)
    assert saved.revision > text.revision
    if not log and what != "superscript":  # the disk was too full for the log too; raised letters come from a typed file as well
        (session.store.page_folder(PAGE) / "log.jsonl").unlink()
    right, _ = session.set_split(session.store.page(PAGE).source_index, 0.5)  # the work is shared between the halves, and comes back
    session.undo_split(right)
    assert session.store.text(PAGE) == saved


def test_a_page_nobody_changed_can_be_cut(session):
    assert len(session.set_split(session.store.page(PAGE).source_index, 0.5)) == 2


def test_no_draft_is_written_for_a_text_that_has_not_arrived_from_another_computer_yet(session):
    typed(session, 0, "מתוקן")
    session.close()
    path = session.store.page_folder(PAGE) / "text.json"
    corrected = path.read_bytes()
    path.unlink()
    again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
    try:
        again.page_view(PAGE)
        again._reviewed(PAGE)
        assert not path.exists()
        path.write_bytes(corrected)  # it arrives
        assert "מתוקן" in words(again)
    finally:
        again.close()


@pytest.fixture
def arriving(session):
    """A page corrected on another computer: this one still has the older text, and the corrected one is on its way."""
    path = session.store.page_folder(PAGE) / "text.json"
    older = path.read_bytes()
    typed(session, 0, "מתוקן")
    session.close()
    corrected = path.read_bytes()
    path.write_bytes(older)
    again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
    yield again, path, corrected
    again.close()


@pytest.mark.parametrize("cut", [0, 700])
def test_a_text_that_is_still_being_copied_is_not_damaged(arriving, monkeypatch, cut):
    session, path, corrected = arriving
    monkeypatch.setattr("heocr_proofreader.store.time.sleep", lambda seconds: path.write_bytes(corrected))  # meanwhile
    path.write_bytes(corrected[:cut])
    assert "מתוקן" in words(session)
    assert not list(path.parent.glob("*.damaged*"))


@pytest.mark.parametrize("cut", [0, 700])
def test_a_text_put_aside_too_early_is_told_of_once_it_is_whole(arriving, cut):
    session, path, corrected = arriving
    aside = path.with_name("text.json.damaged-lost")  # not cut in its place first: a thread of the session could put it aside itself
    aside.write_bytes(corrected[:cut])
    path.unlink()
    assert not session.page_view(PAGE)["other_text"] and "מתוקן" not in words(session)  # drafted again
    assert not aside.exists() and not session.store.has_other_text(PAGE)
    with open(path.with_name("text.json.damaged"), "ab") as f:  # a slow copy goes on in the same file
        f.write(corrected[cut:])
    assert session.page_view(PAGE)["other_text"] and session.store.pages_with_other_text() == [PAGE]
    session.edit(PAGE, {"do": "other_text"})
    assert "מתוקן" in words(session)


def test_a_text_put_aside_too_early_comes_back_when_nothing_took_its_place(arriving):
    session, path, corrected = arriving
    path.unlink()
    path.with_name("text.json.damaged-lost").write_bytes(corrected)
    assert "מתוקן" in words(session) and not session.store.text_lost(PAGE)


def test_a_finished_page_comes_back_whoever_finds_its_damaged_file_first(session):
    typed(session, 0, "מתוקן")
    session.edit(PAGE, {"do": "confirm_rest"})
    session.store.keep_done(PAGE)
    session.store.change_page(PAGE, state="done")
    (session.store.page_folder(PAGE) / "text.json").write_bytes(b"{")
    assert not session.store.repeat_answers(PAGE)  # asked about every page when a book opens
    assert "מתוקן" in words(session)


def test_a_damaged_page_is_drafted_again_also_by_a_later_window(session):
    """Opening the book finds the damaged file. The person closes it without going to that page."""
    typed(session, 0, "מתוקן")
    session.close()
    folder = session.store.page_folder(PAGE)
    (folder / "text.json").write_bytes(b"{")
    for page in ("p0001r", PAGE):
        again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
        try:
            again.store.repeat_answers(PAGE)
            shown = again.page_view(page)["text"]
        finally:
            again.close()
    assert shown is not None and (folder / "text.json.damaged").read_bytes() == b"{"
    (folder / "text.json").unlink()  # the next time the text is only not there: it may be on its way from another computer
    again = Session(Store(session.store.folder), Settings(), parts=support.parts(False))
    try:
        assert again.page_view(PAGE)["text"] is None and not (folder / "text.json").exists()
    finally:
        again.close()


def test_a_draft_refused_by_a_full_disk_is_made_the_next_time(session, monkeypatch):
    path = session.store.page_folder(PAGE) / "text.json"
    path.write_bytes(b"{")
    with monkeypatch.context() as full:
        full.setattr(session.store, "_write", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
        with pytest.raises(OSError):
            session.page_view(PAGE)
    assert session.page_view(PAGE)["text"] is not None and path.with_name("text.json.damaged").read_bytes() == b"{"
