"""A typed Word file laid over the scan comes back with the reviewer's corrections and nothing else changed (tests/typed_fixture.py)."""

import csv
import io
import random

from heocr_proofreader import typed_word
from heocr_proofreader.imported import SKIP_KINDS
from support import all_read, open_madeup, wait_for
from typed_fixture import parts_of, typed_file


def test_the_text_has_the_body_in_order_and_every_letter_its_place():
    typed = typed_word.read(typed_file())
    assert typed.text.startswith("פרק ראשון: הספינה\n\nבבוקר יום")
    assert "ספינח קטנה" in typed.text  # one word across two runs
    assert "שֶׁלֹּא נִקְרָא עַד סוֹפוֹ" in typed.text and "שִׁיר הַמַּלָּח" in typed.text  # the table's cells, in order; niqqud as typed
    assert typed.text.index("מַנְעוּר") < typed.text.index("וְהָרוּחַ") < typed.text.index("אֲנִי")
    note, = typed.notes
    assert note.text == " במפות הישנוח הוא נקרא בפשטות ״האי״."
    assert typed.text[:note.at].endswith("שאין לו שם")  # referred to just after the word that carries the mark
    word = typed.text.index("ספינח")
    assert typed.places[word + 3][1] == typed.places[word][1] + 1  # "נח" is the next <w:t>
    assert all(place is None for letter, place in zip(typed.text, typed.places) if letter == "\n")


def test_letters_change_in_their_own_runs_and_every_other_byte_is_kept():
    data = typed_file()
    typed = typed_word.read(data)
    at = typed.text.index("ספינח")
    edits = typed_word.word_edits(typed.places[at:at + 5], "ספינח", "ספינה")
    after = parts_of(typed_word.patched(data, edits))
    before = parts_of(data)
    assert {name for name in before if before[name] != after[name]} == {"word/document.xml"}
    old, new = before["word/document.xml"].decode("utf-8"), after["word/document.xml"].decode("utf-8")
    bold = '<w:b/><w:bCs/><w:rtl/></w:rPr><w:t xml:space="preserve">'
    assert new == old.replace(bold + "נח<", bold + "נה<")  # the letter stays bold, the run stays a run
    assert list(after) == list(before)  # the file's parts in their order


def test_review_gives_the_typed_file_back_corrected_with_a_list_of_the_changes(tmp_path):
    data = typed_file()
    session = open_madeup(tmp_path, services=False)
    try:
        review(session, data)
        assert session.store.typed_file() == data
        target, changes = tmp_path / "מתוקן.docx", tmp_path / "שינויים.csv"
        result = session.export_typed(target, changes, "csv")
    finally:
        session.close()
    before, after = parts_of(data), parts_of(target.read_bytes())
    assert list(after) == list(before)
    assert {name for name in before if before[name] != after[name]} == {"word/document.xml", "word/footnotes.xml"}
    old, new = before["word/document.xml"].decode("utf-8"), after["word/document.xml"].decode("utf-8")
    expected = (old.replace(">נח<", ">נה<").replace("הכיר מאוד את", "הכיר את").replace("והפנס דולק", "והפנס עוד דולק")
                .replace("מַנְעוּר", "מַנְעוּל"))
    assert new == expected
    note_old, note_new = (part["word/footnotes.xml"].decode("utf-8") for part in (before, after))
    assert note_new == note_old.replace("הישנוח", "הישנות")
    again = typed_word.read(target.read_bytes())
    assert "ספינה קטנה" in again.text and "שִׁיר הַמַּלָּח" in again.text and "בְּלִי מַנְעוּל" in again.text
    assert again.notes[0].text == " במפות הישנות הוא נקרא בפשטות ״האי״."
    rows = list(csv.reader(io.StringIO(changes.read_bytes().decode("utf-8-sig"))))
    assert rows[0] == ["עמוד", "שורה", "בקובץ המוקלד", "אחרי ההגהה", "הוכרע"]
    changed = {(row[2], row[3]) for row in rows[1:]}
    assert changed == {("ספינח", "ספינה"), ("מאוד", ""), ("", "עוד"), ("הישנוח", "הישנות"), ("מַנְעוּר", "מַנְעוּל")}
    assert result["rows"] == 5 and all(row[4] == "המגיה" for row in rows[1:])


