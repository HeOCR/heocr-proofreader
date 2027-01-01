"""Invented pages. A moved couple of words still needs a decision about order."""

import pytest

from heocr_proofreader import imported
from heocr_proofreader.model import PageText, TextLine, Token


def page(*rows):
    return PageText("p", [TextLine(str(i), [Token(f"{i}-{j}", w) for j, w in enumerate(words.split())])
                          for i, words in enumerate(rows)])


def marks(out):
    return [(t.text, t.why, t.mark) for t in out.tokens() if t.mark]


def compare(printed="ענן לבן", typed="ענן לבן", *, prefix="בערב"):
    draft = page(f"{prefix} {printed} עבר מעל עצי הגן בשקט")
    return imported.apply(draft, f"{prefix} עבר מעל עצי הגן {typed} בשקט")


def test_move_is_one_note_even_after_review_settings_change():
    out = compare("עָנָן לָבָן")
    assert out.text == "בערב עבר מעל עצי הגן ענן לבן בשקט"
    assert marks(out) == [("ענן", "transcription_moved", "soft")]
    assert marks(imported.remark(out, "show")) == marks(out)


@pytest.mark.parametrize("words", ["ענן", "ענן לבנה", "ענן לבן!", "ענן ליבן", "ענן לָבָן", "ענן לבן."])
def test_no_shortcut_for_an_omission_letter_sign_or_typed_vowel(words):
    out = compare(typed=words)
    assert any(t.why == "transcription_missing" for t in out.tokens())
    assert not any(t.why == "transcription_moved" for t in out.tokens())


def test_points_elsewhere_in_the_file_count_too():
    assert len(marks(compare("עָנָן לָבָן", prefix="בָּעֶרֶב"))) == 4


def test_refrain_is_ambiguous_even_with_one_copy_already_matched():
    assert len(marks(compare(prefix="ענן לבן בערב"))) == 4


def test_real_gap_beside_a_move_keeps_its_mark():
    out = compare("ענן לבן קטן")
    assert marks(out) == [("", "transcription_missing", "strong"), ("ענן", "transcription_moved", "soft")]
    assert next(t for t in out.tokens() if t.why == "transcription_missing").choices[1].text == "קטן"


def test_no_join_across_a_matched_word():
    draft = page("בערב ענן אחד לבן עבר מעל עצי הגן בשקט")
    out = imported.apply(draft, "בערב אחד עבר מעל עצי הגן ענן לבן בשקט")
    assert len(marks(out)) == 4
    assert not any(t.why == "transcription_moved" for t in out.tokens())


@pytest.mark.parametrize("exact, top, start, moved", [(True, .2, .55, True), (False, .2, .55, False),
                                                      (True, .4, .55, False), (True, .2, .3, False)])
def test_reversed_pieces_need_separate_measured_boxes_on_one_hebrew_row(exact, top, start, moved):
    draft = page("בערב", "ירח עלה", "לבן", "ענן", "עבר מעל עצי הגן", "בשקט", "ושוב ירד")
    left, right = draft.lines[2].tokens[0], draft.lines[3].tokens[0]
    left.box, right.box = (.2, .2, .4, .3), (start, top, .7, top + .1)
    left.exact, right.exact = exact, True
    typed = "בערב ירח עלה עבר מעל עצי הגן ענן לבן בשקט ושוב ירד"
    out = imported.apply(draft, typed)
    if moved:
        assert marks(out) == [("ענן", "transcription_moved", "soft")]
        assert [t.box for t in out.tokens() if t.text in ("ענן", "לבן")] == [right.box, left.box]
        assert marks(imported.apply(draft, typed, before=out)) == marks(out)
    else:
        assert len(marks(out)) == 4


@pytest.mark.parametrize("flip", [False, True])
def test_missing_body_line_inside_a_folio_and_a_matched_line(flip):
    draft = page("17", "הערב הגיע", "ענן לבן", "על הגן", "ירד הלילה", "לאט")
    draft.lines[0].kind = "page_number"
    if flip:
        draft.lines.reverse()
    typed = " ".join(l.text for l in draft.lines if l.id not in ("0", "2"))
    out = imported.apply(draft, typed)
    assert marks(out) == [("", "transcription_missing", "strong")] * 2
    assert next(l for l in out.lines if l.id == "2").kind == "text"


def test_folio_and_untyped_heading_still_stay_outside_body():
    draft = page("17", "שירי ערב", "ענן לבן", "על הגן", "ירד הלילה", "לאט")
    draft.lines[0].kind = "page_number"
    out = imported.apply(draft, "ענן לבן על הגן ירד הלילה לאט")
    assert out.lines[1].kind == "running_head"
    assert not marks(out)


@pytest.mark.parametrize("typed", ["ענן לבן בערב עם חשכה עבר מעל עצי הגן", "בערב עם חשכה עבר מעל עצי הגן ענן לבן"])
def test_short_phrase_at_a_page_break_keeps_both_checks(typed):
    out = imported.apply(page("בערב עם חשכה ענן לבן עבר מעל עצי הגן"), typed)
    assert [t.why for t in out.tokens() if t.mark].count("transcription_missing") == 2
    assert [t.why for t in out.tokens() if t.mark].count("transcription_extra") == 2
