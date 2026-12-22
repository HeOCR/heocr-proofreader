"""A page file damaged by a crash, a full disk or a sync client costs that page at most, never the book."""

from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.store import Store
from support import PAGES, canned, open_madeup, wait_for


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
    assert len(waits) == 1 and (store.page_folder("p0001") / "text.json.damaged").read_bytes() == b"{"
