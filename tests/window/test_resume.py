from types import SimpleNamespace

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api


def test_each_book_resumes_its_saved_page_and_word(tmp_path, monkeypatch):
    pages = [{"id": "p0001", "state": "done"}, {"id": "p0002", "state": "open"},
             {"id": "p0003", "state": "ready"}]
    position_file = tmp_path / "where.json"

    def new_api():
        api = Api(Settings(), position_file=position_file)
        monkeypatch.setattr(api, "_make_session", lambda book, notify: SimpleNamespace(
            book_view=lambda count=True: {"id": book, "pages": pages},
            show=lambda page: {"page": page},
            close=lambda: None,
        ))
        return api

    api = new_api()
    assert api._open("first")["position"] == {"page": "p0002", "token": None}
    api.call("show", "p0003")
    api.remember("first", "p0003", "t7")
    api._open("second")
    api.call("show", "p0002")
    api.remember("second", "p0002", "t3")
    api.remember("first", "p0002", "t1")  # delayed click from the closed book

    reopened = new_api()
    assert reopened._open("first")["position"] == {"page": "p0003", "token": "t7"}
    assert reopened._open("second")["position"] == {"page": "p0002", "token": "t3"}
    pages.pop()
    assert reopened._open("first")["position"] == {"page": "p0002", "token": None}


def test_a_book_says_when_it_picks_up_where_it_was_left(tmp_path, monkeypatch):
    pages = [{"id": "p0001", "state": "open"}, {"id": "p0002", "state": "open"}]
    api = Api(Settings(), position_file=tmp_path / "where.json")
    monkeypatch.setattr(api, "_make_session", lambda book, notify: SimpleNamespace(
        book_view=lambda count=True: {"id": book, "pages": pages}, show=lambda page: {"page": page}, close=lambda: None))
    assert "resumed" not in api._open("b")
    api.call("show", "p0002")
    api.remember("b", "p0002", "t4")
    assert api._open("b")["resumed"] is True


def test_copy_hint_is_remembered_only_for_this_book(tmp_path, monkeypatch):
    def open_window():
        api = Api(Settings(), position_file=tmp_path / "where.json")
        monkeypatch.setattr(api, "_make_session", lambda book, notify: SimpleNamespace(
            book_view=lambda count=True: {"id": book, "pages": [{"id": "p", "state": "open"}]},
            show=lambda page: {"page": page}, close=lambda: None))
        return api

    api = open_window()
    api._open("first")
    api.call("show", "p")
    api.remember("first", "p", "t", True)
    api.remember("first", "p", "u")
    assert open_window()._open("first")["copy_explained"] is True
    assert "copy_explained" not in open_window()._open("second")
