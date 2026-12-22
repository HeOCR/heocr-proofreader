"""While a long book is being added, the library and the open book answer at once, and nothing the person did meanwhile is undone."""

import sys
import time
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from heocr_proofreader import intake
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import SCANS, parts


@pytest.fixture
def adding(tmp_path, monkeypatch):
    """A window with one book, and another being added: its making stops after the first page until ``go`` is set."""
    library = tmp_path / "books"
    first = intake.create_book(SCANS, library, "ראשון")
    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    api = Api(Settings(library=str(library)), position_file=tmp_path / "positions.json")
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: tuple(map(str, SCANS)))
    halfway, go, answers = Event(), Event(), []
    told = api._import_progress

    def progress(count):
        halfway.set()
        assert go.wait(20)
        told(count)

    monkeypatch.setattr(api, "_import_progress", progress)
    thread = Thread(target=lambda: answers.append(api.new_book()))

    def start():
        thread.start()
        assert halfway.wait(20)

    def finish():
        go.set()
        thread.join(20)
        return answers[0]

    yield SimpleNamespace(api=api, first=first, library=library, start=start, finish=finish)
    go.set()
    thread.join(20)
    with api._lock:
        api._stop()


def quick(call):
    answers = []
    thread = Thread(target=lambda: answers.append(call()), daemon=True)
    thread.start()
    thread.join(5)
    assert answers, "waited for the book being added"
    return answers[0]


def listed(api):
    books = quick(api.library)
    until = time.monotonic() + 5
    while isinstance(books, dict) and time.monotonic() < until:
        books = quick(lambda: api.library(False))
    return [book["title"] for book in books]


def test_the_open_book_and_the_library_answer_and_the_open_book_stays(adding):
    api = adding.api
    adding.start()
    assert listed(api) == ["ראשון"]  # the half-made book is not offered
    book = quick(lambda: api.open_book(adding.first.folder.name))
    page = book["pages"][0]["id"]
    assert quick(lambda: api.call("show", page))["page"]["id"] == page
    assert quick(lambda: api.scan(page)).startswith("data:image/jpeg")
    assert "added" in adding.finish()
    assert api._session.store.folder == adding.first.folder  # not replaced under the person's hands
    assert len(listed(api)) == 2


def test_the_new_book_opens_when_nothing_else_was_opened(adding):
    adding.start()
    book = adding.finish()
    assert book["pages"] and adding.api._session.store.folder != adding.first.folder


def test_a_book_being_added_when_the_app_closes_leaves_nothing_behind(adding):
    adding.start()
    adding.api._closing.set()
    assert adding.finish() is None
    assert [path.name for path in Store.books(adding.library)] == [adding.first.folder.name]
