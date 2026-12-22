"""A book that is under copyright and published with permission: its pages are never donated, whatever was answered before."""

from heocr_proofreader import donation
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from support import PAGES, open_madeup, wait_for


def finished(folder, **book):
    """The made-up book with its first page finished, by someone who agreed to donate."""
    session = open_madeup(folder, Settings(consent="yes", consent_version=CONSENT_VERSION), **book)
    session.show(PAGES[0])
    wait_for(lambda: session.store.page(PAGES[0]).state == "ready")
    session.done(PAGES[0])
    return session


def test_a_book_starts_as_unknown_and_neither_that_nor_no_is_donated(tmp_path):
    session = finished(tmp_path)
    try:
        assert session.store.book().public_domain == "unknown"
        assert donation.waiting() == 0
        session.set_book(public_domain="no")
        assert donation.waiting() == 0 and donation.finished_pages([session.store]) == []
    finally:
        session.close()


def test_pages_waiting_to_be_sent_are_taken_back_when_the_answer_is_no_longer_yes(tmp_path):
    for answer in ("no", "unknown"):
        session = finished(tmp_path / answer, public_domain="yes")
        try:
            assert donation.waiting() == 1
            session.set_book(scan_from="ארון ישן")  # another detail: the page goes on waiting
            assert donation.waiting() == 1
            session.set_book(public_domain=answer)
            assert donation.waiting() == 0
            assert donation.finished_pages([session.store]) == []
            session.set_book(public_domain="yes")  # a slip put right: the page can be sent, when the person asks
            assert donation.finished_pages([session.store]) == [(session.store, PAGES[0])]
        finally:
            session.close()
