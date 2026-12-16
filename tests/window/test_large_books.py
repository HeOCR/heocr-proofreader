from unittest.mock import Mock

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api


def draft(page, word="מְקוֹמוֹ"):
    return {"page": {"id": page, "state": "open"}, "reader_family_count": 1, "text": {"lines": [{"tokens": [
        {"id": "t1", "text": "כאן", "mark": ""},
        {"id": "t2", "text": word, "mark": "strong"},
    ]}]}}


def test_search_matches_unpointed_hebrew_and_refreshes_changed_drafts():
    api = Api(Settings())
    api._session = Mock()
    api._page_ids = tuple(f"p{i:04}" for i in range(300))
    api._session.page_view.side_effect = draft

    result = api.search("מקומו")
    assert result["total"] == 300
    assert len(result["matches"]) == 50
    assert result["matches"][0] == {"page": "p0000", "token": "t2", "line": "כאן מְקוֹמוֹ"}
    assert api.search("כאן מקומו")["matches"][0]["token"] == "t1"
    assert api._session.page_view.call_count == 300

    api._session.page_view.side_effect = lambda page: draft(page, "מְקוֹמָהּ")
    api._event(api._generation, "page", {"page": "p0001"})
    assert api.search("מקומו")["total"] == 299
    assert api.search("מקומה")["matches"][0]["page"] == "p0001"
    assert api._session.page_view.call_count == 301

    api._session.edit.return_value = draft("p0000", "מְקוֹמָהּ")
    api.call("edit", "p0000", {"do": "type", "token": "t2", "text": "מְקוֹמָהּ"})
    assert api.search("מקומו")["total"] == 298
    assert api._session.page_view.call_count == 302


def test_strip_reads_only_requested_visible_pages():
    api = Api(Settings())
    api._session = Mock()
    api._page_ids = tuple(f"p{i:04}" for i in range(300))
    api._session.page_view.side_effect = draft
    rows = api.page_summaries(["p0199", "p0200"])

    assert [(row["id"], row["strong"], row["soft"]) for row in rows] == [("p0199", 1, 0), ("p0200", 1, 0)]
    assert all(row["reader_family_count"] == 1 for row in rows)
    assert api._session.page_view.call_count == 2
    api._session.book_view.assert_not_called()


def test_search_all_phrase_occurrences_reaches_matches_beyond_fifty():
    api = Api(Settings())
    api._session = Mock()
    api._page_ids = tuple(f"p{i}" for i in range(30))
    api._session.page_view.side_effect = lambda page: draft(page, "מקומו כאן מְקוֹמוֹ")
    query = "כאן מקומו"
    first = api.search(query, None, True)
    rest = api.search(query, None, True, 50)
    assert first["total"] == rest["total"] == 60 and len(first["matches"]) == 50
    assert len(rest["matches"]) == 10 and rest["matches"][-1]["page"] == "p29"
    assert api._session.page_view.call_count == 30