def review(session, data):
    """Lay the invented file over the made-up book and fix its five slips, as a reviewer would."""
    session.read_all()
    wait_for(lambda: all_read(session, 2))
    typed = typed_word.read(data)
    session.import_transcription(typed.text, typed=typed, typed_file=data)
    fixes = {"ספינח": "ספינה", "הישנוח": "הישנות", "מַנְעוּר": "מַנְעוּל"}
    for page in session.store.book().pages:
        session.show(page)
        for token in list(session.store.text(page).tokens()):
            if token.text in fixes:
                session.edit(page, {"do": "type", "token": token.id, "text": fixes[token.text]})
            elif token.text == "מאוד" and token.why == "transcription_extra":
                session.edit(page, {"do": "delete", "token": token.id})
            elif token.why == "transcription_missing" and token.choices[-1].text == "עוד":
                session.edit(page, {"do": "choose", "token": token.id, "choice": len(token.choices) - 1})


def test_the_window_imports_a_word_file_and_saves_it_corrected_with_the_list_in_the_chosen_format(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from heocr_proofreader.settings import Settings
    from heocr_proofreader.window import Api
    from heocr_proofreader.workflow import Session
    from support import SCANS, parts

    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    source = tmp_path / "מוקלד.docx"
    source.write_bytes(typed_file())
    answers = {10: tuple(map(str, SCANS))}
    api = Api(Settings(library=str(tmp_path / "books")))
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: answers[mode])
    try:
        api.new_book()
        assert api.call("book_view")["typed_file"] is False
        session = api._session
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        answers[10] = str(source)
        report = api.import_transcription()
        assert report["suspects"] >= 4 and api.call("book_view")["typed_file"] is True
        strong = lambda: sum(page["strong"] for page in api.call("book_view")["pages"])
        before, others = strong(), len(session._threads)
        assert api.preference("review_small", "loud") == {"error": "bad_change"}
        assert api.preference("review_small", "show")["review_small"] == "show"
        wait_for(lambda: strong() > before)  # the pointed poem's small differences join the strong ones
        assert api.preference("review_niqqud", "after") == {"error": "bad_change"}
        assert api.preference("review_niqqud", "hide")["review_niqqud"] == "hide"
        api.preference("review_niqqud", "auto")
        api.preference("review_small", "after")
        # Each change is marked behind the window's back. Saving has to wait for the last of them.
        wait_for(lambda: strong() == before and not any(thread.is_alive() for thread in session._threads[others:]))
        api.preference("language", "en")
        assert api.preference("review_list", "pdf") == {"error": "bad_change"}
        assert api.preference("review_list", "text")["review_list"] == "text"
        answers[30] = str(tmp_path / "out" / "book.docx")
        (tmp_path / "out").mkdir()
        saved = api.export_typed()
        assert "error" not in saved, saved
        assert saved["path"].endswith("book.docx") and saved["changes"].endswith("book - changes.txt")
        listed = (tmp_path / "out" / "book - changes.txt").read_text(encoding="utf-8").splitlines()
        assert listed[0] == "Page\tLine\tTyped\tAfter proofreading\tDecided by"
        assert typed_word.read((tmp_path / "out" / "book.docx").read_bytes()).text == typed_word.read(typed_file()).text  # nothing fixed yet
        # The save dialog asks about the typed file only: a list with someone's remarks in it is not replaced.
        first = tmp_path / "out" / "book - changes.txt"
        assert api.export_typed()["changes"] == str(first)  # this window wrote it, and nobody did since
        first.write_text("someone's remarks", encoding="utf-8")
        second = api.export_typed()["changes"]
        assert second.endswith("book - changes 2.txt") and first.read_text(encoding="utf-8") == "someone's remarks"
        assert api.export_typed()["changes"] == second
        assert api.preference("review_file", "ben-yehuda")["review_file"] == "ben-yehuda"
        api.preference("review_list", "word")
        saved = api.export_typed()
        assert saved["changes"].endswith("book - changes.docx")
        assert "word/footnotes.xml" in parts_of((tmp_path / "out" / "book.docx").read_bytes())  # a Ben-Yehuda file now
    finally:
        api._session.close()


