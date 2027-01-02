"""A word corrected in Word after it was settled in the app is never lost when the newer file is loaded. Invented words only."""

import io
import zipfile

import pytest

from heocr_proofreader import editing, imported, typed_word
from support import all_read, open_madeup, wait_for
from test_imported import page
from typed_fixture import parts_of, typed_file

ROWS = ("פתח דבר קצר", "מאת סופר שלא היה", "הספינה הקטנה עגנה בנמל", "הרוח נשבה מן הים", "כך נגמר הסיפור", "ואין לו המשך")
PRINT = " ".join(ROWS)


def words(text):
    return " ".join(token.text for token in text.tokens() if token.text)


def place(text, word, side=0):
    """The place where ``word`` was typed (side 0) or read (side 1)."""
    return next(token for token in text.tokens() if len(token.choices) > side and token.choices[side].text == word)


def settle(text, word, answer, side=0):
    return editing.apply(text, {"do": "choose", "token": place(text, word, side).id, "choice_text": answer})


def laid(typed):
    return imported.apply(page(*ROWS), typed)


def again(text, typed):
    return imported.apply(text, typed)  # what a new draft does with words a person settled: they come to it as they are


def changed(text):
    return [token for token in text.tokens() if token.why == imported.CHANGED and token.by != "user"]


TYPED = PRINT.replace("הספינה", "הספינר").replace("נשבה", "נשמה")


def test_a_word_kept_here_and_then_corrected_in_the_file_is_open_again_with_both():
    text = settle(laid(TYPED), "הספינר", "הספינר")
    newer = again(text, TYPED.replace("הספינר", "הספינה"))
    token, = changed(newer)
    assert token.by == "draft" and token.mark == "strong" and token.text == "הספינה"  # until someone chooses, as the file says
    assert [(choice.text, choice.readers) for choice in token.choices] == [("הספינה", ["transcript"]), ("הספינר", ["settled"])]
    assert words(editing.apply(newer, {"do": "choose", "token": token.id, "choice_text": "הספינר"})).count("הספינר") == 1
    done = editing.apply(newer, {"do": "choose", "token": token.id, "choice_text": "הספינה"})
    assert not changed(again(done, TYPED.replace("הספינר", "הספינה")))  # the same file once more asks nothing
    assert done.repeat_answers == text.repeat_answers  # and the answer goes for no other place


def test_a_word_settled_by_the_scan_and_corrected_otherwise_in_the_file_shows_all_three():
    text = settle(laid(TYPED), "הספינר", "הספינה")
    token, = changed(again(text, TYPED.replace("הספינר", "הסירה")))
    assert token.text == "הסירה"
    assert [(choice.text, choice.readers) for choice in token.choices] == [("הסירה", ["transcript"]), ("הספינה", ["settled", "heocr"])]


@pytest.mark.parametrize("newer", [TYPED, TYPED.replace("הספינר", "הספינה"), TYPED.replace("נשמה", "נשבה")])
def test_what_was_settled_stays_when_the_file_has_the_old_word_or_the_same_correction(newer):
    text = settle(laid(TYPED), "הספינר", "הספינה")
    after = again(text, newer)
    assert not changed(after)
    token = place(after, "הספינה" if "הספינר" not in newer else "הספינר")
    assert (token.text, token.by) == ("הספינה", "user")
    assert words(after) == newer.replace("הספינר", "הספינה")


def test_words_added_and_taken_out_in_the_file():
    short = PRINT.replace(" הקטנה", "").replace("מן הים", "מאוד מן הים")
    first = laid(short)
    kept = settle(settle(first, "הקטנה", "", side=1), "מאוד", "מאוד")  # both left as typed
    newer = again(kept, PRINT)  # and then both put right in the file
    assert [(t.text, [c.text for c in t.choices][:2]) for t in changed(newer)] == [("הקטנה", ["הקטנה", ""]), ("", ["", "מאוד"])]
    assert words(newer) == PRINT
    by_scan = settle(settle(first, "הקטנה", "הקטנה", side=1), "מאוד", "")
    for file in (short, PRINT):
        after = again(by_scan, file)
        assert not changed(after) and words(after) == PRINT


def test_no_word_of_a_newer_file_disappears_beside_a_word_that_only_the_person_wrote():
    text = laid(PRINT)
    text = editing.apply(text, {"do": "insert", "after": place(text, "הקטנה").id, "text": "והלבנה"})
    newer = again(text, PRINT.replace("הקטנה", "הקטנה והישנה"))
    assert "והלבנה" in words(newer) and "והישנה" in words(newer)
    assert next(t for t in newer.tokens() if t.text == "והישנה").mark == "strong"


