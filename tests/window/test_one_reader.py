from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import PAGES, all_read, open_madeup, wait_for


def test_review_uses_reader_families_even_after_all_places_are_checked(tmp_path):
    session = open_madeup(tmp_path)
    api = Api(Settings())
    api._session = session
    try:
        page = PAGES[0]
        api.call("show", page)
        wait_for(lambda: all_read(session, 2))
        view = api.call("page_view", page)
        assert len(view["readings"]) == 2 and view["reader_family_count"] == 1
        for word in [token for line in view["text"]["lines"] for token in line["tokens"] if token["mark"]]:
            api.call("edit", page, {"do": "confirm", "token": word["id"]})
        summary = api.call("book_view")["pages"][0]
        assert summary["reader_family_count"] == 1
        assert summary["strong"] == summary["soft"] == 0
    finally:
        session.close()