def small(body: str) -> bytes:
    import zipfile as z
    out = io.BytesIO()
    with z.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", '<?xml version="1.0"?><w:document xmlns:w="w" xmlns:mc="mc"><w:body>'
                         f'{body}</w:body></w:document>')
    return out.getvalue()


def test_a_list_that_cannot_be_read_is_not_replaced(tmp_path, monkeypatch):
    """Someone's list, without the right to read it: this window did not write it, whatever is in it."""
    from heocr_proofreader.settings import Settings
    from heocr_proofreader.window import Api

    api = Api(Settings(library=str(tmp_path / "books")), position_file=tmp_path / "positions.json")
    theirs = tmp_path / "list.docx"
    theirs.write_bytes(b"remarks")
    monkeypatch.setattr("heocr_proofreader.window._digest", lambda path: None)
    assert api._list_path(theirs) == tmp_path / "list 2.docx"
    api._lists_written[theirs] = None  # nor one this window wrote and could not read back
    assert api._list_path(theirs) == tmp_path / "list 2.docx"


def test_escaped_letters_a_fallback_copy_and_spaces_at_the_edge():
    data = small('<w:p><w:r><w:t>א &amp; ב</w:t></w:r><mc:AlternateContent><mc:Choice><w:r><w:t>ג</w:t></w:r></mc:Choice>'
                 '<mc:Fallback><w:r><w:t>ג</w:t></w:r></mc:Fallback></mc:AlternateContent><w:r><w:t>ד</w:t></w:r></w:p>')
    typed = typed_word.read(data)
    assert typed.text == "א & בגד"  # the Fallback copy of ג is not read twice
    last = typed.text.index("ד")
    changed = typed_word.patched(data, typed_word.insert_words(None, typed.places[last:last + 1], ["ה"]))
    xml = parts_of(changed)["word/document.xml"].decode("utf-8")
    assert '<w:t>א &amp; ב</w:t>' in xml and "<w:t>ה ד</w:t>" in xml  # an untouched element keeps its bytes, its escape too
    assert typed_word.read(changed).text == "א & בגה ד"
    changed = typed_word.patched(data, typed_word.delete_word(typed.places[:1], None))  # the first word, with no space before it
    xml = parts_of(changed)["word/document.xml"].decode("utf-8")
    assert '<w:t xml:space="preserve"> &amp; ב</w:t>' in xml  # a space left at the edge is kept by Word only so


def test_a_file_that_declares_entities_is_refused():
    import pytest
    with pytest.raises(ValueError):
        typed_word.read(small('<!DOCTYPE x [<!ENTITY a "b">]><w:p><w:r><w:t>&a;</w:t></w:r></w:p>'))
    with pytest.raises(ValueError):
        typed_word.read(b"not a zip")


def test_the_list_of_changes_as_a_word_table(tmp_path):
    from heocr_proofreader.export import export_changes
    rows = [{"page": 1, "line": 3, "typed": "ספינח", "text": "ספינה", "by": "proofreader"},
            {"page": 2, "line": 1, "typed": "a<b", "text": "", "by": "heocr"}]
    export_changes(rows, tmp_path / "list.docx", "word", title="ספר")
    xml = parts_of((tmp_path / "list.docx").read_bytes())["word/document.xml"].decode("utf-8")
    assert "<w:bidiVisual/>" in xml and "<w:tblHeader/>" in xml and "a&lt;b" in xml
    assert "</w:tblPr><w:tblGrid>" + "<w:gridCol/>" * 5 + "</w:tblGrid><w:tr>" in xml
    assert xml.count("<w:tr>") == 3 and "המגיה" in xml  # a header row and two rows


