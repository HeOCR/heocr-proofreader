"""A page file damaged by a crash, a full disk or a sync client costs that page at most, never the book."""

from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.store import Store
from support import PAGES, all_read, canned, open_madeup, wait_for


def _text(word: str) -> PageText:
    return PageText("p0001", [TextLine("l0", [Token("t0", word, by="user")])])


def test_a_damaged_text_goes_back_to_the_last_finished_page(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.save_text(_text("מילה"))
    store.keep_done("p0001")
    store.save_text(_text("מילים"))
    path = store.page_folder("p0001") / "text.json"
    path.write_bytes(b"")  # emptied by a power cut
    assert store.text("p0001").lines[0].tokens[0].text == "מילה"
    assert (path.parent / "text.json.damaged").read_bytes() == b""  # kept, not deleted
    assert store.text("p0001").lines[0].tokens[0].text == "מילה"  # and saved whole again


def test_the_copy_being_written_is_taken_when_it_is_whole(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.save_text(_text("מילה"))
    path = store.page_folder("p0001") / "text.json"
    whole = path.read_bytes()
    path.write_bytes(whole[: len(whole) // 2])
    path.with_name("text.json.new").write_bytes(whole)
    assert store.text("p0001").lines[0].tokens[0].text == "מילה"
    assert path.read_bytes() == whole and not path.with_name("text.json.new").exists()


def test_a_damaged_text_with_nothing_to_go_back_to_is_drafted_again(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.save_text(_text("מילה"))
    (store.page_folder("p0001") / "text.json").write_bytes("{\"page\": \"p0".encode("utf-8"))
    assert store.text("p0001") is None
    assert store.repeat_answers("p0001") == {}
    (store.page_folder("p0001") / "text.json").write_bytes(b"\xff\xfe")  # not UTF-8 either
    assert store.text("p0001") is None
    assert len(list(store.page_folder("p0001").glob("text.json.damaged*"))) == 2


def test_a_damaged_reading_is_read_again(tmp_path):
    store = Store.create(tmp_path, "ספר")
    page = "p0001"
    store.save_reading(page, canned("heocr", PAGES[0]))
    path = store.page_folder(page) / "readings" / "heocr.json"
    path.write_text(path.read_text("utf-8")[:20], "utf-8")
    assert store.readings(page) == {}
    assert not path.exists() and path.with_name("heocr.json.damaged").exists()


def test_the_book_opens_and_exports_with_a_damaged_page(tmp_path):
    session = open_madeup(tmp_path)
    try:
        pages = session.store.book().pages
        session.read_all()
        wait_for(lambda: all(session.store.text(p) is not None for p in pages))
        (session.store.page_folder(pages[0]) / "text.json").write_bytes(b"")
        reading = sorted((session.store.page_folder(pages[1]) / "readings").glob("*.json"))[0]
        reading.write_text('{"reader": "he', "utf-8")
        assert len(session.book_view()["pages"]) == len(pages)
        for page in pages:
            assert session.show(page)["page"]["id"] == page
        assert session.export(tmp_path / "out.docx")
        wait_for(lambda: reading.is_file())  # the reader read that page again
    finally:
        session.close()


def test_moving_a_damaged_file_aside_waits_while_windows_has_it_open(tmp_path, monkeypatch):
    # The sync client that cut the file short may still hold it for a moment when the page is opened again.
    import heocr_proofreader.store as store_module
    store = Store.create(tmp_path, "ספר")
    store.save_text(_text("מילה"))
    store.keep_done("p0001")
    (store.page_folder("p0001") / "text.json").write_bytes(b"{")
    real, calls, waits = store_module.os.replace, [], []

    def busy_once(new, path):
        calls.append(path)
        if len(calls) == 1:
            error = PermissionError(13, "in use")
            error.winerror = 32
            raise error
        real(new, path)

    monkeypatch.setattr(store_module.os, "replace", busy_once)
    monkeypatch.setattr(store_module.time, "sleep", waits.append)
    assert store.text("p0001").lines[0].tokens[0].text == "מילה"
    assert waits == [.2, .05]  # to see that the file is not still being copied, then for Windows
    assert (store.page_folder("p0001") / "text.json.damaged").read_bytes() == b"{"


def _cut(path):
    path.write_bytes(path.read_bytes()[:40])


def test_a_damaged_book_file_does_not_lock_the_book(tmp_path):
    session = open_madeup(tmp_path, services=False, title="ספר לדוגמה", public_domain="yes")
    store = session.store
    page = store.book().pages[0]
    try:
        session.read_all()
        wait_for(lambda: all(store.text(p) is not None for p in PAGES))
        token = next(t.id for t in store.text(page).tokens() if t.text)
        session.edit(page, {"do": "type", "token": token, "text": "תוקן"})
        session.done(page)
        source = store.book().source
    finally:
        session.close()
    _cut(store.folder / "book.json")
    assert Store.books(tmp_path) == [store.folder]
    again = Store(store.folder)
    book = again.book()
    assert (book.pages, book.source, book.title) == (PAGES, source, "ספר לדוגמה")
    assert book.public_domain == "unknown"  # the person says again whether its pages may be donated
    assert again.page(page).state == "done"
    assert next(t.text for t in again.text(page).tokens() if t.id == token) == "תוקן"
    assert (store.folder / "book.json.damaged").is_file()
    assert again.book() == book  # saved whole: the next reading gives the same book


def test_a_book_file_that_was_being_written_is_taken_whole(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.change_book(title="השם שנכתב", public_domain="yes")
    path = store.folder / "book.json"
    path.with_name("book.json.new").write_bytes(path.read_bytes())
    _cut(path)
    assert (store.book().title, store.book().public_domain) == ("השם שנכתב", "yes")
    assert not path.with_name("book.json.new").exists()


def test_a_book_opens_while_a_full_disk_keeps_its_file_from_being_mended(tmp_path, monkeypatch):
    store = Store.create(tmp_path, "ספר")
    _cut(store.folder / "book.json")

    def full(*args, **more):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(store, "_write", full)
    assert store.book().title == "ספר"
    assert Store.books(tmp_path) == [store.folder]  # still in the library


def test_a_damaged_page_file_costs_neither_the_book_nor_the_pages_text(tmp_path):
    session = open_madeup(tmp_path, services=False)
    store = session.store
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        session.done(PAGES[1])
    finally:
        session.close()
    pages, texts = {p: store.page(p) for p in PAGES}, {p: store.text(p) for p in PAGES}  # once no reader writes any more
    for page in (PAGES[1], PAGES[2]):
        _cut(store.page_folder(page) / "page.json")
    again = Store(store.folder)
    left, whole = again.page(PAGES[1]), again.page(PAGES[2])
    assert (left.source_index, left.side, left.crop, left.state) == (0, "left", pages[PAGES[1]].crop, "done")
    assert (whole.source_index, whole.side, whole.crop) == (1, "whole", (0.0, 0.0, 1.0, 1.0))
    assert {p: again.text(p) for p in PAGES} == texts


def test_a_cut_line_in_the_costs_costs_that_line_only(tmp_path):
    store = Store.create(tmp_path, "ספר")
    store.add_cost("gemini", "p0001", 0.25)
    with open(store.folder / "costs.jsonl", "a", encoding="utf-8") as f:
        f.write('{"at": "2026-01')
    assert store.spent() == 0.25
    store.add_cost("gemini", "p0002", 0.5)  # not glued to the cut line
    assert store.spent() == 0.75


def test_a_book_without_its_book_file_is_listed_and_opens(tmp_path):
    from heocr_proofreader.settings import Settings
    from heocr_proofreader.window import Api
    session = open_madeup(tmp_path / "library", services=False, title="ספר לדוגמה", public_domain="yes")
    store = session.store
    session.close()
    path = store.folder / "book.json"
    whole = path.read_bytes()
    path.unlink()
    (tmp_path / "library" / ("ריק" + store.folder.suffix)).mkdir()  # a folder with no pages is no book
    api = Api(Settings(library=str(tmp_path / "library")), position_file=tmp_path / "positions.json")
    try:
        api.library()
        assert api._library_done.wait(5)
        entry, = api.library(False)
        assert (entry["title"], entry["total"], entry["done"]) == ("ספר לדוגמה", len(PAGES), None)
        assert api._library_stores() == [] and not path.exists()  # looking at the list writes nothing: the file may still come
        path.write_bytes(whole)
        assert Store(store.folder).book().public_domain == "yes"
        path.unlink()
        assert "error" not in api.open_book(store.folder.name)
        book = Store(store.folder).book()
        assert (book.pages, book.public_domain) == (PAGES, "unknown") and path.is_file()
    finally:
        api._stop()


def test_a_folder_that_is_gone_is_no_book(tmp_path):
    import pytest
    store = Store.create(tmp_path, "ספר")
    (store.folder / "book.json").unlink()
    assert Store.books(tmp_path) == []
    with pytest.raises(FileNotFoundError):
        store.book()
