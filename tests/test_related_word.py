"""Prior corrections can be offered across forms without settling another word."""

from types import SimpleNamespace

from heocr_proofreader.model import Choice, Page, PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import parts


def open_book(folder):
    # Both sessions use the saved drafts. A background read would change their revisions.
    quiet = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    return Session(Store(folder), Settings(), parts=quiet)


def test_related_word_is_local_advice_and_tracks_undo_and_reopen(tmp_path):
    store = Store.create(tmp_path, "ספר לדוגמה")
    source, target, other = "p1", "p2", "p3"
    store.change_book(pages=[source, target, other])
    for page, value in ((source, "תבלל"), (target, "(וְתבלל),"), (other, "בתבלל")):
        store.save_page(Page(page, state="ready"))
        word = Token("t0", value, [Choice(value, ["heocr"])])
        store.save_text(PageText(page, [TextLine("l0", [word])]))

    session = open_book(store.folder)
    try:
        revision = session.store.text(target).revision
        assert session.related_word(target, "t0", revision) is None
        session.edit(source, {"do": "type", "token": "t0", "text": "תַּבְלִיל"})
        suggestion = "(וְתַּבְלִיל),"
        assert session.related_word(target, "t0", revision) == suggestion
        assert session.store.text(target).text == "(וְתבלל),"
        assert session.related_word(target, "t0", revision - 1) is None

        session.edit(other, {"do": "type", "token": "t0", "text": "בְּתַבְלֵל"})
        assert session.related_word(target, "t0", revision) is None  # conflicting corrections
        session.edit(other, {"do": "undo"})
        assert session.related_word(target, "t0", revision) == suggestion
    finally:
        session.close()

    reopened = open_book(store.folder)
    try:
        assert reopened.related_word(target, "t0", revision) == suggestion
        reopened.edit(target, {"do": "type", "token": "t0", "text": suggestion})
        assert reopened.related_word(target, "t0", reopened.store.text(target).revision) is None
        assert reopened.store.text(target).text == suggestion
    finally:
        reopened.close()
