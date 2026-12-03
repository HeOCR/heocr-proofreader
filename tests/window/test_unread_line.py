from heocr_proofreader.model import TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import PAGES, all_read, open_madeup, wait_for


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
