"""Several words in a row that only the typed file has, or only the scan, are one difference with one answer. Invented words only."""

import io
import zipfile

import pytest

from heocr_proofreader import editing, imported, typed_word
from heocr_proofreader.deciding import merge_current
from heocr_proofreader.parts import PartError
from support import all_read, open_madeup, wait_for
from test_imported import page
from typed_fixture import parts_of, typed_file

ROWS = ("בוקר טוב לכל הדייגים", "שעל החוף הצפוני", "והרוח שקטה מאוד אתמול")
ABOVE, BELOW = ("פתח דבר קצר", "מאת סופר שלא היה"), ("כך נגמר הסיפור", "ואין לו המשך")  # so that no line of it is taken for a running head
FULL = (*ABOVE, *ROWS, *BELOW)
WHOLE = " ".join(FULL)
SHORT = " ".join((*ABOVE, "בוקר טוב לכל אתמול", *BELOW))  # seven words of three lines were not typed


def read_in(text, run):
    return [token.choices[1].text for token in text.tokens() if token.id in run]


def answer(text, run, side):
    places = {token.id: token for token in text.tokens()}
    return editing.apply(text, {"do": "choose_run", "tokens": run, "texts": [places[i].choices[side].text for i in run]})


def typed_now(text):
    return " ".join(token.text for token in text.tokens() if token.text)


def test_words_in_a_row_that_were_not_typed_are_one_place_over_the_ends_of_lines():
    text = imported.apply(page(*FULL), SHORT)
    run, = imported.runs(text)
    assert read_in(text, run) == "הדייגים שעל החוף הצפוני והרוח שקטה מאוד".split()
    assert editing.review_counts(text) == {"strong": 1, "soft": 0}
    assert imported.strong_places(text) == 1
    assert editing.page_stats(text)["left"] == 1
    assert editing.page_review(text)["unseen"] == 1
    assert editing.next_place(text) == run[0] and editing.next_place(text, run[0]) is None
    assert typed_now(answer(text, run, 1)) == WHOLE
    assert typed_now(answer(text, run, 0)) == SHORT
    assert typed_now(text) == SHORT  # the argument is not changed


def test_words_in_a_row_that_were_not_read_are_one_place_too():
    text = imported.apply(page("בוקר טוב", "לכל הדייגים"), "בוקר טוב ושקט ונעים מאוד לכל הדייגים")
    run, = imported.runs(text)
    assert len(run) == 3 and editing.review_counts(text)["strong"] == 1
    out = answer(text, run, 1)
    assert typed_now(out) == "בוקר טוב לכל הדייגים"
    assert editing.review_counts(out) == {"strong": 0, "soft": 0}
    assert imported.runs(out) == [run]  # answered as one, and shown as one
    assert editing.page_stats(out)["fixed"] == 1 and editing.page_stats(out)["left"] == 0


def test_one_word_and_words_apart_stay_as_they_were():
    text = imported.apply(page("אחד שניים שלושה ארבעה חמישה שישה"), "אחד שלושה ארבעה שישה")
    assert imported.runs(text) == []
    assert editing.review_counts(text)["strong"] == 2


def test_missing_words_and_words_too_many_side_by_side_are_two_runs():
    text = imported.apply(page("אחד שניים שלושה ארבעה חמישה שישה"), "אחד ארבעה חמישה שבעים שמונים שישה")
    missing, extra = imported.runs(text)
    assert read_in(text, missing) == ["שניים", "שלושה"] and read_in(text, extra) == ["", ""]
    assert editing.review_counts(text)["strong"] == 2


@pytest.mark.parametrize("small", ["hide", "after", "show"])
def test_a_dash_between_the_words_goes_with_them(small):
    text = imported.apply(page("בוקר טוב לכם – אורחים יקרים – ושלום"), "בוקר ושלום", small=small)
    run, = imported.runs(text)
    assert read_in(text, run) == ["טוב", "לכם", "–", "אורחים", "יקרים"]  # the dash after them is a place of its own
    assert typed_now(answer(text, run, 1)).startswith("בוקר טוב לכם – אורחים יקרים")
    assert editing.review_counts(text)["strong"] == 1 + (small == "show")


