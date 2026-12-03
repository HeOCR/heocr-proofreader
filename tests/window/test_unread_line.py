from types import SimpleNamespace

from heocr_proofreader.intake import create_book
from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import PAGES, SCANS, all_read, open_madeup, parts, wait_for


def test_an_unread_place_can_be_selected_filled_and_undone(tmp_path):
    session = open_madeup(tmp_path)
    api = Api(Settings())
    api._session = session
    try:
        page = PAGES[0]
        api.call("show", page)
        wait_for(lambda: all_read(session, 2))
        box = (.1, .15, .9, .2)
        draft = session.store.text(page)
        draft.lines.insert(0, TextLine("unread", [
            Token("unread-token", "", mark="strong", why="unread_line", box=box),
        ], box=box))
        session.store.save_text(draft)

        assert api.call("next_place", page) == {"page": page, "token": "unread-token"}
        view = api.call("edit", page, {"do": "line", "line": "unread", "text": "סירה קטנה"})
        tokens = view["text"]["lines"][0]["tokens"]
        assert " ".join(token["text"] for token in tokens) == "סירה קטנה"
        assert not any(token["mark"] for token in tokens)
        view = api.call("edit", page, {"do": "undo"})
        token = view["text"]["lines"][0]["tokens"][0]
        assert token["mark"] == "strong" and token["why"] == "unread_line"
    finally:
        session.close()


def test_line_structure_operations_and_undo_through_the_window(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    fixture = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    session = Session(store, Settings(), parts=fixture)
    api = Api(Settings())
    api._session = session
    page = store.book().pages[0]
    try:
        empty = api.call("show", page)
        assert empty["text"] is None and empty["line_edits"]

        def edit(change):
            view = api.call("edit", page, change)
            return view["text"]["lines"], view["undo"]

        def text(rows):
            return [" ".join(word["text"] for word in row["tokens"]) for row in rows]

        rows, can_undo = edit({"do": "insert_line", "line": None, "where": "below", "text": "רוח קרירה"})
        assert text(rows) == ["רוח קרירה"] and can_undo
        anchor = rows[0]["id"]
        rows, _ = edit({"do": "insert_line", "line": anchor, "where": "above", "text": "שחר עולה"})
        assert text(rows) == ["שחר עולה", "רוח קרירה"]
        rows, _ = edit({"do": "insert_line", "line": anchor, "where": "below", "text": "שקט בנמל"})
        assert text(rows) == ["שחר עולה", "רוח קרירה", "שקט בנמל"]

        first_word = rows[1]["tokens"][0]["id"]
        rows, _ = edit({"do": "split_line", "line": anchor, "after": first_word})
        assert text(rows) == ["שחר עולה", "רוח", "קרירה", "שקט בנמל"]
        rows, _ = edit({"do": "join_line", "line": anchor})
        assert text(rows) == ["שחר עולה", "רוח קרירה", "שקט בנמל"]
        rows, _ = edit({"do": "undo"})
        assert text(rows) == ["שחר עולה", "רוח", "קרירה", "שקט בנמל"]
    finally:
        session.close()


def test_dismissing_unread_removes_the_word_export_mark_and_is_undoable(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    fixture = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    session = Session(store, Settings(), parts=fixture)
    api = Api(Settings())
    api._session = session
    page = store.book().pages[0]
    box = (.1, .2, .7, .23)
    store.save_text(PageText(page, [TextLine("line", [
        Token("unread", "", mark="strong", why="unread_line", box=box),
    ], box=box)]))
    try:
        assert session.export(tmp_path / "before.docx")["strong"] == 1
        view = api.call("edit", page, {"do": "remove", "token": "unread"})
        token = view["text"]["lines"][0]["tokens"][0]
        assert token["mark"] == "" and token["text"] == "" and token["by"] == "user"
        assert api.call("next_place", page) is None
        assert session.export(tmp_path / "after.docx")["strong"] == 0
        api.call("edit", page, {"do": "undo"})
        assert api.call("next_place", page) == {"page": page, "token": "unread"}
        assert session.export(tmp_path / "undone.docx")["strong"] == 1
    finally:
        session.close()
