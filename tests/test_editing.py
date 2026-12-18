import pytest

from heocr_proofreader.editing import apply, next_place
from heocr_proofreader.model import Choice, PageText, TextLine, Token, renumber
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


def test_the_proofreaders_word_on_kinds_and_paragraphs_is_marked():
    text = apply(page(), {"do": "kind", "line": "l1", "kind": "verse"})
    assert [(x.kind, x.by) for x in text.lines] == [("text", "draft"), ("verse", "user"), ("text", "draft")]
    text = apply(text, {"do": "paragraph", "line": "l0", "start": False})  # the first line goes on from the page before
    assert text.lines[0].starts is False and [x.paragraph for x in text.lines] == [0, 0, 1]


def test_paragraphs_are_counted_from_what_the_readings_and_the_proofreader_say():
    lines = [TextLine(f"l{i}", paragraph=p) for i, p in enumerate([3, 3, 5, 5, 6])]
    renumber(lines)
    assert [x.paragraph for x in lines] == [0, 0, 1, 1, 2]
    lines[1].starts, lines[4].starts = True, False
    renumber(lines)
    renumber(lines)  # twice changes nothing
    assert [x.paragraph for x in lines] == [0, 1, 2, 2, 2]


def lines(text):
    return [x.text for x in text.lines]


def test_a_lost_line_is_put_in_above_and_below():
    before = page()
    before.lines[1].box = (.1, .5, .9, .54)
    above = apply(before, {"do": "insert_line", "line": "l1", "where": "above", "text": "שורה  שאבדה"})
    assert lines(above) == ["הגדול קם", "שורה שאבדה", "ראשון", "ואחריו"] and [x.paragraph for x in above.lines] == [0, 0, 0, 1]
    new = above.lines[1]
    assert new.box == pytest.approx((.1, .46, .9, .5)) and all(t.by == "user" and not t.mark for t in new.tokens) and above.shaped
    assert new.tokens[0].box[2] == pytest.approx(.9) and new.tokens[1].box[0] == pytest.approx(.1)  # from right to left
    assert lines(apply(before, {"do": "insert_line", "line": "l2", "where": "below", "text": "סוף"}))[-1] == "סוף"
    first = apply(before, {"do": "insert_line", "line": "l2", "where": "above", "text": "פתח"})  # the paragraph begins with it
    assert [x.paragraph for x in first.lines] == [0, 0, 1, 1]
    assert lines(before) == ["הגדול קם", "ראשון", "ואחריו"] and not before.shaped


def test_an_inserted_line_is_what_its_neighbour_is():
    text = PageText("p", [TextLine("h", [Token("a", "פרק")], "heading"), TextLine("v", [Token("b", "שיר")], "verse", paragraph=1),
                          TextLine("f", [Token("c", "1 ראו")], "footnote", paragraph=2, note="1")])
    below = apply(text, {"do": "insert_line", "line": "h", "where": "below", "text": "בית"})
    assert [(x.kind, x.paragraph) for x in below.lines] == [("heading", 0), ("verse", 1), ("verse", 1), ("footnote", 2)]
    note = apply(text, {"do": "insert_line", "line": "f", "where": "below", "text": "שם"}).lines[-1]
    assert (note.kind, note.note, note.paragraph) == ("footnote", None, 2)
    alone = apply(PageText("p"), {"do": "insert_line", "line": None, "where": "below", "text": "שורה ראשונה"})
    assert lines(alone) == ["שורה ראשונה"] and alone.lines[0].kind == "text"


def test_lines_are_split_and_joined():
    cut = apply(page(), {"do": "split_line", "line": "l0", "after": "t0"})
    assert lines(cut) == ["הגדול", "קם", "ראשון", "ואחריו"] and [x.paragraph for x in cut.lines] == [0, 0, 0, 1]
    assert cut.lines[0].tokens[0].mark == "strong"  # what had to be checked still has to be
    whole = apply(cut, {"do": "join_line", "line": "l0"})
    assert lines(whole) == lines(page()) and [x.paragraph for x in whole.lines] == [0, 0, 1]
    text = apply(page(), {"do": "insert_line", "line": "l2", "where": "below", "text": "עוד"})
    assert [x.paragraph for x in apply(text, {"do": "join_line", "line": "l1"}).lines] == [0, 0, 0]
    for change in ({"do": "join_line", "line": "l2"}, {"do": "split_line", "line": "l0", "after": "t1"}, {"do": "split_line", "line": "l0", "after": "t3"},
                   {"do": "insert_line", "line": "l0", "where": "above", "text": "  "}, {"do": "insert_line", "line": "l0", "where": "here", "text": "א"}):
        with pytest.raises(PartError):
            apply(page(), change)


def test_superscript_marks_toggles_and_clears_with_the_letters():
    text = apply(page(), {"do": "superscript", "token": "t0", "start": 3, "end": 5})
    assert text.lines[0].tokens[0].sup == [[3, 5]]
    text = apply(text, {"do": "superscript", "token": "t0", "start": 0, "end": 1})
    assert text.lines[0].tokens[0].sup == [[0, 1], [3, 5]]
    text = apply(text, {"do": "superscript", "token": "t0", "start": 1, "end": 3})  # joins the two runs
    assert text.lines[0].tokens[0].sup == [[0, 5]]
    text = apply(text, {"do": "superscript", "token": "t0", "start": 2, "end": 4})  # all marked: take it off
    assert text.lines[0].tokens[0].sup == [[0, 2], [4, 5]]
    assert apply(text, {"do": "type", "token": "t0", "text": "הגדול"}).lines[0].tokens[0].sup == [[0, 2], [4, 5]]
    assert apply(text, {"do": "type", "token": "t0", "text": "הגדולה"}).lines[0].tokens[0].sup == []
    for bad in ({"start": 0, "end": 9}, {"start": 2, "end": 2}, {"start": -1, "end": 1}, {"start": "0", "end": 1}, {"start": True, "end": 2}):
        with pytest.raises(PartError):
            apply(page(), {"do": "superscript", "token": "t0", **bad})
