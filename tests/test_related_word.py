"""Prior corrections can be offered across forms without settling another word."""

from heocr_proofreader.model import Choice, PageText, TextLine, Token
from heocr_proofreader.workflow import Session
from support import PAGES, open_madeup, parts


def seed(session, page, value):
    session.store.save_text(PageText(page, [TextLine("l0", [Token("t0", value, [Choice(value, ["heocr"])])])]))
    session.store.change_page(page, state="ready")


def test_related_word_is_local_advice_and_tracks_undo_and_reopen(tmp_path):
    session = open_madeup(tmp_path, services=False)
    source, target, other = PAGES
    try:
        seed(session, source, "תבלל")
        seed(session, target, "(וְתבלל),")
        seed(session, other, "בתבלל")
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

    reopened = Session(session.store, session.settings, parts=parts(services=False))
    try:
        assert reopened.related_word(target, "t0", revision) == suggestion
        reopened.edit(target, {"do": "type", "token": "t0", "text": suggestion})
        assert reopened.related_word(target, "t0", reopened.store.text(target).revision) is None
        assert reopened.store.text(target).text == suggestion
    finally:
        reopened.close()