def test_signs_and_niqqud_count_as_corrections_too():
    text = settle(laid(TYPED), "הספינר", "הספינר")
    token, = changed(again(text, TYPED.replace("הספינר", "הספינר,")))
    assert token.text == "הספינר,"


def test_the_place_stays_open_when_the_page_is_read_again():
    newer = again(settle(laid(TYPED), "הספינר", "הספינר"), TYPED.replace("הספינר", "הספינה"))
    reread = imported.apply(page(*ROWS), TYPED.replace("הספינר", "הספינה"), before=newer)
    assert [[c.text for c in t.choices] for t in changed(reread)] == [["הספינה", "הספינר"]]
    answered = editing.apply(newer, {"do": "choose", "token": changed(newer)[0].id, "choice_text": "הספינר"})
    reread = imported.apply(page(*ROWS), TYPED.replace("הספינר", "הספינה"), before=answered)
    assert "הספינר" in words(reread)


# -- the whole way: the files -----------------------------------------------------------------------------------------------

def file_with(**changes):
    data, out = typed_file(), io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in parts_of(data).items():
            text = content.decode("utf-8")
            if name == "word/document.xml":
                for old, new in changes.values():
                    assert old in text
                    text = text.replace(old, new)
            archive.writestr(name, text.encode("utf-8"))
    return out.getvalue()


def load(session, data):
    typed = typed_word.read(data)
    return session.import_transcription(typed.text, typed=typed, typed_file=data)


@pytest.fixture
def session(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2))
    load(session, file_with())
    yield session
    session.close()


def test_the_corrected_copy_keeps_what_was_corrected_in_word(session, tmp_path):
    page = session.store.book().pages[0]
    session.show(page)
    session.edit(page, {"do": "confirm", "token": place(session.store.text(page), "ספינח").id})
    newer = file_with(ship=(">נח<", ">נה<"))
    report = load(session, newer)
    assert report["changed"] == 1
    target = tmp_path / "copy.docx"
    session.export_typed(target, None)
    assert typed_word.read(target.read_bytes()).text == typed_word.read(newer).text
    session.edit(page, {"do": "choose", "token": changed(session.store.text(page))[0].id, "choice_text": "ספינח"})
    session.export_typed(target, None)
    assert "ספינח" in typed_word.read(target.read_bytes()).text  # only when the person says so


def test_a_finished_page_opens_again_only_when_its_words_changed_in_the_file(session):
    first, second = session.store.book().pages[:2]
    for page in (first, second):
        session.show(page)
        for token in [t for t in session.store.text(page).tokens() if t.mark]:
            session.edit(page, {"do": "confirm", "token": token.id})
        session.done(page)
    load(session, file_with())
    assert [session.store.page(p).state for p in (first, second)] == ["done", "done"]
    load(session, file_with(ship=(">נח<", ">נה<")))
    assert [session.store.page(p).state for p in (first, second)] == ["open", "done"]
    assert [t.text for t in changed(session.store.text(first))] == ["ספינה"]


def test_a_finished_page_stays_finished_when_the_file_was_corrected_as_the_page_was(session):
    page = session.store.book().pages[0]
    session.show(page)
    for token in [t for t in session.store.text(page).tokens() if t.mark]:
        side = {"ספינח": "ספינה"}.get(token.text)
        session.edit(page, {"do": "type", "token": token.id, "text": side} if side else {"do": "confirm", "token": token.id})
    session.done(page)
    load(session, file_with(ship=(">נח<", ">נה<")))
    assert session.store.page(page).state == "done"


def test_corrections_on_an_image_that_was_not_read_stay():
    from heocr_proofreader.model import PageText

    text = imported.apply(PageText("p1"), "שורה אחת קצרה\nועוד אחת ארוכה")
    text = editing.apply(text, {"do": "type", "token": next(t for t in text.tokens() if t.text == "קצרה").id, "text": "קצרצרה"})
    newer = imported.unread_again(text, "שורה אחת קצרה\nועוד אחת ארוכה מאוד")
    assert words(newer) == "שורה אחת קצרצרה ועוד אחת ארוכה מאוד"
    assert not changed(newer)
    assert [t.text for t in changed(imported.unread_again(text, "שורה אחת קטנה\nועוד אחת ארוכה"))] == ["קטנה"]
