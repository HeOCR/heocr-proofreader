from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import PAGES, all_read, open_madeup, wait_for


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
