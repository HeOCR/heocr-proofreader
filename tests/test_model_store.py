import json
import typing
from dataclasses import dataclass

import pytest

from heocr_proofreader.model import Book, Page, PageText, Reading, TextLine, Token, dump, load, reading_from_text
from heocr_proofreader.store import Store
from support import canned, truth


def test_what_is_saved_comes_back():
    reading = canned("heocr", "p0001r")
    assert load(Reading, json.loads(json.dumps(dump(reading)))) == reading
    assert reading.lines[1].kind == "heading" and reading.lines[1].words[0].exact


def test_old_and_new_files_open():
    assert load(Book, {"id": "x", "title": "א", "something_from_the_future": 1}).families == ["heocr"]
    assert load(Page, {"id": "p0001"}).crop == (0.0, 0.0, 1.0, 1.0)


def test_text_becomes_a_reading_with_paragraphs():
    reading = reading_from_text("שורה אחת\nשורה שתיים\n\n\nפסקה חדשה\n", "gemini", "gemini")
    assert [(line.text, line.paragraph) for line in reading.lines] == [("שורה אחת", 0), ("שורה שתיים", 0), ("פסקה חדשה", 1)]
    assert reading_from_text(" \n", "gemini", "gemini").status == "empty"


def test_a_book_is_a_folder(tmp_path):
    first, second = Store.create(tmp_path, "שם: עם/סימנים?"), Store.create(tmp_path, "שם: עם/סימנים?")
    assert first.folder != second.folder and first.folder.parent == second.folder.parent == tmp_path
    assert {p.name for p in Store.books(tmp_path)} == {first.folder.name, second.folder.name}
    first.change_book(public_domain="yes")
    assert Store(first.folder).book().public_domain == "yes" and second.book().public_domain == "unknown"
    with pytest.raises(AttributeError):
        first.change_book(publicdomain="yes")


def test_every_save_is_whole_and_logged(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.save_text(PageText("p0001", [TextLine("l0", [Token("t0", "מילה")])]))
    again = store.save_text(store.text("p0001"), {"do": "confirm", "token": "t0"})
    assert again.revision == 2 and not list(store.folder.rglob("*.new"))
    assert json.loads((store.page_folder("p0001") / "log.jsonl").read_text("utf-8"))["do"] == "confirm"
    with pytest.raises(ValueError):
        store.page_folder("../elsewhere")


def test_the_madeup_book_keeps_its_old_print():
    assert "והגדןל" in " ".join(line.text for line in truth()["p0001l"])  # a printing error: it belongs to the text


def test_many_pages_reuse_resolved_field_types(monkeypatch):
    @dataclass
    class PageWords:
        words: list[str]
        notes: int = 0

    lookups = []
    get_type_hints = typing.get_type_hints

    def record(cls):
        lookups.append(cls)
        return get_type_hints(cls)

    monkeypatch.setattr(typing, "get_type_hints", record)
    for _ in range(400):
        page = load(PageWords, {"words": ["אור", "בוקר"], "future_field": 1})
        assert page == PageWords(["אור", "בוקר"])
    assert lookups == [PageWords]


def _in_use(code: int = 32) -> PermissionError:
    error = PermissionError(13, "in use")
    error.winerror = code  # what Windows sets; other systems never do
    return error


def test_a_save_waits_while_windows_says_another_program_has_the_file(tmp_path, monkeypatch):
    # A sync client or an antivirus opens the file just written for a moment; the save goes through once it lets go.
    import heocr_proofreader.store as store_module
    store = Store.create(tmp_path, "ספר")
    real, calls, waits = store_module.os.replace, [], []

    def busy_twice(new, path):
        calls.append(path)
        if len(calls) <= 2:
            raise _in_use()
        real(new, path)

    monkeypatch.setattr(store_module.os, "replace", busy_twice)
    monkeypatch.setattr(store_module.time, "sleep", waits.append)
    store.change_book(title="ספר אחר")
    assert len(calls) == 3 and len(waits) == 2
    assert store.book().title == "ספר אחר"


def test_a_file_that_stays_locked_or_a_real_refusal_still_fails(tmp_path, monkeypatch):
    import heocr_proofreader.store as store_module
    store = Store.create(tmp_path, "ספר")
    waits = []
    monkeypatch.setattr(store_module.time, "sleep", waits.append)

    def always(error):
        def replace(new, path):
            raise error
        return replace

    monkeypatch.setattr(store_module.os, "replace", always(_in_use()))
    with pytest.raises(PermissionError):
        store.change_book(title="ספר אחר")
    assert len(waits) == len(store_module._WAITS)
    waits.clear()
    monkeypatch.setattr(store_module.os, "replace", always(PermissionError(13, "denied")))  # not Windows' "in use"
    with pytest.raises(PermissionError):
        store.change_book(title="ספר אחר")
    assert waits == []
    monkeypatch.undo()
    assert store.book().title == "ספר"  # the old file is whole