def test_a_single_word_of_it_can_be_answered_and_the_rest_stays_together():
    text = imported.apply(page(*FULL), SHORT)
    run, = imported.runs(text)
    text = editing.apply(text, {"do": "choose", "token": run[0], "choice": 1})
    assert imported.runs(text) == [run[1:]] and editing.review_counts(text)["strong"] == 1
    text = editing.apply(text, {"do": "type", "token": run[3], "text": "הדרומי"})
    assert imported.runs(text) == [run[1:3], run[4:]] and editing.review_counts(text)["strong"] == 2
    out = answer(text, run[1:3], 1)
    assert imported.runs(out) == [run[:3], run[4:]]
    assert "בוקר טוב לכל הדייגים שעל החוף הדרומי אתמול" in typed_now(out)  # a word a person typed is not touched


def test_an_answer_to_a_run_that_is_another_one_now_changes_nothing():
    text = imported.apply(page(*FULL), SHORT)
    run, = imported.runs(text)
    read = read_in(text, run)
    for ids, texts in ((run[:-1], read[:-1]), (run, [*read[:-1], "מחר"]), (run, ["", *read[1:]]), (run, read[:-1]), ([], [])):
        with pytest.raises(PartError, match="stale_choice"):
            editing.apply(text, {"do": "choose_run", "tokens": ids, "texts": texts})
    with pytest.raises(PartError, match="bad_change"):
        editing.apply(text, {"do": "choose_run", "tokens": run, "texts": None})


def again(text, *rows):
    return imported.apply(merge_current(page(*rows), imported.held(text)), SHORT, before=text)


def test_reading_the_page_again_keeps_an_answered_run_and_an_open_one():
    text = imported.apply(page(*FULL), SHORT)
    run, = imported.runs(text)
    assert imported.runs(again(text, *FULL)) == [run]
    for side, words in ((1, WHOLE), (0, SHORT)):
        out = again(answer(text, run, side), *FULL)
        assert typed_now(out) == words
        assert imported.runs(out) == [run] and editing.review_counts(out) == {"strong": 0, "soft": 0}
    # One of its words is read otherwise now. What was added from the scan stays, the file's side is asked about that word again.
    other = [row.replace("הצפוני", "המזרחי") for row in FULL]
    assert typed_now(again(answer(text, run, 1), *other)) == WHOLE
    out = again(answer(text, run, 0), *other)
    assert typed_now(out) == SHORT and editing.review_counts(out)["strong"] == 1


LEFT_OUT = " ודגל ירוק בראש תרנה."


def shorter_file():
    """The invented typed file, with the end of a sentence left out."""
    parts = parts_of(typed_file())
    body = parts["word/document.xml"].decode("utf-8")
    assert body.count(LEFT_OUT) == 1
    parts["word/document.xml"] = body.replace(LEFT_OUT, "").encode("utf-8")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return out.getvalue()


def test_one_answer_is_one_step_back_and_reaches_the_corrected_word_file(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        data = shorter_file()
        typed = typed_word.read(data)
        report = session.import_transcription(typed.text, typed=typed, typed_file=data)
        at, view = next((at, view) for at in session.store.book().pages if (view := session.page_view(at))["runs"])
        ids, = view["runs"]
        texts = [token["choices"][1]["text"] for line in view["text"]["lines"] for token in line["tokens"] if token["id"] in ids]
        assert texts == LEFT_OUT.split()
        row = lambda: next(page for page in session.book_view()["pages"] if page["id"] == at)
        before = row()["strong"]
        assert before == len(view["review_groups"]["strong"])
        assert report["suspects"] == sum(page["strong"] for page in session.book_view()["pages"])
        after = session.edit(at, {"do": "choose_run", "tokens": ids, "texts": texts})
        assert row()["strong"] == before - 1 and after["runs"] == [ids]
        undone = session.edit(at, {"do": "undo"})
        assert row()["strong"] == before and undone["runs"] == [ids] and not undone["undo"]
        session.edit(at, {"do": "redo"})
        assert row()["strong"] == before - 1
        target = tmp_path / "מתוקן.docx"
        session.export_typed(target, None)
    finally:
        session.close()
    assert LEFT_OUT.strip() in typed_word.read(target.read_bytes()).text
