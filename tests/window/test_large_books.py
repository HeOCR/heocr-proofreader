from contextlib import nullcontext
from threading import Thread
from time import sleep
from types import SimpleNamespace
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
    api._session.searching = nullcontext
    api._session.search_view.side_effect = draft

    result = api.search("מקומו")
    assert result["total"] == 300
    assert len(result["matches"]) == 50
    assert result["matches"][0] == {"page": "p0000", "token": "t2", "line": "כאן מְקוֹמוֹ"}
    assert api.search("כאן מקומו")["matches"][0]["token"] == "t1"
    assert api._session.search_view.call_count == 300

    api._session.search_view.side_effect = lambda page: draft(page, "מְקוֹמָהּ")
    api._event(api._generation, "page", {"page": "p0001"})
    assert api.search("מקומו")["total"] == 299
    assert api.search("מקומה")["matches"][0]["page"] == "p0001"
    assert api._session.search_view.call_count == 301

    api._session.edit.return_value = draft("p0000", "מְקוֹמָהּ")
    api.call("edit", "p0000", {"do": "type", "token": "t2", "text": "מְקוֹמָהּ"})
    assert api.search("מקומו")["total"] == 298
    assert api._session.search_view.call_count == 302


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
    api._session.searching = nullcontext
    api._session.search_view.side_effect = lambda page: draft(page, "מקומו כאן מְקוֹמוֹ")
    query = "כאן מקומו"
    first = api.search(query, None, True)
    rest = api.search(query, None, True, 50)
    assert first["total"] == rest["total"] == 60 and len(first["matches"]) == 50
    assert len(rest["matches"]) == 10 and rest["matches"][-1]["page"] == "p29"
    assert api._session.search_view.call_count == 30


def test_the_first_search_in_a_book_lets_other_buttons_in_between_its_pages(tmp_path):
    api = Api(Settings(), position_file=tmp_path / "positions.json")
    pages = tuple(f"p{n}" for n in range(6))
    read, clicks = [], []

    def view(page):
        if page == "p2" and not clicks:  # another button, pressed while the third page is read
            click = Thread(target=lambda: (api.call("page_view", "p5"), clicks.append(len(read))))
            click.start()
            waiting.append(click)
            sleep(.2)
        read.append(page)
        return {"text": {"lines": [{"tokens": [{"id": "t1", "text": "ספינה"}]}]}}
    waiting = []
    api._session = SimpleNamespace(page_view=view, search_view=view, searching=nullcontext)
    api._page_ids = pages
    api._page_with_undo = lambda page, found: found
    found = api.search("ספינה")
    waiting[0].join(10)
    assert found["total"] == found["available"] == len(pages)
    assert clicks and clicks[0] < len(pages), "the button waited for the whole search"
    read.clear()
    assert api.search("ספינה")["total"] == len(pages) and not read  # and every page was read once


def test_refreshed_comparison_counts_a_repeated_choice_once():
    api = Api(Settings())
    api._session = Mock()
    api._page_ids = ('p1',)
    api._session.page_view.return_value = {**draft('p1'), 'compared': True,
                                           'review_groups': {'strong': [['t1', 't2']], 'soft': []}}
    for token in api._session.page_view.return_value['text']['lines'][0]['tokens']:
        token['mark'] = 'strong'
    summary, = api.page_summaries(['p1'])
    assert summary['strong'] == 1 and summary['soft'] == 0 and summary['compared']
