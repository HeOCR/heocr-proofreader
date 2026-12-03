import pytest

from heocr_proofreader.editing import apply, next_place
from heocr_proofreader.model import Choice, PageText, TextLine, Token
from heocr_proofreader.parts import PartError


def page():
    return PageText("p0001", [
        TextLine("l0", [Token("t0", "הגדול", [Choice("הגדול", ["gemini"]), Choice("הגדןל", ["heocr"])], "strong", "letters"), Token("t1", "קם")]),
        TextLine("l1", [Token("t2", "ראשון", mark="soft")], paragraph=0), TextLine("l2", [Token("t3", "ואחריו")], paragraph=1)])


def test_choose_type_confirm_and_remove():
    before = page()
    after = apply(before, {"do": "choose", "token": "t0", "choice": 1})
    assert after.lines[0].text == "הגדןל קם" and after.lines[0].tokens[0].by == "user" and after.lines[0].tokens[0].mark == ""
    assert before.lines[0].text == "הגדול קם"  # the old text is untouched: undo needs it
    assert apply(before, {"do": "type", "token": "t1", "text": "  עמד  "}).lines[0].text == "הגדול עמד"
    assert next_place(apply(before, {"do": "confirm", "token": "t0"})) == "t2"
    gone = apply(before, {"do": "remove", "token": "t1"})
    assert gone.lines[0].text == "הגדול" and len(gone.lines[0].tokens) == 2


def test_insert_kind_paragraph_and_notes():
    text = apply(page(), {"do": "insert", "after": "t1", "text": "אז"})
    text = apply(text, {"do": "insert", "line": "l0", "text": "והנה"})
    assert text.lines[0].text == "והנה הגדול קם אז"
    assert apply(text, {"do": "kind", "line": "l1", "kind": "heading"}).lines[1].kind == "heading"
    apart = apply(text, {"do": "paragraph", "line": "l1", "start": True})
    assert [x.paragraph for x in apart.lines] == [0, 1, 2]
    assert [x.paragraph for x in apply(apart, {"do": "paragraph", "line": "l1", "start": False}).lines] == [0, 0, 1]
    noted = apply(text, {"do": "note", "token": "t0", "text": "טעות דפוס?"})
    assert noted.notes[0].text == "טעות דפוס?" and noted.text == text.text
    assert apply(noted, {"do": "unnote", "note": noted.notes[0].id}).notes == []


def test_next_place_and_bad_changes():
    assert [next_place(page()), next_place(page(), "t0"), next_place(page(), "t2"), next_place(page(), None, ("soft",))] == ["t0", "t2", None, "t2"]
    for change in ({"do": "choose", "token": "t9", "choice": 0}, {"do": "choose", "token": "t0", "choice": 7}, {"do": "kind", "line": "l0", "kind": "poem"}, {"do": "correct"}):
        with pytest.raises(PartError):
            apply(page(), change)
