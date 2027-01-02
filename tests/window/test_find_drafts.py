"""Compare the lightweight Find path to full page views on invented drafts."""

from random import Random
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from heocr_proofreader.model import Choice, Page, PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api, BookSearch
from heocr_proofreader.workflow import Session
from support import parts

WORDS = ("גן", "גַּן", "גנ", "גַן־ירוק", "גן-ירוק", "יו״ד", 'יו"ד', "ג׳", "ג'", "גל", "גל גל", "", " ", "קֵץ", "קצ")


@pytest.fixture
def book(tmp_path):
    def generate(size):
        rng = Random(719)
        store = Store.create(tmp_path, "ספר")
        pages = tuple(f"p{i}" for i in range(size))
        store.change_book(pages=list(pages))
        for page in pages:
            store.save_page(Page(page, state="ready"))
            lines = [TextLine("l0", [Token("a", "כד", [Choice("כד", ["a"]), Choice("בד", ["b"])], "strong")])]
            for i in range(rng.randrange(6)):
                lines.append(TextLine(f"l{i+1}", [Token(f"t{i}-{j}", rng.choice(WORDS)) for j in range(rng.randrange(10))]))
            store.save_text(PageText(page, lines))
        api = Api(Settings(consent="no"), position_file=tmp_path / "positions.json")
        api._page_ids = pages
        quiet = parts(False, reading=SimpleNamespace(local_readers=lambda: []))
        api._session = Session(store, api._settings, lambda *args: api._event(api._generation, *args), quiet)
        sessions.append(api._session)
        return api

    sessions = []
    try:
        yield generate
    finally:
        for session in sessions:
            session.close()


def test_same_as_full_views_including_result_windows_and_next(book, monkeypatch):
    api = book(120)
    pages = api._page_ids
    full = BookSearch()
    view = api._session.page_view
    monkeypatch.setattr(api._session, "page_view", lambda page: pytest.fail("Find built a full view"))
    for query in (*WORDS, "גל גן", "־", '"', "״", "גל גל גל", "כד"):
        assert api.search(query) == full.find(query, pages, view)
        offset = 0
        while True:
            expected = full.find(query, pages, view, whole_words=True, offset=offset)
            assert api.search(query, None, True, offset) == expected
            if expected["matches"]:
                last = expected["matches"][-1]
                place = [last["page"], last["token"]]
                assert api.search(query, None, True, after=place) == full.next_word(query, pages, view, *place)
            offset += 50
            if offset >= expected["total"]:
                break


def test_repeated_choice_changes_other_cached_pages_and_undo(book):
    api = book(3)
    assert api.search("כד")["total"] == 3
    api.call("edit", "p0", {"do": "choose", "token": "a", "choice": 1})
    assert api.search("בד")["total"] == 3
    api.call("edit", "p0", {"do": "undo"})
    assert api.search("כד")["total"] == 3


def test_find_waits_for_a_save_in_progress(book, monkeypatch):
    api = book(2)
    assert api.search("שביל")["total"] == 0
    store = api._session.store
    save = store.save_text
    started, release, looking = Event(), Event(), Event()
    result = {}

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return save(*args, **kwargs)

    def find():
        looking.set()
        result.update(api.search("שביל", None, True))

    monkeypatch.setattr(store, "save_text", slow)
    writer = Thread(target=api.call, args=("edit", "p0", {"do": "type", "token": "a", "text": "שביל"}))
    reader = Thread(target=find)
    writer.start()
    try:
        assert started.wait(5)
        reader.start()
        assert looking.wait(5)
    finally:
        release.set()
    writer.join(5)
    reader.join(5)
    assert result["total"] == 1 and result["matches"][0]["page"] == "p0"


def test_a_read_in_progress_cannot_restore_a_stale_hit(book, monkeypatch):
    api = book(2)
    read = api._session.search_view
    fetched, release = Event(), Event()
    found = {}

    def delayed(page):
        view = read(page)
        if not fetched.is_set():
            fetched.set()
            assert release.wait(5)
        return view

    monkeypatch.setattr(api._session, "search_view", delayed)
    reader = Thread(target=lambda: found.update(api.search("שביל", None, True)))
    reader.start()
    try:
        assert fetched.wait(5)
        api.call("edit", "p0", {"do": "type", "token": "a", "text": "שביל"})
    finally:
        release.set()
    reader.join(5)
    assert found["total"] == 1 and found["matches"][0]["page"] == "p0"
