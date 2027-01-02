"""A book the person removes takes its pages out of the donation queue: what was not sent yet does not leave the computer later."""

import json
import threading

import pytest

from heocr_proofreader import donation
from heocr_proofreader.settings import CONSENT_VERSION, Settings, app_folder
from heocr_proofreader.store import REMOVED, Store
from heocr_proofreader.window import UI, Api
from heocr_proofreader.workflow import Session
from support import PAGES, all_read, open_madeup, wait_for


@pytest.fixture
def books(tmp_path, monkeypatch):
    """Two books in a library, each with two finished pages that wait to be sent."""
    monkeypatch.setattr(Session, "_donate", lambda self: None)
    settings, stores = Settings(library=str(tmp_path), consent="yes", consent_version=CONSENT_VERSION), []
    for _ in range(2):
        session = open_madeup(tmp_path, settings, public_domain="yes", services=False)
        wait_for(lambda: all_read(session, 2) and all(session.store.text(p) for p in PAGES))
        for page in PAGES[:2]:
            session.edit(page, {"do": "read_page", "revision": session.store.text(page).revision})
        session.close()
        stores.append(session.store)
    assert donation.waiting() == 4 and stores[0].folder != stores[1].folder
    api = Api(settings)
    yield api, stores, settings
    api._stop()


def service(monkeypatch, before=lambda route: None):
    """Stands in for the network; returns the requests that were made."""
    made = []

    def post(route, body, content_type, can_start, etag=None):
        before(route)
        if not can_start():
            return None, None
        made.append(route.rsplit("/", 1)[1])
        return 201, "tag"

    monkeypatch.setattr(donation, "_post", post)
    return made


def send(settings):
    return donation.send_waiting(settings, threading.Event())


def test_its_waiting_pages_are_counted_and_then_not_sent(books, monkeypatch):
    api, (gone, kept), settings = books
    assert api.unsent_pages([gone.folder.name]) == {"count": 2}
    assert api.unsent_pages([gone.folder.name, kept.folder.name]) == {"count": 4}
    assert api.unsent_pages(["אין כזה.heocrbook"]) == {"count": 0} and api.unsent_pages("x") == {"error": "bad_change"}
    assert api.delete_books([gone.folder.name]) == {"removed": 1} and donation.waiting() == 2
    made = service(monkeypatch)
    assert send(settings) == 2 and made == ["scan", "text"] * 2  # the other book's
    assert api.unsent_pages([kept.folder.name]) == {"count": 0} and not list((app_folder() / "donation").iterdir())


@pytest.mark.parametrize("at", ["scan", "text"])
def test_a_page_that_is_being_sent_when_its_book_is_removed(books, monkeypatch, at):
    api, (gone, kept), settings = books
    removed = []

    def remove(route):
        if route.endswith("/" + at) and not removed:
            page = next(p for p in (app_folder() / "donation").glob("*.page") if route.split("/")[-2] in p.name)
            folder = json.loads(page.with_suffix(".book").read_text("utf-8"))["folder"]
            removed.append(folder)
            assert api.delete_books([Store(folder).folder.name]) == {"removed": 1}

    made = service(monkeypatch, remove)
    assert send(settings) == 0 and made == ([] if at == "scan" else ["scan"])  # an image alone is no donation
    assert donation.waiting() == 2
    made.clear()
    assert send(settings) == 2 and made == ["scan", "text"] * 2


def test_a_text_that_was_already_on_its_way_stays_sent(books, monkeypatch):
    api, (gone, kept), settings = books
    sent = []

    def post(route, body, content_type, can_start, etag=None):
        assert can_start()
        if route.endswith("/text") and not sent:  # the whole text is out, and the answer has not come yet
            sent.append(route.split("/")[-2])
            page = next((app_folder() / "donation").glob(f"*{sent[0]}.book"))
            api.delete_books([Store(json.loads(page.read_text("utf-8"))["folder"]).folder.name])
        return 201, "tag"

    monkeypatch.setattr(donation, "_post", post)
    assert send(settings) == 3 and donation.waiting() == 0  # that one and the other book's two
    assert (app_folder() / "donation-sent" / sent[0]).is_file() and not list((app_folder() / "donation").iterdir())


def test_a_stop_right_after_the_book_was_marked_sends_nothing_of_it(books, monkeypatch):
    _, (gone, kept), settings = books
    (gone.folder / REMOVED).touch()
    made = service(monkeypatch)
    assert send(settings) == 2 and len(made) == 4 and donation.waiting() == 0


def test_a_book_that_could_not_be_removed_keeps_its_pages(books, monkeypatch):
    api, (gone, kept), _ = books

    def refused(*_):
        raise PermissionError(13, "refused")

    monkeypatch.setattr(Store, "remove", refused)
    assert api.delete_books([gone.folder.name]) == {"error": "unreadable", "removed": 0} and donation.waiting() == 4


def test_the_question_says_so_in_both_languages():
    strings = json.loads((UI / "strings.json").read_text("utf-8"))
    for language in ("he", "en"):
        assert "{count}" in strings[language]["removeUnsent"] and strings[language]["removeOneUnsent"]
