"""Each finished page is counted; the counts add up by working session. Invented text only."""

from types import SimpleNamespace

import pytest
from PIL import Image

from heocr_proofreader import donation
from heocr_proofreader.model import Choice, Page, PageText, Reading, TextLine, Token
from heocr_proofreader.parts import Parts
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session


def open_book(store):
    parts = Parts(reading=SimpleNamespace(local_readers=lambda: ()), services=SimpleNamespace(service_readers=lambda: ()),
                  donation=SimpleNamespace(page_done=lambda *a: None, page_reopened=lambda *a: None,
                                           send_waiting=lambda settings, cancel: 0))
    return Session(store, Settings(consent="no"), parts=parts)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(donation, "app_folder", lambda: tmp_path / "app")
    store = Store.create(tmp_path, "ספר בדיקה")
    store.change_book(pages=["p1", "p2"])
    for page in ("p1", "p2"):
        store.save_page(Page(page, state="ready"))
        store.save_text(PageText(page, [TextLine("l", [
            Token("w1", "גשם", [Choice("גשם", ["heocr"]), Choice("גשמ", ["gemini"])], "strong", "letters"),
            Token("w2", "רב", [Choice("רב", ["heocr"])], "soft"), Token("w3", "ירד", [Choice("ירד", ["heocr"])]),
            Token("w4", "גשם", [Choice("גשם", ["heocr"])]),
        ])]))
        store.save_reading(page, Reading("heocr", "heocr"))
        Image.new("RGB", (8, 8), "white").save(store.scan(page))
    return store


def test_the_page_view_counts_and_finished_pages_add_up_by_session(store):
    session = open_book(store)
    try:
        view = session.edit("p1", {"do": "type_all", "token": "w1", "text": "גשום"})
        assert [t["text"] for t in view["text"]["lines"][0]["tokens"]] == ["גשום", "רב", "ירד", "גשום"]
        assert view["stats"] == {"flagged": 2, "fixed": 1, "kept": 0, "left": 1, "unflagged": 1}
        assert session.edit("p1", {"do": "undo"})["text"]["lines"][0]["tokens"][3]["text"] == "גשם"  # one step
        session.edit("p1", {"do": "type_all", "token": "w1", "text": "גשום"})
        session.edit("p1", {"do": "read_page"})
        session.edit("p1", {"do": "undo"})  # opened again, and finished again: counted once
        session.edit("p1", {"do": "read_page"})
        first = session.history()
    finally:
        session.close()
    assert len(first) == 1 and first[0]["pages"] == 1
    # Finishing and undoing can re-vote the untouched words' marks, so only what the proofreader did is fixed here.
    assert (first[0]["fixed"], first[0]["unflagged"], first[0]["left"]) == (1, 1, 0) and first[0]["flagged"] >= 1

    later = open_book(store)
    try:
        later._started = "2099-01-01T00:00:00Z"
        later.edit("p2", {"do": "read_page"})
        rows = later.history()
    finally:
        later.close()
    assert [row["pages"] for row in rows] == [1, 1] and rows[0]["session"] == "2099-01-01T00:00:00Z"
    assert rows[0]["fixed"] == rows[0]["unflagged"] == 0 and rows[0]["kept"] == rows[0]["flagged"] >= 1


def test_a_damaged_history_line_is_skipped(store):
    (store.folder / "history.jsonl").write_text('{"session": "s", "page": "p1", "flagged": 3}\n{"cut', "utf-8")
    session = open_book(store)
    try:
        assert session.history() == [{"session": "s", "pages": 1, "flagged": 3, "fixed": 0, "kept": 0, "left": 0, "unflagged": 0}]
    finally:
        session.close()


def test_edit_log_distinguishes_machine_choices_from_typed_text(store):
    session = open_book(store)
    try:
        session.edit("p1", {"do": "choose", "token": "w1", "choice": 1})
        session.edit("p1", {"do": "choose", "token": "w2", "choice": 0})
        session.edit("p1", {"do": "type", "token": "w1", "text": "גשם", "source": "gemini"})
        assert [row["source"] for row in donation._action_log(store, "p1")] == ["gemini", "reader", "human"]
    finally:
        session.close()


def test_book_replace_returns_word_count_and_can_be_undone_per_page(store):
    session = open_book(store)
    try:
        assert session.replace_words("גֶּשֶׁם", "שמש", None) == {"pages": ["p1", "p2"], "count": 4}
        assert [token.text for token in store.text("p2").tokens()] == ["שמש", "רב", "ירד", "שמש"]
        session.edit("p1", {"do": "undo"})
        assert next(store.text("p1").tokens()).text == "גשם"
        assert next(store.text("p2").tokens()).text == "שמש"
    finally:
        session.close()


def test_book_phrase_and_sign_replacements_agree_with_search_and_undo(store):
    from heocr_proofreader.window.search import BookSearch

    session = open_book(store)
    try:
        search = BookSearch()
        pages = ("p1", "p2")
        found = search.find("גֶּשֶׁם רב", pages, session.page_view, whole_words=True)
        assert found["total"] == 2 and found["available"] == 2
        result = session.replace_words("גֶּשֶׁם רב", "טַל־קל –", None)
        assert result == {"pages": ["p1", "p2"], "count": 2}
        assert session.replace_words("-", "—", None) == {"pages": [], "count": 0}
        assert session.replace_words("–", "—", "p2") == {"pages": ["p2"], "count": 1}
        assert store.text("p2").text == "טַל־קל — ירד גשם"
        session.edit("p2", {"do": "undo"})
        assert store.text("p2").text == "טַל־קל – ירד גשם"
        session.edit("p1", {"do": "undo"})
        assert store.text("p1").text == "גשם רב ירד גשם"
    finally:
        session.close()
