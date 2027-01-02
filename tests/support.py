"""For every part's tests: the made-up book, and readers that answer from its files. Not to be changed by a part."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from heocr_proofreader import deciding, donation, export, intake
from heocr_proofreader.model import Line, Reading, load
from heocr_proofreader.parts import PageJob, Parts
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session

MADEUP = Path(__file__).resolve().parent / "madeup"
SCANS = [MADEUP / "scans" / "1.png", MADEUP / "scans" / "2.png"]
PAGES = ["p0001r", "p0001l", "p0002"]


def truth() -> dict[str, list[Line]]:
    """page id -> the lines as printed, with every word's place."""
    return {page: load(list[Line], lines) for page, lines in json.loads((MADEUP / "truth.json").read_text("utf-8")).items()}


def canned(reader: str, page: str) -> Reading:
    return load(Reading, json.loads((MADEUP / "readings" / reader / f"{page}.json").read_text("utf-8")))


class Canned:
    """A reader that answers from tests/madeup/readings."""

    def __init__(self, id: str, family: str, paid: bool = False, seconds: float = 0.0, ready: str = "") -> None:
        self.id, self.family, self.paid, self.seconds, self._ready = id, family, paid, seconds, ready
        self.asked: list[PageJob] = []

    def ready(self) -> str:
        return self._ready

    def estimate(self, job: PageJob) -> float:
        return 0.03 if self.paid else 0.0

    def read(self, job: PageJob, cancel: threading.Event) -> Reading:
        self.asked.append(job)
        cancel.wait(self.seconds)
        return canned(self.id, job.page)


def quiet_donation() -> SimpleNamespace:
    """The app's own donation, but nothing is ever sent: no test may reach the real address."""
    return SimpleNamespace(page_done=donation.page_done, page_reopened=donation.page_reopened, waiting=donation.waiting, unsent=donation.unsent, book_removed=donation.book_removed, forget=donation.forget, send_waiting=lambda settings, cancel: 0,
                           finished_pages=donation.finished_pages, queue_finished=donation.queue_finished, status=donation.status,
                           pending_pages=donation.pending_pages)


def parts(services: bool = True, **replace) -> Parts:
    """The app's own parts, with canned readers in place of heocr and the services."""
    local = [Canned("heocr-n2", "heocr"), Canned("heocr", "heocr")]
    paid = [Canned("gemini", "gemini", True), Canned("claude", "claude", True)] if services else []
    used = {"intake": intake, "deciding": deciding, "export": export, "donation": quiet_donation(),
            "reading": SimpleNamespace(local_readers=lambda: local), "services": SimpleNamespace(service_readers=lambda: paid)}
    return Parts(**{**used, **replace})


def open_madeup(folder: Path, settings: Settings | None = None, families: tuple[str, ...] = ("heocr",), services: bool = True, local: bool = True, **book) -> Session:
    """The made-up book, opened in ``folder`` with canned readers; with ``local=False``, without heocr's."""
    store = intake.create_book(SCANS, folder, "ספר לדוגמה")
    store.change_book(families=list(families), **book)
    used = {} if local else {"reading": SimpleNamespace(local_readers=lambda: [])}
    return Session(store, settings or Settings(), parts=parts(services, **used))


def wait_for(what, seconds: float = 20.0) -> None:
    until = time.monotonic() + seconds
    while not what():
        if time.monotonic() > until:
            raise AssertionError("it did not happen in time")
        time.sleep(0.01)


def all_read(session: Session, readers: int) -> bool:
    return all(len(session.store.readings(p)) >= readers for p in session.store.book().pages)


__all__ = ["MADEUP", "PAGES", "SCANS", "Canned", "Store", "all_read", "canned", "open_madeup", "parts", "truth", "wait_for"]
