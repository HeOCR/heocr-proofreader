"""A book can skip only the vowel marks its typist left out throughout a page."""

from dataclasses import replace
from unittest.mock import patch

from heocr_proofreader import imported
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api

PRINT = "עָנָן לָבָן שָׁט בַּשָּׁמַיִם"
TYPED = "ענן לבן שט בשמים"


def comparison(page, typed, read=PRINT):
    tokens = [Token(str(i), word) for i, word in enumerate(read.split())]
    draft = PageText(page, [TextLine("a", tokens, kind="verse")], readings=["heocr"])
    return imported.apply(draft, typed, small="after", niqqud="auto")


def test_exact_points_only():
    token = next(comparison("a", TYPED).tokens())
    assert imported.points_only(token)
    assert not imported.points_only(replace(token, mark="strong"))
    assert not imported.points_only(replace(token, by="user"))
    assert not imported.points_only(replace(token, why="transcription_missing"))
    for read in ["עָנָן,", "ענק", "עָנָן֑", "ענן"]:
        assert not imported.points_only(replace(token, choices=[token.choices[0], replace(token.choices[1], text=read)]))


def test_original_page_including_unmatched_words_and_presentation_forms():
    page = comparison("a", TYPED)
    assert imported.unpointed_page(page, TYPED)
    assert not imported.unpointed_page(page, TYPED + " שָם")
    assert not imported.unpointed_page(page, "שׁ " + TYPED)
    assert not imported.unpointed_page(comparison("a", "ענן בין עצי היער"), "ענן בין עצי היער")


def book(tmp_path, title):
    store = Store.create(tmp_path, title)
    parts = {"a": TYPED, "b": "עָנן לבן שט בשמים", "c": "ענן, לבן שט בשמים", "d": "ענן לבן שט במים"}
    for page, typed in parts.items():
        store.save_page(Page(page, state="ready"))
        store.save_text(comparison(page, typed))
    store.change_book(pages=list(parts))
    store.save_transcription("\n".join(parts.values()), parts)
    store.finish_review()
    return store


def open_book(store, positions):
    api = Api(Settings(), positions)
    with patch("threading.Thread.start"):
        api._open(store)
    api._session._threads.clear()
    api._shown_page = "a"
    return api


def test_choice_survives_navigation_and_restart_but_never_changes_the_project(tmp_path):
    positions = tmp_path / "positions.json"
    store = book(tmp_path, "poem")
    before = {p: store.text(p) for p in store.book().pages}
    api = open_book(store, positions)
    ident = store.book().id
    assert [p["soft"] for p in api.call("book_view")["pages"]] == [4, 4, 4, 3]
    assert api.call("page_view", "a")["unpointed_offer"]
    assert not api.call("page_view", "b")["unpointed_offer"]
    api.remember("another", "a", None, True, True)
    assert not api.call("page_view", "a")["keep_unpointed"]
    assert api.remember(ident, "a", None, True, True) is None
    assert not api.call("page_view", "a", True)["review"]["places"]
    assert not api.call("looked", "a", [], None, True)["review"]["places"]
    assert [p["soft"] for p in api.call("book_view")["pages"]] == [0, 4, 1, 0]
    assert [(p["strong"], p["soft"]) for p in api.page_summaries(["a", "b", "c", "d"])] == [(0, 0), (0, 4), (0, 1), (1, 0)]
    api.remember(ident, "a", "1")
    api._stop()
    api = open_book(store, positions)
    assert api.call("page_view", "a")["keep_unpointed"]
    assert api._positions[ident]["copy_explained"]
    assert api.remember(ident, "a", None, False, False) is None
    assert len(api.call("page_view", "a")["review"]["places"]) == 4
    assert before == {p: store.text(p) for p in before}
    assert api.remember(ident, "a", None, False, True) is None
    api._stop()
    other = open_book(book(tmp_path, "another"), positions)
    assert len(other.call("page_view", "a")["review"]["places"]) == 4
    other._stop()


def test_unsaved_choice_does_not_hide_anything(tmp_path):
    store = book(tmp_path, "poem")
    api = open_book(store, tmp_path)
    assert api.remember(store.book().id, "a", None, False, True) == {"error": "positionNotSaved"}
    assert len(api.call("page_view", "a")["review"]["places"]) == 4
    api._stop()


def test_an_attached_or_detached_sign_and_a_double_keep_their_checks():
    for typed, read in [("ענן, לבן", "עָנָן, לָבָן"), ("ענן , לבן", "עָנָן , לָבָן"), ("ענן ענן לבן", "עָנָן לָבָן")]:
        text = comparison("a", typed, read)
        skip = imported.skippable_points(text)
        assert all(t.id not in skip for t in text.tokens() if t.text.startswith("ענן"))
        assert any(imported.points_only(t) for t in text.tokens() if t.text == "לבן")
    assert len(imported.skippable_points(comparison("a", TYPED))) == 4
