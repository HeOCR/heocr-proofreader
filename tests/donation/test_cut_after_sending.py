"""A page that is cut after it was sent: the service would have the same print twice under two IDs, so the halves are not sent."""

import json
import threading

import pytest

from heocr_proofreader import donation
from heocr_proofreader.settings import CONSENT_VERSION, Settings, app_folder
from heocr_proofreader.workflow import Session
from support import PAGES, all_read, open_madeup, wait_for


def finish(session, page):
    session.edit(page, {"do": "read_page", "revision": session.store.text(page).revision})


@pytest.fixture
def session(tmp_path):
    session = open_madeup(tmp_path, Settings(consent="yes", consent_version=CONSENT_VERSION), public_domain="yes", services=False)
    wait_for(lambda: all_read(session, 2) and all(session.store.text(p) for p in PAGES))
    yield session
    session.close()


def send_all():
    """As if the service had taken every waiting page."""
    folder = app_folder() / "donation-sent"
    folder.mkdir(parents=True, exist_ok=True)
    for page in (app_folder() / "donation").glob("*.page"):
        (folder / page.stem.split("-", 1)[1]).touch()
        page.unlink()


@pytest.mark.parametrize("sent", [False, True])
def test_only_a_page_that_was_not_sent_is_sent_as_its_new_pages(session, sent):
    store = session.store
    for page in PAGES[:2]:
        finish(session, page)
    assert donation.waiting() == 2
    if sent:
        send_all()
    whole, = session.set_split(0, None)
    halves = session.set_split(0, .5)
    for page in halves:
        if store.page(page).state != "done":
            finish(session, page)  # also by hand
    assert donation.waiting() == (0 if sent else 2) and donation.donated_pages(store) == (2 if sent else 0)
    assert donation.finished_pages([store]) == []
    assert len(donation.pending_pages([store])) == (0 if sent else 2)
    assert whole not in store.book().pages


def test_after_the_cut_is_taken_back_a_correction_replaces_what_was_sent(session):
    for page in PAGES[:2]:
        finish(session, page)
    idents = {p.stem for p in (app_folder() / "donation").glob("*.page")}
    send_all()
    whole, = session.set_split(0, None)
    session.undo_split(whole)
    assert {p.stem for p in (app_folder() / "donation").glob("*.page")} <= idents
    finish(session, PAGES[0]) if session.store.page(PAGES[0]).state != "done" else None
    assert {p.stem for p in (app_folder() / "donation").glob("*.page")} <= idents


class Service:
    """Stands in for the network: what was sent, and what happens at each request."""

    def __init__(self, monkeypatch, before=lambda route: None):
        self.routes = []

        def post(route, body, content_type, can_start, etag=None):
            before(route)
            if not can_start():
                return None, None
            self.routes.append(route.rsplit("/", 1)[1])
            return 201, "tag"

        monkeypatch.setattr(donation, "_post", post)

    def send(self, session):
        self.routes.clear()
        donation.send_waiting(session.settings, threading.Event())
        return self.routes


@pytest.fixture
def quiet(monkeypatch):
    """Nothing is sent unless the test sends it."""
    monkeypatch.setattr(Session, "_donate", lambda self: None)


@pytest.fixture
def waiting(quiet, session):
    """The first two pages are finished and wait to be sent."""
    for page in PAGES[:2]:
        finish(session, page)
    assert donation.waiting() == 2
    return session


def test_a_page_that_left_its_book_just_before_the_app_stopped_is_not_sent(waiting, monkeypatch):
    monkeypatch.setattr(Session, "_donate_again", lambda *a: None)  # stopped between the book and the queue
    waiting.set_split(0, None)
    assert donation.waiting() == 2
    assert Service(monkeypatch).send(waiting) == [] and donation.waiting() == 0
    assert not list((app_folder() / "donation").iterdir())
    assert len(donation.finished_pages([waiting.store])) == 1  # the joined page can be sent when the person asks


def test_a_page_that_is_cut_between_its_image_and_its_text_is_not_sent(waiting, monkeypatch):
    def cut(route):
        if route.endswith("/text") and len(waiting.store.book().pages) == 3:
            waiting.set_split(0, None)

    service = Service(monkeypatch, cut)
    assert service.send(waiting) == ["scan"] and donation.donated_pages(waiting.store) == 0
    assert service.send(waiting) == ["scan", "text"] and donation.waiting() == 0  # the joined page alone


@pytest.mark.parametrize("why", ["missing", "damaged", "unknown", "another"])
def test_while_the_book_cannot_be_asked_its_pages_wait(waiting, monkeypatch, why):
    path = waiting.store.folder / "book.json"
    kept = path.read_bytes()
    if why == "missing":
        path.unlink()
    elif why == "damaged":
        path.write_bytes(kept[:len(kept) // 2])
    else:
        found = json.loads(kept)
        found.update({"public_domain": "unknown"} if why == "unknown" else {"id": "0" * 16})
        path.write_text(json.dumps(found), "utf-8")
    service = Service(monkeypatch)
    assert service.send(waiting) == [] and donation.waiting() == 2
    path.write_bytes(kept)
    assert service.send(waiting) == ["scan", "text"] * 2 and donation.waiting() == 0


@pytest.mark.parametrize("old", [False, True], ids=["moved", "queued by an older version"])
def test_a_book_is_found_again_in_the_library(waiting, monkeypatch, old):
    folder = waiting.store.folder
    waiting.settings.library = str(folder.parent)
    service = Service(monkeypatch)
    if old:
        for path in (app_folder() / "donation").glob("*.book"):
            path.unlink()
    else:
        waiting.close()
        away = folder.with_name("במקום אחר")
        folder.rename(away)
        assert service.send(waiting) == [] and donation.waiting() == 2
        away.rename(folder.with_name("שם אחר.heocrbook"))
    assert service.send(waiting) == ["scan", "text"] * 2 and donation.waiting() == 0
    if not old:
        folder.with_name("שם אחר.heocrbook").rename(folder)


def test_where_the_book_is_stays_on_this_computer(waiting, monkeypatch):
    bodies = []
    monkeypatch.setattr(donation, "_post", lambda route, body, *rest: bodies.append(body) or (201, "tag"))
    donation.send_waiting(waiting.settings, threading.Event())
    assert len(bodies) == 4 and not [b for b in bodies if waiting.store.folder.name.encode() in b or waiting.store.book().id.encode() in b]
    for page in PAGES[:2]:
        donation.page_done(waiting.store, page, waiting.settings)
    assert donation.waiting() == 2
    donation.forget()  # a no takes back all of it
    assert not list((app_folder() / "donation").iterdir())
