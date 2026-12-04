from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import open_madeup


def test_book_details_only_pass_on_an_explicit_title(tmp_path):
    session = open_madeup(tmp_path)
    api = Api(Settings(library=str(tmp_path)))
    api._session = session
    try:
        original = session.book_view()["title"]
        updated = api.call("set_book", {"print": "old"})
        assert updated["title"] == original
        assert updated["donation_title"] == ""
        for title in ("", "  ", None):
            assert api.call("set_book", {"title": title}) == {"error": "bad_change"}
        updated = api.call("set_book", {"title": "סיפורי הנמל"})
        assert updated["title"] == updated["donation_title"] == "סיפורי הנמל"
        entry, = api.library()
        assert (entry["id"], entry["title"]) == (session.store.folder.name, "סיפורי הנמל")
    finally:
        session.close()
