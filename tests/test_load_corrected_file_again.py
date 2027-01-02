"""The typed Word file, corrected in Word beside the app, is read again and keeps what was settled here. Invented words only."""

import io
import json
import sys
import zipfile
from types import SimpleNamespace

import pytest

from heocr_proofreader import imported, typed_word
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import SCANS, all_read, parts, wait_for
from test_corrected_in_word import changed, file_with, place, session  # noqa: F401 (a fixture)
from typed_fixture import NS, XML, para, run

SHIP = (">נח<", ">נה<")
LIGHT = ("והפנס דולק", "והפנס עוד דולק")


def word_file(*paragraphs):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        body = "".join(para(n, run(text)) for n, text in enumerate(paragraphs, 1))
        archive.writestr("word/document.xml", XML + f"<w:document {NS}><w:body>{body}</w:body></w:document>")
    return out.getvalue()


def left(session):
    return sum(page["strong"] + page["soft"] for page in session.book_view()["pages"])


def test_what_was_corrected_in_word_is_settled_and_what_was_settled_here_stays(session):  # noqa: F811
    page = session.store.book().pages[0]
    session.show(page)
    session.edit(page, {"do": "delete", "token": next(t for t in session.store.text(page).tokens() if t.text == "מאוד").id})
    before = left(session)
    newer = file_with(ship=SHIP, light=LIGHT)
    report = session.load_again(newer)
    assert (report["corrected"], report["changed"]) == (2, 0)
    assert report["left"] == left(session) == before - 2
    words = [t.text for t in session.store.text(page).tokens() if t.text]
    assert "ספינה" in words and "עוד" in words and "מאוד" not in words
    assert session.load_again(newer) == {"same": True}


def test_a_word_added_in_word_does_not_count_the_places_after_it_as_corrected(session):  # noqa: F811
    before = left(session)
    report = session.load_again(file_with(light=("והפנס דולק", "והפנס הישן והחלוד דולק")))
    assert report["corrected"] <= 1 and report["left"] == left(session) >= before


def test_a_place_settled_otherwise_here_is_open_again_and_counted(session):  # noqa: F811
    page = session.store.book().pages[0]
    session.show(page)
    session.edit(page, {"do": "confirm", "token": place(session.store.text(page), "ספינח").id})
    report = session.load_again(file_with(ship=SHIP))
    assert (report["corrected"], report["changed"]) == (0, 1)
    assert [t.text for t in changed(session.store.text(page))] == ["ספינה"]


def test_another_file_is_not_laid_over_the_book(session):  # noqa: F811
    other = word_file("סיפור אחר לגמרי", "על חתול אפור שישן על הגג", "ואף אחד לא שאל אותו למה")
    before = [session.store.text(p) for p in session.store.book().pages]
    with pytest.raises(PartError, match="typed_other_file"):
        session.load_again(other)
    assert [session.store.text(p) for p in session.store.book().pages] == before


def test_images_keep_the_starts_that_the_proofreader_gave(session):  # noqa: F811
    pages, text = session.store.book().pages, session.store.typed_text()
    session.match_typed("start", pages[1], text.index("הדייגים הביטו"))
    session.match_typed("right")
    session.load_again(file_with(ship=SHIP, light=LIGHT))
    assert session.store.transcription(pages[1])[0].startswith("הדייגים הביטו")
    assert session.store.typed_match()["seen"]


def test_where_images_start_in_a_newer_copy():
    old = "אחת שתיים שלוש ארבע חמש שש שבע שמונה תשע עשר"
    start = old.index
    new = "אפס אחת שתיים שלוש ארבע ועוד שש שבע שמונה תשע עשר"
    assert imported.same_starts(old, new, [0, start("חמש"), None, start("שמונה")]) == [0, new.index("שש"), None, new.index("שמונה")]
    assert imported.same_starts(old, "מילים אחרות לגמרי שאין להן קשר", [0]) is None


@pytest.fixture
def api(tmp_path, monkeypatch):
    from heocr_proofreader.workflow import Session

    monkeypatch.setattr("heocr_proofreader.window.Session", lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    file, asked = tmp_path / "מוקלד.docx", []
    file.write_bytes(file_with())
    answers = [[str(s) for s in SCANS], [str(file)]]

    def dialog(mode, **more):
        asked.append(more)
        return answers.pop(0) if answers else None

    api = Api(Settings(library=str(tmp_path / "books")), position_file=tmp_path / "home" / "positions.json")
    api._window = SimpleNamespace(create_file_dialog=dialog)
    book = api.new_review()
    wait_for(lambda: all_read(api._session, 2) and api._session.review_view()["state"] == "laid")
    asked.clear()
    yield SimpleNamespace(api=api, file=file, asked=asked, answers=answers, book=book, home=tmp_path / "home")
    api._stop()


def test_the_button_reads_the_same_file_without_asking_and_asks_when_it_is_gone(api):
    api.file.write_bytes(file_with(ship=SHIP))
    report = api.api.load_typed_again()
    assert (report["corrected"], report["file"], api.asked) == (1, api.file.name, [])
    assert json.loads((api.home / "typed-files.json").read_text(encoding="utf-8")) == {api.book["id"]: str(api.file)}
    moved = api.file.with_name("מתוקן.docx")
    api.file.rename(moved)
    assert api.api.load_typed_again() is None and len(api.asked) == 1  # asked, and nothing was chosen
    api.answers.append([str(moved)])
    assert api.api.load_typed_again() == {"same": True, "file": moved.name}
    moved.write_bytes(file_with(ship=SHIP, light=LIGHT))
    assert api.api.load_typed_again()["corrected"] == 1 and len(api.asked) == 2


def test_a_file_that_word_holds_is_told_and_the_book_stays(api, monkeypatch):
    def held(self):
        raise PermissionError

    monkeypatch.setattr("heocr_proofreader.window.Path.read_bytes", held)
    assert api.api.load_typed_again() == {"error": "typed_file_open"}


def test_no_path_is_kept_in_the_book_and_none_after_it_is_removed(api):
    folder = api.api._session.store.folder
    for path in folder.rglob("*.json"):
        assert str(api.file.parent) not in path.read_text(encoding="utf-8")
    api.api.delete_books([folder.name])
    assert json.loads((api.home / "typed-files.json").read_text(encoding="utf-8")) == {}


def test_a_second_word_revision_keeps_the_unanswered_app_choice(session, tmp_path):  # noqa: F811
    page = session.store.book().pages[0]
    session.show(page)
    ident = place(session.store.text(page), "ספינח").id
    session.edit(page, {"do": "type", "token": ident, "text": "סירה"})
    for ending in ("נה", "תי"):
        data = file_with(ship=(">נח<", f">{ending}<"))
        assert session.load_again(data)["changed"] == 1
        token, = changed(session.store.text(page))
        assert token.choices[1].text == "סירה"
        out = tmp_path / "copy.docx"
        session.export_typed(out, None)
        assert typed_word.read(out.read_bytes()).text == typed_word.read(data).text
