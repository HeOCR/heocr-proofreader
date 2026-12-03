"""Who reads what, when; and what the window may ask for. The only code that knows all the parts.

A ``Session`` is one open book. Readings are made in the background: the page the proofreader looks at first, then the next ones
(``AHEAD``), or the whole book when asked. heocr reads one page at a time, the services several. When a reader answers, the page's draft
is made again with what the proofreader already decided left alone. Every change is on disk before the method returns.
"""

from __future__ import annotations

import threading
import time
import traceback
from dataclasses import replace
from pathlib import Path

from heocr_proofreader import editing
from heocr_proofreader.model import PageText, Reading, dump, reading_from_text
from heocr_proofreader.parts import Notify, PageJob, PartError, Parts, Reader
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store, now

AHEAD = 4  # pages read before the proofreader gets there
PAID_AT_ONCE = 3
UNDO = 100
PASTED = "gemini-pasted"


class Session:
    def __init__(self, store: Store, settings: Settings, notify: Notify = lambda event, data: None, parts: Parts | None = None) -> None:
        self.store, self.settings, self.parts = store, settings, parts or Parts()
        self._notify = notify
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._closing = threading.Event()
        self._local: list[Reader] = list(self.parts.reading.local_readers())
        self._services: list[Reader] = list(self.parts.services.service_readers())
        self._current = 0  # index of the page the proofreader looks at
        self._all = False  # "read the whole book"
        self._busy: set[tuple[str, str]] = set()  # (page, reader) being read now
        self._held = 0.0  # dollars of the paid readings being made now
        self._tried: set[tuple[str, str]] = set()  # failed in this session: asked again only by read_again
        self._undo: dict[str, list[PageText]] = {}
        self._threads = [threading.Thread(target=self._work, args=(False,), daemon=True)]
        self._threads += [threading.Thread(target=self._work, args=(True,), daemon=True) for _ in range(PAID_AT_ONCE)]
        self._threads.append(threading.Thread(target=self._donate, daemon=True))
        for thread in self._threads:
            thread.start()

    def close(self, wait: float = 10.0) -> None:
        self._closing.set()
        with self._wake:
            self._wake.notify_all()
        until = time.monotonic() + wait
        for thread in self._threads:
            thread.join(max(0.0, until - time.monotonic()))

    # -- what the window shows ---------------------------------------------------------------------

    def book_view(self) -> dict:
        """The book, every page's state and how many places it still has to check, and what the services cost."""
        book = self.store.book()
        pages = []
        for page in book.pages:
            text = self.store.text(page)
            marks = [t.mark for t in text.tokens()] if text else []
            pages.append({**dump(self.store.page(page)), "strong": marks.count("strong"), "soft": marks.count("soft")})
        return {**dump(book), "pages": pages, "spent_usd": round(self.store.spent(), 4), "reading_all": self._all,
                "readers": [{"id": r.id, "family": r.family, "paid": r.paid, "ready": r.ready()} for r in self._local + self._services]}

    def page_view(self, page: str) -> dict:
        """One page: its text with all choices and marks, and how each reader did."""
        text = self.store.text(page)
        with self._lock:
            busy = [r for p, r in self._busy if p == page]
            undo = bool(self._undo.get(page))
        readings = [{"reader": r.reader, "family": r.family, "status": r.status, "reason": r.reason, "cost_usd": r.cost_usd, "seconds": r.seconds}
                    for r in self.store.readings(page).values()]
        return {"page": dump(self.store.page(page)), "text": dump(text) if text else None, "readings": readings, "busy": busy, "undo": undo}

    def scan(self, page: str) -> Path:
        return self.parts.intake.prepare_scan(self.store, page)

    def line_choices(self, page: str, line: str) -> list[dict]:
        text = self._text(page)
        return dump(self.parts.deciding.line_choices(text, line, self._good(page)))

    def next_place(self, page: str, after: str | None = None, strong_only: bool = False) -> dict | None:
        """The next place to check, on this page or a later one that has a draft: {"page", "token"}."""
        marks = ("strong",) if strong_only else ("strong", "soft")
        pages = self.store.book().pages
        for at in pages[pages.index(page):]:
            text = self.store.text(at)
            found = editing.next_place(text, after if at == page else None, marks) if text else None
            if found:
                return {"page": at, "token": found}
        return None

    # -- what the proofreader does -----------------------------------------------------------------

    def set_book(self, **changes) -> dict:
        self.store.change_book(**changes)
        with self._wake:
            self._tried.clear()
            self._wake.notify_all()
        return self.book_view()

    def show(self, page: str) -> dict:
        """The proofreader looks at this page: it and the next ones are read first."""
        with self._wake:
            self._current = self.store.book().pages.index(page)
            self._wake.notify_all()
        return self.page_view(page)

    def read_all(self, on: bool = True) -> None:
        with self._wake:
            self._all = on
            self._wake.notify_all()

    def read_again(self, page: str, reader: str) -> None:
        """Ask a reader for this page again: after a failure, a new key or new instructions."""
        with self._wake:
            self._tried.discard((page, reader))
            (self.store.page_folder(page) / "readings" / f"{reader}.json").unlink(missing_ok=True)
            self._wake.notify_all()

    def edit(self, page: str, change: dict) -> dict:
        """One change (``editing.apply``), or {"do": "line", "line", "text"}, or {"do": "undo"}."""
        with self._lock:
            text = self._text(page)
            if change.get("do") == "undo":
                if not self._undo.get(page):
                    return self.page_view(page)
                new = replace(self._undo[page].pop(), revision=text.revision)
            else:
                new = (self.parts.deciding.replace_line(text, change["line"], change["text"]) if change.get("do") == "line"
                       else editing.apply(text, change))
                self._undo[page] = (self._undo.get(page, []) + [text])[-UNDO:]
            self.store.save_text(new, change)
            if self.store.page(page).state != "open":
                self.store.change_page(page, state="open")
            return self.page_view(page)

    def paste(self, text: str, page: str | None = None) -> dict:
        """Text copied from Gemini, for one page or (``page=None``) for the whole book: {"pages", "left", "unsure"}."""
        self.store.save_pasted(text)
        if page is not None:
            found = {"pages": {page: text}, "left": [], "unsure": []}
        else:
            pages = [(p, r) for p in self.store.book().pages for r in self._heocr(p)]
            if not pages:
                raise PartError("read_first")  # heocr has to read the pages before a book can be matched to them
            cut = self.parts.deciding.split_pasted(text, pages)
            found = {"pages": cut.pages, "left": cut.left, "unsure": cut.unsure}
        for at, part in found["pages"].items():
            self._save(at, replace(reading_from_text(part, PASTED, "gemini"), created=now()))
        return {"pages": list(found["pages"]), "left": found["left"], "unsure": found["unsure"]}

    def done(self, page: str) -> str | None:
        """"Page done". Returns the next page, or None after the last."""
        with self._lock:
            before = self.store.page(page).state
            text = self._text(page)
            first = not (self.store.page_folder(page) / "text.done.json").is_file()
            self.store.keep_done(page)
            self.store.change_page(page, state="done")
            if first:  # a page teaches once
                kind = self._print(page)
                self.store.save_weights(self.parts.deciding.learn(self.store.weights(), kind, self._good(page), text))
            if before != "done":
                self.parts.donation.page_done(self.store, page, self.settings)
            self._wake.notify_all()
        pages = self.store.book().pages
        at = pages.index(page) + 1
        return pages[at] if at < len(pages) else None

    def set_split(self, source_index: int, at: float | None, rotation: int | None = None) -> list[str]:
        with self._wake:
            pages = self.parts.intake.set_split(self.store, source_index, at, rotation)
            self._wake.notify_all()
            return pages

    def export(self, target: str | Path) -> dict:
        return self.parts.export.export_docx(self.store, Path(target))

    # -- helpers -----------------------------------------------------------------------------------

    def _text(self, page: str) -> PageText:
        text = self.store.text(page)
        if text is None:
            raise PartError("not_read_yet", page)
        return text

    def _print(self, page: str) -> str:
        return self.store.page(page).print or self.store.book().print

    def _good(self, page: str) -> dict[str, Reading]:
        return {name: r for name, r in self.store.readings(page).items() if r.status == "ok"}

    def _heocr(self, page: str) -> list[Reading]:
        good = [r for r in self._good(page).values() if r.family == "heocr"]
        return good[:1]

    # -- the readers at work -----------------------------------------------------------------------

    def _wanted(self, page: str, reader: Reader, book) -> bool:
        if (page, reader.id) in self._busy or (page, reader.id) in self._tried or reader.ready():
            return False
        if reader.family != "heocr" and reader.family not in book.families:
            return False
        done = self.store.page_folder(page) / "readings"
        if (done / f"{reader.id}.json").is_file():
            return False
        if reader.family == "gemini" and (done / f"{PASTED}.json").is_file() and not book.api_despite_paste:
            return False
        return self.store.page(page).state != "done"

    def _next_job(self, paid: bool) -> tuple[str, Reader] | None:
        book = self.store.book()
        here = min(self._current, max(0, len(book.pages) - 1))
        near = list(range(here, min(len(book.pages), here + 1 + AHEAD)))
        order = near + ([i for i in range(len(book.pages)) if i not in near] if self._all else [])
        for at in order:
            for reader in self._services if paid else self._local:
                if self._wanted(book.pages[at], reader, book):
                    return book.pages[at], reader
        return None

    def _work(self, paid: bool) -> None:
        while not self._closing.is_set():
            with self._wake:
                job = self._next_job(paid)
                if job is None:
                    self._wake.wait(30)
                    continue
                self._busy.add((job[0], job[1].id))
            try:
                self._read(*job)
            except Exception:  # noqa: BLE001 - a reader's bug must not stop the others
                traceback.print_exc()
                self._save(job[0], Reading(reader=job[1].id, family=job[1].family, status="failed", reason="bug", created=now()))
            finally:
                with self._wake:
                    self._busy.discard((job[0], job[1].id))
                    self._wake.notify_all()
                self._notify("page", {"page": job[0]})

    def _read(self, page: str, reader: Reader) -> None:
        if self.store.page(page).state == "new":
            self.store.change_page(page, state="reading")
        self._notify("page", {"page": page})
        book = self.store.book()
        job = PageJob(page=page, scan=self.scan(page), print=self._print(page), instructions=book.instructions)
        most = reader.estimate(job) if reader.paid else 0.0
        with self._lock:
            if most and self.store.spent() + self._held + most > book.cap_usd:
                over = True
            else:
                over, self._held = False, self._held + most
        if over:
            self._tried.add((page, reader.id))  # no file: it is asked again when the cap is raised
            self._notify("over_cap", {"page": page, "reader": reader.id})
            return
        try:
            started = time.monotonic()
            reading = reader.read(job, self._closing)
            if self._closing.is_set() and reading.status != "ok":
                return
            reading = replace(reading, seconds=round(time.monotonic() - started, 1), created=reading.created or now())
            if reading.cost_usd:
                self.store.add_cost(reader.id, page, reading.cost_usd)
        finally:
            with self._lock:
                self._held -= most
        self._save(page, reading)

    def _save(self, page: str, reading: Reading) -> None:
        """Keep a reading, and make the page's draft again."""
        with self._lock:
            if page not in self.store.book().pages:  # the spread was cut elsewhere while this was read
                return
            self.store.save_reading(page, reading)
            if reading.status != "ok":
                self._tried.add((page, reading.reader))
            state = self.store.page(page).state
            good = self._good(page)
            if good and state != "done":
                draft = self.parts.deciding.decide(page, good, self._print(page), self.store.weights(), self.store.text(page))
                draft.readings = sorted(good)
                self.store.save_text(draft)
                self._undo.pop(page, None)  # the steps before belong to a draft that is gone
                if state in ("new", "reading"):
                    self.store.change_page(page, state="ready")
        self._notify("page", {"page": page})

    def _donate(self) -> None:
        while not self._closing.is_set():
            try:
                self.parts.donation.send_waiting(self.settings, self._closing)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            with self._wake:
                self._wake.wait(60)