def test_changing_how_small_differences_are_marked_redraws_the_pages_and_keeps_the_proofreaders_words(tmp_path):
    from heocr_proofreader.settings import Settings

    data = typed_file()
    session = open_madeup(tmp_path, Settings(review_small="hide", review_niqqud="hide"), services=False)
    try:
        review(session, data)  # the reviewer's five fixes are their own words now
        poem = session.store.book().pages[-1]
        small = lambda mark: [t.text for p in session.store.book().pages for t in session.store.text(p).tokens()
                              if t.why == "transcription_small" and t.mark == mark]
        assert small("soft") == small("strong") == []
        session.settings.review_niqqud = "show"
        assert poem in session.remark_transcription()
        niqqud = small("soft")
        assert niqqud and small("strong") == []
        session.settings.review_small = "show"
        session.remark_transcription()
        assert small("soft") == niqqud  # never before a difference in letters
        session.settings.review_niqqud = "hide"
        session.remark_transcription()
        assert small("soft") == []
        fixed = {t.text for p in session.store.book().pages for t in session.store.text(p).tokens() if t.by == "user"}
        assert {"ספינה", "הישנות", "מַנְעוּל"} <= fixed
    finally:
        session.close()


def test_changing_how_small_differences_are_marked_leaves_the_removed_words_and_lines_out(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        review(session, typed_file())
        page = session.store.book().pages[1]
        session.edit(page, {"do": "delete_line", "line": session.store.text(page).lines[3].id})
        texts = [[t.text for t in session.store.text(p).tokens() if t.text] for p in session.store.book().pages]
        session.settings.review_small = "show"
        session.remark_transcription()
        assert [[t.text for t in session.store.text(p).tokens() if t.text] for p in session.store.book().pages] == texts
    finally:
        session.close()


def test_a_head_line_the_proofreader_called_text_stays_text_when_the_page_is_drawn_again(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        page = session.store.book().pages[0]
        body = [line for line in session.store.text(page).lines if line.kind == "text" and line.text]
        session.import_transcription("\n".join(line.text for line in body[1:]))  # the typed file leaves the first line out
        head = next(line for line in session.store.text(page).lines if line.id == body[0].id)
        assert head.kind == "running_head"
        session.edit(page, {"do": "kind", "line": head.id, "kind": "text"})
        session.settings.review_small = "after" if session.settings.review_small == "hide" else "hide"
        session.remark_transcription()
        again = next(line for line in session.store.text(page).lines if line.id == head.id)
        assert (again.kind, again.by, again.text) == ("text", "user", head.text)
    finally:
        session.close()


def test_a_letter_added_to_a_word_stays_in_it_when_a_word_is_added_after_it(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        review(session, typed_file())
        token = next(t for t in session.store.text("p0001r").tokens() if t.text == "ירוק")
        session.edit("p0001r", {"do": "type", "token": token.id, "text": "ירוקה חדשה"})
        session.export_typed(tmp_path / "מתוקן.docx", None)
    finally:
        session.close()
    assert "ודגל ירוקה חדשה בראש" in typed_word.read((tmp_path / "מתוקן.docx").read_bytes()).text


def test_whatever_is_typed_the_file_given_back_has_the_same_words(tmp_path):
    """Letters and words added, taken out and changed, one on top of the other: after each, the typed file has the page's words."""
    chance, session = random.Random(7), open_madeup(tmp_path, services=False)
    page, target = "p0001r", tmp_path / "מתוקן.docx"
    try:
        review(session, typed_file())
        for _ in range(25):
            token = chance.choice([t for t in session.store.text(page).tokens() if len(t.text) > 2 and " " not in t.text])
            word = token.text
            session.edit(page, {"do": "type", "token": token.id, "text": chance.choice(
                [word + "ה", "ו" + word, word + "ה חדשה", "כל " + word, "כל " + word + "ם", word[1:], word[:-1] + " עוד", "אחר"])})
            shown = [w for line in session.store.text(page).lines if line.kind not in SKIP_KINDS for t in line.tokens for w in t.text.split()]
            session.export_typed(target, None)
            given = typed_word.read(target.read_bytes()).text.split()
            assert any(given[at:at + len(shown)] == shown for at in range(len(given))), word
    finally:
        session.close()
