"""A page that is cut after it was sent: the service would have the same print twice under two IDs, so the halves are not sent."""

import pytest

from heocr_proofreader import donation
from heocr_proofreader.settings import CONSENT_VERSION, Settings, app_folder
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
