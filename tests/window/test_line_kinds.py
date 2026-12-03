from types import SimpleNamespace

from heocr_proofreader.intake import create_book
from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import PAGES, SCANS, all_read, open_madeup, parts, wait_for


def test_kind_changes_for_selected_lines_keep_other_lines(tmp_path):
    session = open_madeup(tmp_path)
    api = Api(Settings())
    api._session = session
    try:
        page = PAGES[0]
        api.call("show", page)
        wait_for(lambda: all_read(session, 2))
        before = api.call("page_view", page)["text"]["lines"]
        for kind in ("text", "heading", "verse", "footnote", "page_number", "running_head"):
            for line in before[:2]:
                view = api.call("edit", page, {"do": "kind", "line": line["id"], "kind": kind})
            lines = view["text"]["lines"]
            assert [(line["kind"], line["by"]) for line in lines[:2]] == [(kind, "user")] * 2
            assert lines[2:] == before[2:]
    finally:
        session.close()


def test_one_undo_restores_a_ten_line_kind_change(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    page = store.book().pages[0]
    fixture = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    store.save_text(PageText(page, [
        TextLine(f"line-{i}", [Token(f"word-{i}", "סירה")], kind="heading" if i % 2 else "text")
        for i in range(12)
    ]))
    settings = Settings()
    session = Session(store, settings, parts=fixture)
    api = Api(settings)
    api._session = session
    try:
        before = api.call("edit", page, {"do": "note", "text": "הערה"})["text"]
        ids = [line["id"] for line in before["lines"][:10]]
        batch = {"do": "kind", "lines": ids, "kind": "verse"}
        applied = api.call("edit", page, batch)["text"]
        assert [line["kind"] for line in applied["lines"][:10]] == ["verse"] * 10
        assert applied["lines"][10:] == before["lines"][10:]
        api.call("edit", page, batch)  # A repeat makes no new undo entry.

        latest = api.call("edit", page, {"do": "undo"})
        assert latest["undo"] and latest["text"]["lines"] == before["lines"]
        assert latest["text"]["notes"] == before["notes"]
        assert api.call("edit", page, {"do": "undo"})["text"]["notes"] == []
    finally:
        session.close()
