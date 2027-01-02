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


def test_one_frame_is_one_edit_and_does_not_change_the_reading(tmp_path):
    from heocr_proofreader.model import Page
    from heocr_proofreader.store import Store

    store = Store.create(tmp_path, "מחברת")
    store.change_book(pages=["p1"])
    store.save_page(Page("p1", state="open"))
    store.save_text(PageText("p1", [TextLine(str(i), [Token(str(i), "שורה")]) for i in range(4)]))
    api = Api(Settings(), position_file=tmp_path / "position")
    try:
        api._open(store)
        def edit(ids, align):
            return api.call("edit", "p1", {"do": "frame", "lines": ids, "align": align})

        assert edit(["0", "2"], "both")["error"] == "bad_change"
        assert edit(["1"], "invalid")["error"] == "bad_change"
        assert edit(["3", "3"], "both")["error"] == "bad_change"
        edit(["1", "2"], "both")
        lines = store.text("p1").lines
        assert lines[1].frame and lines[1].frame == lines[2].frame
        assert not lines[0].frame and not lines[3].frame
        assert all(line.text == "שורה" and line.kind == "text" for line in lines)
        api.call("edit", "p1", {"do": "undo"})
        assert not any(line.frame for line in store.text("p1").lines)
        api.call("edit", "p1", {"do": "redo"})
        assert store.text("p1").lines[1].frame == lines[1].frame
        edit(["1", "2"], "")
        assert not any(line.frame for line in store.text("p1").lines)
    finally:
        api._stop()


def test_a_frame_as_printed_takes_each_side_from_the_scan(tmp_path):
    from heocr_proofreader.model import Page
    from heocr_proofreader.store import Store

    store = Store.create(tmp_path, "מחברת")
    store.change_book(pages=["p1"])
    store.save_page(Page("p1", state="open"))
    places = [(.1, .9), (.4, .6), (.6, .85), (.15, .35), (.1, .9)]
    store.save_text(PageText("p1", [TextLine(str(i), [Token(str(i), "שורה")], box=(left, .1 + .05 * i, right, .13 + .05 * i), paragraph=i)
                                    for i, (left, right) in enumerate(places)]))
    api = Api(Settings(), position_file=tmp_path / "position")
    try:
        api._open(store)
        api.call("edit", "p1", {"do": "frame", "lines": ["1", "2", "3"], "align": "print"})
        lines = store.text("p1").lines
        assert [line.frame_align for line in lines[1:4]] == ["center", "start", "end"]
        assert lines[1].frame and len({line.frame for line in lines[1:4]}) == 1 and not lines[0].frame
        api.call("edit", "p1", {"do": "undo"})
        assert not any(line.frame for line in store.text("p1").lines)
    finally:
        api._stop()
