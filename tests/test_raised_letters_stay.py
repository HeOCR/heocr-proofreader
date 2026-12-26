"""Letters the proofreader raised (a footnote mark) stay raised when the page is drafted again, also in a word nobody settled."""

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import PAGES, all_read, open_madeup, parts, wait_for

PAGE = "p0002"


@pytest.fixture
def session(tmp_path):
    found = open_madeup(tmp_path, services=False)
    found.read_all()
    wait_for(lambda: all_read(found, 2) and all(found.store.text(p) for p in PAGES) and not found._busy)
    found.show(PAGE)
    yield found
    found.close()


def raised(session):
    return [(t.text, t.sup) for t in session.store.text(PAGE).tokens() if t.sup]


@pytest.mark.parametrize("shaped", [False, True])
def test_raised_letters_stay_when_a_reading_comes_or_the_votes_change(session, shaped):
    tokens = [t for t in session.store.text(PAGE).tokens() if len(t.text) > 2 and t.by != "user" and not t.mark]
    if shaped:  # after a word was typed, new drafts go another way
        session.edit(PAGE, {"do": "type", "token": tokens[-1].id, "text": "מתוקן"})
    session.edit(PAGE, {"do": "superscript", "token": tokens[0].id, "start": 0, "end": 1})
    before = raised(session)
    assert before == [(tokens[0].text, [[0, 1]])]
    text = session.store.text(PAGE)
    text.readings = text.readings[:1]  # so that there is a new draft to save
    session.store.save_text(text)
    with session._lock:
        assert session._draft(PAGE)
    assert raised(session) == before
    draft = session.store.text(PAGE)
    assert [t.sup for t in session.parts.deciding.refresh_weights(draft, draft).tokens() if t.sup] == [[[0, 1]]]


def test_raised_letters_go_when_the_new_draft_has_another_word(session):
    text = session.store.text(PAGE)
    token = next(t for t in text.tokens() if len(t.text) > 2 and t.by != "user")
    token.sup = [[0, 1]]
    fresh = session.store.text(PAGE)
    next(t for t in fresh.tokens() if t.id == token.id).text = "אחר"
    changed = session.parts.deciding.refresh_weights(fresh, text)
    assert not any(t.sup for t in changed.tokens() if t.id == token.id and t.text != token.text)


def shown(view):
    return {t["id"]: t["sup"] for line in view["text"]["lines"] for t in line["tokens"] if t.get("sup")}


@pytest.mark.parametrize("finished", [False, True])
def test_the_page_view_shows_raised_letters_after_the_book_is_opened_again(session, finished):
    words = [t for t in session.store.text(PAGE).tokens() if len(t.text) > 2][:2]
    session.edit(PAGE, {"do": "superscript", "token": words[0].id, "start": 0, "end": 1})
    session.edit(PAGE, {"do": "superscript", "token": words[1].id, "start": 1, "end": 3})
    if finished:
        session.done(PAGE)
    session.close()
    again = Session(Store(session.store.folder), Settings(), parts=parts(services=False))
    try:
        expected = {words[0].id: [[0, 1]], words[1].id: [[1, 3]]}
        assert shown(again.show(PAGE, True)) == shown(again.show(PAGE)) == expected  # the window asks for the compact view
    finally:
        again.close()


def test_the_window_is_told_when_a_typed_word_loses_its_raised_letters(session):
    word = next(t for t in session.store.text(PAGE).tokens() if len(t.text) > 2)
    session.edit(PAGE, {"do": "superscript", "token": word.id, "start": 0, "end": 1})
    revision = session.store.text(PAGE).revision
    patch = session.edit(PAGE, {"do": "confirm", "token": word.id, "revision": revision}, True)["patch"]
    assert next(t for t in patch["words"] if t["id"] == word.id)["sup"] == [[0, 1]]
    patch = session.edit(PAGE, {"do": "type", "token": word.id, "text": "אחרת", "revision": patch["revision"]}, True)["patch"]
    assert next(t for t in patch["words"] if t["id"] == word.id)["sup"] == []  # the window lays the patch over the word it has
