"""Fix every identical word at once, whole-line paste with points, deleting a stray letter or line, and the page's counts.
Invented text only."""

import unicodedata

import pytest

from heocr_proofreader.deciding import replace_line
from heocr_proofreader.editing import apply, page_stats, read_page, same_words
from heocr_proofreader.model import Choice, PageText, TextLine, Token
from heocr_proofreader.parts import PartError

POINTED = "בְּרֵאשִׁית"  # one word, points included


def word(id, text, mark="", alt=None, box=None):
    return Token(id, text, [Choice(text, ["heocr"])] + ([Choice(alt, ["gemini"])] if alt else []), mark, "letters" if mark else "", box)


def page():
    return PageText("p1", [
        TextLine("l1", [word("a1", "החתול", "strong", "החתיל"), word("a2", "ישן"), word("a3", "החתול")]),
        TextLine("l2", [word("b1", "החתול", "soft"), word("b2", "החתל"), word("b3", "ו"), word("b4", "קם")]),
        TextLine("l3", [word("c1", POINTED), word("c2", "בראשית")]),
    ])


def test_one_correction_fixes_every_identical_place_on_the_page():
    before = page()
    assert same_words(before, "a1") == ["a3", "b1"]
    after = apply(before, {"do": "type_all", "token": "a1", "text": "החתלתול"})
    assert [t.text for t in after.tokens()][:5] == ["החתלתול", "ישן", "החתלתול", "החתלתול", "החתל"]
    assert all(t.by == "user" and not t.mark for t in after.tokens() if t.text == "החתלתול")
    assert before.lines[0].tokens[0].text == "החתול"  # a copy: undo keeps the page before


def test_fix_all_matches_six_spellings_and_keeps_surrounding_punctuation_and_rows():
    before = page()
    before.lines[2].tokens = [word("c1", "עָנָן,"), word("c2", "ענן!"), word("c3", "עֲנָן"), word("c4", "עננים")]
    before.lines.append(TextLine("l4", [word("c5", "(ענן)"), word("c6", "ענן"), word("c7", "ענן.")]))
    assert same_words(before, "c1") == ["c2", "c3", "c5", "c6", "c7"]
    after = apply(before, {"do": "type_all", "token": "c1", "text": "עָנָן,"})
    assert [line.id for line in after.lines] == [line.id for line in before.lines]
    assert after.lines[2].text == "עָנָן, עָנָן! עָנָן עננים"
    assert after.lines[3].text == "(עָנָן) עָנָן עָנָן."


def test_find_replace_one_or_all_whole_words_in_a_slot():
    before = PageText("p", [TextLine("l", [word("t", "עָנָן, ענן וענן עננים")])])
    once = apply(before, {"do": "replace_word", "query": "ענן", "text": "שמש", "token": "t", "occurrence": 1})
    assert once.text == "עָנָן, שמש וענן עננים"
    all_words = apply(before, {"do": "replace_word", "query": "ענן", "text": "שמש"})
    assert all_words.text == "שמש, שמש וענן עננים"


def test_page_note_can_be_edited_and_deleted_by_id():
    before = apply(page(), {"do": "note", "text": "First draft of the note"})
    note = before.notes[0]
    updated = apply(before, {"do": "edit_note", "note": note.id, "text": "Edited note"})
    assert (updated.notes[0].id, updated.notes[0].token, updated.notes[0].text) == (note.id, None, "Edited note")
    assert updated.text == before.text
    assert apply(updated, {"do": "unnote", "note": note.id}).notes == []


def test_fix_all_needs_text_and_a_real_place():
    with pytest.raises(PartError):
        apply(page(), {"do": "type_all", "token": "a1", "text": "  "})
    with pytest.raises(PartError):
        apply(page(), {"do": "type_all", "token": "zz", "text": "מילה"})


def test_a_stray_letter_goes_and_a_letter_inside_a_word_goes():
    alone = apply(page(), {"do": "delete", "token": "b3"})
    assert alone.lines[1].text == "החתול החתל קם" and alone.lines[1].tokens[2].settled_by == "deleted"
    assert page_stats(alone)["unflagged"] == 1
    inside = apply(page(), {"do": "type", "token": "b2", "text": "החל"})
    assert inside.lines[1].text == "החתול החל ו קם"


def test_a_stray_line_is_deleted_and_counted():
    gone = apply(page(), {"do": "delete_line", "line": "l2"})
    assert gone.lines[1].text == "" and all(t.by == "user" and t.settled_by == "deleted" for t in gone.lines[1].tokens)
    assert gone.text.splitlines()[1] == ""
    stats = page_stats(gone)
    assert stats["flagged"] == 2 and stats["fixed"] == 1 and stats["unflagged"] == 3


def test_a_pasted_pointed_line_keeps_its_points_exactly():
    pasted = "‏" + unicodedata.normalize("NFD", "וְהָאָרֶץ הָיְתָה") + "‎  תֹהוּ\n"
    replaced = replace_line(page(), "l3", pasted)
    words = [t.text for t in replaced.lines[2].tokens if t.text]
    assert words == [unicodedata.normalize("NFD", "וְהָאָרֶץ"), unicodedata.normalize("NFD", "הָיְתָה"), "תֹהוּ"]
    assert not any(c in "".join(words) for c in "‎‏")


