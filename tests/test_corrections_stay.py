"""What a person changed on a page stays when another reading of it arrives, or when they go on editing. Invented text."""

from dataclasses import dataclass, fields

import pytest

from heocr_proofreader import deciding, editing, model
from heocr_proofreader.model import Choice, Line, PageText, Picture, Reading, TextLine, Token, Word, worked_on
from heocr_proofreader.store import _work
from support import PAGES, canned, open_madeup

PAGE = PAGES[2]


@pytest.fixture
def typed(tmp_path):
    """A typed text lies over a page that one reader has read."""
    session = open_madeup(tmp_path, services=False, local=False)
    session.store.save_reading(PAGE, canned("heocr", PAGE))
    words = " ".join(word.text for line in canned("heocr", PAGE).lines for word in line.words)
    session.store.save_transcription(words, {PAGE: words})
    session._draft(PAGE)
    yield session
    session.close()


def _raise(text):
    return {"do": "superscript", "token": next(t for t in text.tokens() if len(t.text) > 3).id, "start": 0, "end": 1}


def _paragraph(text):
    return {"do": "paragraph", "line": text.lines[2].id, "start": text.lines[2].paragraph == text.lines[1].paragraph}


def _frame(text):
    return {"do": "frame", "lines": [text.lines[1].id, text.lines[2].id], "align": "center"}


def _kind(text):
    return {"do": "kind", "line": text.lines[1].id, "kind": "heading"}


def _said(text):
    return ([(t.text, t.sup) for t in text.tokens() if t.sup], [(line.text, line.starts) for line in text.lines if line.starts is not None],
            [(line.text, line.frame_align) for line in text.lines if line.frame], [line.text for line in text.lines if line.by == "user"])


@pytest.mark.parametrize("change", [_raise, _paragraph, _frame, _kind])
def test_a_change_that_touches_no_word_stays_in_a_typed_book_when_the_second_reader_answers(typed, change):
    before = typed.store.text(PAGE)
    assert not worked_on(before)
    typed.edit(PAGE, change(before))
    mine = _said(typed.store.text(PAGE))
    assert any(mine) and worked_on(typed.store.text(PAGE))
    typed._save(PAGE, canned("heocr-n2", PAGE))
    assert typed.store.text(PAGE).readings == ["heocr", "heocr-n2"]
    assert _said(typed.store.text(PAGE)) == mine


def test_a_field_that_nobody_named_counts_as_a_persons_work(monkeypatch):
    @dataclass
    class LaterLine(TextLine):
        mood: str = ""
    for table, value in ((model._NOT_WORK, model._NOT_WORK[TextLine]), (model._AS_MADE, LaterLine(""))):
        monkeypatch.setitem(table, LaterLine, value)
    assert not worked_on(PageText("p", [LaterLine("l")]))
    assert worked_on(PageText("p", [LaterLine("l", mood="חדש")]))


def test_every_name_in_the_list_is_a_field():
    for kind, names in model._NOT_WORK.items():
        assert names <= {one.name for one in fields(kind)}


@pytest.mark.parametrize("more", [{"notes": [model.Note("n", "לבדוק")]}, {"pictures": [Picture("p", (0, 0, 1, 1))]}, {"shaped": True},
                                  {"repeat_answers": {"a": "b"}}])
def test_a_page_with_a_note_a_picture_or_an_answer_was_worked_on(more):
    assert worked_on(PageText("p", [TextLine("l", [Token("t", "מים")])], **more))


def _page(*rows):
    return Reading("heocr", "heocr", lines=[
        Line([Word(word) for word in row.split()], box=(.1, .1 + .1 * n, .9, .15 + .1 * n), kind="page_number" if row == "7" else "text")
        for n, row in enumerate(rows)])


@pytest.fixture
def missed(tmp_path):
    """The reader missed the page's last word, which the typist has. The page's number stands below it."""
    session = open_madeup(tmp_path, services=False, local=False)
    read = _page("הסירה חזרה אל החוף בערב", "והמלחים שרו שיר ישן על", "7")
    session.store.save_reading(PAGE, read)
    words = "הסירה חזרה אל החוף בערב והמלחים שרו שיר ישן על הגשר"
    session.store.save_transcription(words, {PAGE: words})
    session._draft(PAGE)
    session.edit(PAGE, {"do": "confirm", "token": next(session.store.text(PAGE).tokens()).id})
    read.reader = "heocr-n2"
    session._save(PAGE, read)
    yield session
    session.close()


def test_a_word_that_the_reader_missed_is_not_copied_beside_the_page_number(missed):
    text = missed.store.text(PAGE)
    assert [line.text for line in text.lines] == ["הסירה חזרה אל החוף בערב", "והמלחים שרו שיר ישן על הגשר", "7"]
    ids = [token.id for token in text.tokens()]
    assert len(ids) == len(set(ids))


def test_raised_letters_go_with_the_letters_when_the_whole_line_is_edited():
    text = PageText("p", [TextLine("l", [Token("a", "ספר12", [Choice("ספר12", ["heocr"])]), Token("b", "ישן", [Choice("ישן", ["heocr"])])])])
    text = editing.apply(text, {"do": "superscript", "token": "a", "start": 3, "end": 5})
    text = editing.apply(text, {"do": "superscript", "token": "b", "start": 0, "end": 1})
    assert [t.sup for t in deciding.replace_line(text, "l", "הספרים ישן").lines[0].tokens] == [[], [[0, 1]]]
    assert [(t.text, t.sup) for t in deciding.replace_line(text, "l", "ישן").lines[0].tokens] == [("", []), ("ישן", [[0, 1]])]


def test_a_frame_made_on_another_computer_is_told_of():
    plain = PageText("p", [TextLine("l", [Token("t", "מים")])])
    framed = editing.apply(plain, {"do": "frame", "lines": ["l"], "align": "center"})
    assert _work(plain) != _work(framed)