def test_a_word_changed_in_its_place_keeps_its_place_on_the_scan():
    text = page()
    text.lines[2].tokens[0].box = (.1, .1, .2, .2)
    replaced = replace_line(text, "l3", "בָּרָא בראשית")
    first = replaced.lines[2].tokens[0]
    assert (first.id, first.text, first.box) == ("c1", "בָּרָא", (.1, .1, .2, .2))
    shorter = replace_line(page(), "l2", "החתול קם")
    assert shorter.lines[1].text == "החתול קם"
    assert [t.settled_by for t in shorter.lines[1].tokens if not t.text] == ["deleted", "deleted"]  # hidden, still counted


def test_page_counts_flagged_fixed_kept_left_and_unflagged():
    text = page()
    text = apply(text, {"do": "choose", "token": "a1", "choice": 1})  # flagged, fixed
    text = apply(text, {"do": "type", "token": "b2", "text": "החתלה"})  # not flagged, fixed
    text = apply(text, {"do": "insert", "after": "b4", "text": "מיד"})  # added
    assert page_stats(text) == {"flagged": 2, "fixed": 1, "kept": 0, "left": 1, "unflagged": 2}
    text = apply(text, {"do": "confirm", "token": "b1"})
    assert page_stats(text) == {"flagged": 2, "fixed": 1, "kept": 1, "left": 0, "unflagged": 2}


def test_finishing_a_page_counts_what_is_still_marked_as_kept():
    done = read_page(page())
    assert page_stats(done) == {"flagged": 2, "fixed": 0, "kept": 2, "left": 0, "unflagged": 0}


def test_a_line_nobody_read_typed_in_counts_as_one_fixed_place():
    text = PageText("p1", [TextLine("u", [Token("u1", "", mark="strong", why="unread_line")])])
    typed = apply(text, {"do": "line", "line": "u", "text": "שורה שלמה כאן"})
    assert typed.lines[0].text == "שורה שלמה כאן" and typed.lines[0].tokens[0].id == "u1"
    assert page_stats(typed) == {"flagged": 1, "fixed": 1, "kept": 0, "left": 0, "unflagged": 0}


def test_a_line_replaced_where_a_word_was_flagged_counts_that_place_fixed():
    replaced = replace_line(page(), "l1", "החתיל ישן החתול")
    stats = page_stats(replaced)
    assert stats["fixed"] == 1 and stats["left"] == 1 and stats["unflagged"] == 0


def test_a_line_rewritten_whole_counts_each_replaced_word_once():
    replaced = replace_line(page(), "l2", "שורה אחרת לגמרי מן הקצה")  # four words read, five written
    stats = page_stats(replaced)
    assert (stats["flagged"], stats["fixed"], stats["left"], stats["unflagged"]) == (2, 1, 1, 3)  # one flagged word is on line 1
    longer = replace_line(page(), "l3", POINTED + " בראשית ברא")  # one word added at the end
    assert page_stats(longer)["unflagged"] == 1


def test_fix_all_handles_compounds_end_of_verse_and_literal_dash():
    values = ["אור", "היכל־אוֹר", "אור׃", "אוֹר-כחול", "אורות", "–", "־", "-"]
    original = PageText("p", [TextLine("l", [word(str(i), s) for i, s in enumerate(values)])])
    after = apply(original, {"do": "type_all", "token": "0", "text": "אוֹר"})
    assert [t.text for t in after.tokens()] == ["אוֹר", "היכל־אוֹר", "אוֹר׃", "אוֹר-כחול", *values[4:]]
    assert same_words(original, "6") == ["1"]
    signs = apply(original, {"do": "type_all", "token": "6", "text": "—"})
    assert [t.text for t in signs.tokens()] == ["אור", "היכל—אוֹר", *values[2:6], "—", "-"]


def test_phrase_replacement_keeps_attached_punctuation_and_footnote_layout():
    before = PageText("p", [
        TextLine("a", [word("1", "(לֵיל"), word("2", "גשם),"), word("3", "ליל")]),
        TextLine("b", [word("4", "גשם"), word("5", "ליל גֶּשֶׁם!")], kind="footnote", paragraph=2),
    ])
    after = apply(before, {"do": "replace_word", "query": "ליל גשם", "text": "טַל"})
    assert [line.text for line in after.lines] == ["(טַל), ליל", "גשם טַל!"]
    assert after.lines[0].tokens[1].settled_by == "deleted"
    assert [(line.id, line.kind, line.paragraph) for line in after.lines] == [
        (line.id, line.kind, line.paragraph) for line in before.lines]
    assert before.lines[0].text == "(לֵיל גשם), ליל"


def test_compound_selected_as_a_whole_keeps_its_exact_sign():
    values = ["גַּן־אור", "גן־אוֹר!", "גן-אור", "גן–אור"]
    original = PageText("p", [TextLine("l", [word(str(i), s) for i, s in enumerate(values)])])
    assert same_words(original, "0") == ["1"]
    fixed = apply(original, {"do": "type_all", "token": "0", "text": "גַּן־אוֹר"})
    assert [t.text for t in fixed.tokens()] == ["גַּן־אוֹר", "גַּן־אוֹר!", "גן-אור", "גן–אור"]
