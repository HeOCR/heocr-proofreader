"""Who reads what, when; and what the window may ask for. The only code that knows all the parts.

A ``Session`` is one open book. Readings are made in the background: the page the proofreader looks at first, then the next ones
(``AHEAD``), or the whole book when asked. Each local reader reads one page at a time. When a reader answers, the page's draft
is made again with what the proofreader already decided left alone. Every change is on disk before the method returns.
"""

from __future__ import annotations

import difflib
import re
import threading
import time
import traceback
from bisect import bisect_left
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from heocr_proofreader import editing, imported, pictures, recut, typed_pages, typed_word, typed_words
from heocr_proofreader.deciding._margin import folio_value, observed_folio
from heocr_proofreader.export._untyped import has_words, numbers, worked_on
from heocr_proofreader.export._paragraphs import BODY_KINDS, continues_page, printed_body
from heocr_proofreader.export._benyehuda import mixed
from heocr_proofreader.export._verse import printed_rows
from heocr_proofreader.intake import corrected
from heocr_proofreader.model import SCHEMA, Book, Page, PageText, Reading, Token, Weights, dump, keep_newer, reading_from_text
from heocr_proofreader.parts import Notify, PageJob, PartError, Parts, Progress, Reader
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from heocr_proofreader.store import PageGone, StaleText, Store, now

AHEAD = 4  # pages read before the proofreader gets there
RETRY = 5  # seconds before a reader looks again after a file could not be read or written
PAID_AT_ONCE = 3
UNDO = 100
PASTED = "gemini-pasted"
_STEPS = ("_undo", "_undo_votes", "_undo_revision", "_redo", "_redo_revision")  # a page's steps back, in ``Session``
READY = 2.0  # seconds for which a reader's "ready" is remembered: the keychain isn't asked for every page


def _unseen(text: PageText | None) -> tuple:
    """The text without what changes when somebody only looks at it or takes their own step back."""
    if text is None:
        return ()
    lines = [replace(line, tokens=[replace(token, looked=False) for token in line.tokens]) for line in text.lines]
    # Compare at the precision used on disk, including newly calculated boxes.
    return dump(lines), dump(text.notes), dump(text.pictures)


@dataclass
class _Recut:
    """A cut of pages somebody had worked on, or their joining."""

    old: list[str]
    new: list[str]
    texts: dict[str, tuple]  # text and reference as prepared, before another window can edit them
    steps: dict[str, dict]  # the old pages' own steps back
    pending: list[str]  # the second pass before


@dataclass
class _FinishUndo:
    page: Page
    snapshot: PageText | None
    learning: Weights | None = None


class _ReviewExport:
    """The book as the proofreader sees it now, repeat choices included, for an export to write from. All pages are as they
    were when it began. The book is let go between pages, so the person can work on while the file is made: a page about to change
    is taken first (``Session._about_to_change``), and the choices made until then are the ones repeated.

    ``progress`` is called with the part done, 0 to 1, page by page. What it raises ends the export before a file is written."""

    def __init__(self, session, pages: tuple[int, int] | None = None, progress: Callable[[float], None] | None = None,
                 pictures: bool = False):
        self._session, self._progress = session, progress
        self._book = session.store.book()
        self.all_pages = self._book.pages  # for the page number of a picture: also those that are not exported
        if pages is not None:  # only pages first to last (1 = the first page of the book): the book as the export sees it
            first, last = pages
            self._book = replace(self._book, pages=self._book.pages[first - 1:last])
        self._pages: dict[str, tuple[Page, PageText | None]] = {}
        self._scans: set[str] = set()  # the pages that have a scan to cut pictures from
        self._pictures = pictures
        self._steps, self._step = max(1, len(self._book.pages) * (2 if pictures else 1)), 0
        with session._lock:
            session._repeat_answers(self._book.pages[0]) if self._book.pages else None  # finds the choices of the whole book
            self._choices = dict(session._repeat_sources or {})
            self._cuts = dict(session._cut)
            session._exports.append(self)
        try:
            for page in self._book.pages:
                self.take(page)
                self._went_on()
                if self._pictures and self._pages[page][1] is None:
                    self._went_on()  # a page without a draft has no scan step in the exporter
                session._closing.wait(.002)  # whoever waits for the book goes first
        finally:
            with session._lock:
                session._exports.remove(self)
        self.complete()

    def take(self, page: str) -> None:
        session = self._session
        with session._lock:
            if page in self._pages or page not in self._book.pages:
                return
            self._same_cut(page)
            self._pages[page] = session.store.page(page), None  # taken, also for a draft that _reviewed makes
            self._pages[page] = self._pages[page][0], _for_export(session._reviewed(page, self._choices))
            if self._pictures and session.store.scan(page).is_file():
                self._scans.add(page)

    def _same_cut(self, page: str) -> None:
        if self._cuts.get(page, 0) != self._session._cut.get(page, 0):
            raise PartError("bad_change", "cut")

    def complete(self) -> None:
        """Raises when the file can't be the book as it was: a scan was cut again meanwhile, or the book was removed."""
        with self._session._lock:
            for page in self._book.pages:
                self._same_cut(page)
        for page in self._scans:
            if not self._session.store.scan(page).is_file():
                raise FileNotFoundError(self._session.store.scan(page))

    def _went_on(self) -> None:
        self._step += 1
        if self._progress is not None:
            self._progress(min(1.0, self._step / self._steps))

    def book(self) -> Book:
        return self._book

    def page(self, page: str) -> Page:
        return self._pages[page][0]

    def text(self, page: str) -> PageText | None:
        return self._pages[page][1]

    def any_text(self, page: str) -> PageText | None:
        return self._session.store.text(page)

    def scan(self, page: str) -> Path:
        """Check this scan now and the full snapshot at the end, even when the last progress callback edits the book."""
        self._went_on()
        if self._step == self._steps:
            self.complete()
        else:
            with self._session._lock:
                self._same_cut(page)
        path = self._session.store.scan(page)
        if page in self._scans and not path.is_file():
            raise FileNotFoundError(path)
        return path


def _for_export(text: PageText | None) -> PageText | None:
    """The other readings of a word count only for one of Hebrew and foreign letters, and a long book has very many."""
    for token in text.tokens() if text else ():
        if token.choices and not mixed(token.text):
            token.choices = []
    return text


def set_consent(settings: Settings, consent: str, parts: Parts | None = None) -> None:
    """The person's answer about donating, at the start or later, with or without an open book. "no" deletes what waits at once."""
    if consent not in ("yes", "no"):
        raise PartError("bad_change", "consent")
    version = CONSENT_VERSION if consent == "yes" else 0
    if consent == "yes":
        # on disk first: a yes counts only when it's kept
        replace(settings, consent=consent, consent_version=version, consent_reasked=True).save()
    settings.consent, settings.consent_version, settings.consent_reasked = consent, version, True
    if consent == "no":
        try:
            settings.save()
        finally:
            (parts or Parts()).donation.forget()


def _copy_word(token: Token, selected: str) -> Token:
    return replace(token) if token.mark or token.id == selected else token


def _keep_looked(current: PageText, new: PageText) -> PageText:
    """Visits recorded since ``new`` was saved stay recorded when undo or redo puts it back."""
    looked = {(token.id, token.text, token.why) for token in current.tokens() if token.looked}
    for token in new.tokens():
        if (token.id, token.text, token.why) in looked:
            token.looked = True
    return new


def _without_local_markup(text: PageText) -> PageText:
    """Private comments and Word borders belong to the local snapshot only."""
    return replace(text, notes=[], lines=[replace(line, frame="", frame_align="start") for line in text.lines])


def _window_word(token: Token) -> dict:
    # The transcript needs display fields. Its review metadata is sent separately.
    word = {"id": token.id, "text": token.text, "mark": token.mark}
    for field in ("why", "settled_by", "review_source", "box", "choices", "sup"):
        if value := getattr(token, field):
            word[field] = dump(value)
    if token.by == "user":
        word["by"] = token.by
    if kind := imported.difference(token):
        word["difference"] = kind
    return word


def _window_text(text: PageText) -> dict:
    return {
        "revision": text.revision, "notes": dump(text.notes), "pictures": dump(text.pictures),
        "lines": [
            {"id": line.id, "kind": line.kind, "by": line.by, "paragraph": line.paragraph,
             "box": dump(line.box), "starts": line.starts,
             **({"frame": line.frame, "frame_align": line.frame_align} if line.frame else {}),
             "tokens": [_window_word(token) for token in line.tokens]}
            for line in text.lines
        ],
    }


def _full_text(text: PageText) -> dict:
    """Every field of the text, and the kind of each small difference, as in ``_window_text``."""
    full = dump(text)
    for line, shown in zip(text.lines, full["lines"]):
        for token, word in zip(line.tokens, shown["tokens"]):
            if kind := imported.difference(token):
                word["difference"] = kind
    return full


class Session:
    def __init__(self, store: Store, settings: Settings, notify: Notify = lambda event, data: None, parts: Parts | None = None) -> None:
        self.store, self.settings, self.parts = store, settings, parts or Parts()
        self._notify = notify
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._closing = threading.Event()
        self._laying = threading.Lock()  # one typed file, or one way of marking it, is laid over the book at a time
        self._remarks = 0
        self._to_lay: dict[str, bool] = dict.fromkeys(*store.laying())  # pages waiting for the typed text; True: imported now, False: marked anew
        if not self._to_lay and store.has_transcription() and store.laid_marks() != self._marks_now():
            self._to_lay = {page: False for page in store.book().pages if store.transcription(page) is not None}
        self._local: list[Reader] = list(self.parts.reading.local_readers())
        self._services: list[Reader] = list(self.parts.services.service_readers())
        self._started = now()  # this working session, for the history of finished pages
        self._second_pass = store.second_pass()
        self._current = 0  # index of the page the proofreader looks at
        self._visible: str | None = None
        self._visible_weights = Weights()
        self._weight_generation = 0
        self._voting: str | None = None
        self._revotes = dict.fromkeys(store.book().pages) if (store.folder / 'weights.json').is_file() else {}
        self._all = False  # "read the whole book"
        self._review_read: set[str] | None = None  # pages a local reader has answered, while a typed file waits to be laid
        if (review := store.review()) is not None and not review.get("laid") and store.review_file() is not None:
            self._all = True  # a book opened for review is read whole, so the typed file can be laid over it
            self._review_read = {page for page in store.book().pages
                                 if any(r.family == "heocr" for r in store.readings(page).values())}
        self._busy: set[tuple[str, str]] = set()  # (page, reader) being read now
        self._progress: dict[tuple[str, str], dict] = {}  # and how far each of them is, once it has said so
        self._held = 0.0  # dollars of the paid readings being made now
        self._left_out: set[str] = set()  # pages a newer version saved, where a reading of this session found no place (``_draft``)
        self._tried: set[tuple[str, str]] = set()  # failed in this session: asked again only by read_again
        self._undo: dict[str, list[tuple[PageText, _FinishUndo | None]]] = {}
        self._undo_votes: dict[str, PageText] = {}
        self._undo_revision: dict[str, int] = {}
        # What undo took back, to put again; it holds while the page is as the last undo or redo left it.
        self._redo: dict[str, list[PageText]] = {}
        self._redo_revision: dict[str, int] = {}
        self._repeat_sources: dict[str, dict[str, str]] | None = None
        self._related_sources: dict[str, dict[str, set[tuple[str, str]]]] = {}
        self._other_pages: list[str] | None = None  # pages that also have a text from another computer
        self.keep_unpointed = False
        self._searches = 0
        self._counts: dict[str, tuple] = {}  # what each page has to check, and what that was counted from
        self._exports: list[_ReviewExport] = []  # files being made that have not taken all their pages yet
        self._recuts: dict[int, list[_Recut]] = {}  # source page -> its cuts that kept somebody's work, to take back
        self._cut: dict[str, int] = {}  # how often a page was cut anew in this session: an answer for the old cut is thrown away
        self._scans = threading.RLock()  # scans are made, and pages cut, one at a time
        self._ready: dict[str, tuple[float, str]] = {}
        self._threads = [threading.Thread(target=self._work, args=([reader],), daemon=True) for reader in self._local]
        self._threads += [threading.Thread(target=self._work, args=(self._services,), daemon=True) for _ in range(PAID_AT_ONCE)]
        self._threads.append(threading.Thread(target=self._refresh_votes, daemon=True))
        self._threads.append(threading.Thread(target=self._prepare_next_scan, daemon=True))
        self._threads.append(threading.Thread(target=self._donate, daemon=True))
        self._threads.append(threading.Thread(target=self._count_pages, daemon=True))
        if self._review_read is not None and len(self._review_read) >= len(store.book().pages):
            self._review_read = None  # read before the app was closed: lay it over now
            self._threads.append(threading.Thread(target=self._lay_waiting, daemon=True))
        elif self._review_read is None and (self._to_lay or self._match_waits()):
            self._threads.append(threading.Thread(target=self._lay_rest, daemon=True))
        for thread in self._threads:
            thread.start()

    def close(self, wait: float = 10.0) -> None:
        self._closing.set()
        with self._wake:
            self._wake.notify_all()
        until = time.monotonic() + wait
        for thread in self._threads:
            thread.join(max(0.0, until - time.monotonic()))
        if self._laying.acquire(timeout=max(0.0, until - time.monotonic())):  # a page being laid is finished; the rest waits on disk
            self._laying.release()

    # -- what the window shows ---------------------------------------------------------------------

    def book_view(self, count: bool = True) -> dict:
        """The book, every page's state and how many places it still has to check, and what the services cost.

        Without ``count`` no page's text is read: a page not counted yet has "counted": False and zeros. Texts from another
        computer are not looked for either: the window is told of them a moment later (``_look_for_other_texts``)."""
        book = self.store.book()
        pages, match = [], self.typed_match()
        laid = self.store.has_transcription() and not (match and match["waits"])
        for page in book.pages:
            with self._lock:
                record = self.store.page(page)
                counts, empty = dict(self._page_counts(record, count)), self._read_and_empty(record)
                words = counts.pop("words", not empty and record.state != "done")  # a page with no draft: not read yet
                untyped = laid and words and not self.store.is_typed(page)
                pages.append({**dump(record), **counts, "empty": empty, "untyped": untyped})
        # Reuse the authoritative states we just read. Listing a library never migrates a book.
        self.store.sync_progress()
        return {**dump(book), "pages": pages, "second_pass": self._second_pass,
                "spent_usd": round(self.store.spent(), 4), "reading_all": self._all,
                "typed_file": self.store.has_typed_file(), "typed_match": match, "review": self.review_view(),
                "reference": self.store.has_reference(), "other_texts": self._other_texts() if count else self._other_pages or [],
                "late_texts": self._late_texts() if count else [],
                "readers": [{"id": r.id, "family": r.family, "paid": r.paid, "ready": r.ready()} for r in self._local + self._services]}

    def _read_and_empty(self, record: Page) -> bool:
        """A reader read the page and found no text on it: it has no draft, and its state stays "reading"."""
        return (record.state == "reading" and self.store.text_stamp(record.id) is None
                and any(reading.status == "empty" for reading in self.store.readings(record.id).values()))

    def _other_texts(self) -> list[str]:
        if self._other_pages is None:  # looked for once: a page that is shown looks again for itself
            self._other_pages = self.store.pages_with_other_text()
        return self._other_pages

    def _late_texts(self) -> list[dict]:
        """Corrections from another computer for a page that was cut or joined here meanwhile (``Store.late_texts``), and the
        pages that are in its place now."""
        late = self.store.late_texts()
        pages, same_scan = (self.store.book().pages, self.store.same_scan()) if late else ([], {})
        return [{"page": page, "mark": mark, "now": [p for p in pages if p in same_scan.get(page, ())]} for page, mark, _ in late]

    def late_text(self, page: str, mark: str) -> dict:
        """One of them, to read: its words, and whether each is missing from the pages that are in its place now."""
        text = next((text for p, m, text in self.store.late_texts() if (p, m) == (page, mark)), None)
        if text is None:
            raise PartError("no_such_place")
        now = next(late["now"] for late in self._late_texts() if (late["page"], late["mark"]) == (page, mark))
        here = Counter(token.text for p in now if (shown := self.store.text(p)) for token in shown.tokens())
        lines = []
        for line in text.lines:
            words = []
            for token in line.tokens:
                if token.text:
                    words.append({"text": token.text, "missing": here[token.text] < 1})
                    here[token.text] -= 1
            if words:
                lines.append(words)
        return {"now": now, "lines": lines, "notes": [note.text for note in text.notes]}

    def settle_late_text(self, page: str, mark: str) -> dict:
        """The person looked at it, and is not told of it again."""
        self.store.settle_late_text(page, mark)
        return self.book_view()

    def keep_text(self, page: str) -> dict:
        """The text shown is the right one; the text from another computer is put aside."""
        with self._lock:
            self.store.settle_other_texts(page)
            return self.page_view(page)

    def set_unpointed(self, keep: bool) -> None:
        with self._lock:
            self.keep_unpointed = keep
            self._counts.clear()

    def _points_view(self, record: Page, text: PageText, *, pointed: bool | None = None,
                     readings: dict[str, Reading] | None = None) -> tuple[PageText, bool]:
        """Only change what needs a look. Keep the stored comparison, repeats and undo snapshots untouched."""
        if record.state == "done" or not (imported.pointed(text) if pointed is None else pointed):
            return text, False
        skip = imported.skippable_points(text)
        if not skip:
            return text, False
        try:
            part = self.store.transcription(text.page)
        except (OSError, ValueError):
            return text, False  # the original is unavailable, so keep every mark
        if not part or not imported.unpointed_page(text, part[0]):
            return text, False
        if not self.keep_unpointed:
            return text, True
        if "heocr" in text.readings and "heocr-n2" in text.readings:
            try:
                skip.update(imported.confirmed_endings(text, self.store.readings(text.page) if readings is None else readings))
            except (OSError, ValueError):
                pass  # without both readings, keep checks on words ending in a sign
        lines = [replace(line, tokens=[replace(t, mark="") if t.id in skip else t for t in line.tokens])
                 for line in text.lines]
        return replace(text, lines=lines), True

    def _page_counts(self, record: Page, count: bool = True) -> dict:
        """A page's places to check. Its text is read again only after it, or a repeated answer that settles a place in it, changed."""
        page, done = record.id, record.state == "done"
        stamp = self.store.text_stamp(page)
        if stamp is None:
            return {"strong": 0, "soft": 0, "reader_family_count": 0}
        known = self._counts.get(page)
        if known and known[0] == (stamp, done) and (not known[1] or known[2] == self._answers_for(page, known[1])):
            return known[3]
        if not count:
            return {"strong": 0, "soft": 0, "reader_family_count": 0, "counted": False}
        text = self._whole_text(page)
        if text is None:
            return {"strong": 0, "soft": 0, "reader_family_count": 0}
        keys = frozenset() if done else frozenset(filter(None, (editing.repeat_key(t) for t in text.tokens() if t.mark and t.by != "user")))
        answers = self._answers_for(page, keys)
        editing.apply_repeats(text, answers)
        if self.keep_unpointed:
            text, _ = self._points_view(record, text)
        counts = {**editing.review_counts(text), "reader_family_count": text.reader_family_count, "compared": imported.compared(text),
                  "words": has_words(text)}
        self._counts[page] = (stamp, done), keys, answers, counts
        counts["notes"] = len(text.notes)  # the proofreader's own
        return counts

    def _answers_for(self, page: str, keys: frozenset) -> dict[str, tuple[str, str]]:
        return {key: value for key, value in self._repeat_answers(page).items() if key in keys} if keys else {}

    def _count_pages(self) -> None:
        """Count a long book's pages behind the window's back, a page at a time, so no action has to wait for all of them."""
        try:
            for page in self.store.book().pages:
                with self._wake:
                    self._wake.wait_for(lambda: not self._searches or self._closing.is_set())
                    if self._closing.is_set():
                        return
                    self._page_counts(self.store.page(page))
                self._closing.wait(.002)  # whoever waits for the book goes first
        except (OSError, ValueError, TypeError, KeyError, AttributeError):  # held by a sync client, or of a form not known here
            traceback.print_exc()  # the page is counted, or told of, when it is asked for
        self._look_for_other_texts()  # also when a page could not be counted

    def _look_for_other_texts(self) -> None:
        """Texts from another computer. Looking opens every page's folder, so opening the book does not wait for it."""
        found = []
        try:
            for page in self.store.book().pages:
                if self._closing.wait(.002):
                    return
                if self.store.has_other_text(page):
                    found.append(page)
        except (OSError, ValueError):
            traceback.print_exc()
        found = [page for page in found if self.store.has_other_text(page)]  # the person may have chosen meanwhile
        if found:  # else the next full ``book_view`` looks once more: one may arrive after the book was opened
            self._other_pages = found
            self._notify("other_texts", {"pages": found})
        try:
            if late := self._late_texts():
                self._notify("late_texts", {"texts": late})
        except (OSError, ValueError):
            traceback.print_exc()

    def _save_pass(self, pending: list[str]) -> None:
        self.store.save_second_pass(pending)
        self._second_pass = pending

    def _move_pass(self, pending: list[str]) -> None:
        """After a cut, which is made already: a list that can't be written now is understood the next time (``Store.second_pass``)."""
        self._second_pass = pending
        try:
            self.store.save_second_pass(pending)
        except OSError:
            traceback.print_exc()

    def start_second_pass(self) -> list[str]:
        """A fresh checklist for a finished book. Undo must not cross back into the first pass."""
        with self._lock:
            pages = self.store.book().pages
            if not pages or self._second_pass or any(self.store.page(p).state != "done" for p in pages):
                raise PartError("bad_change")
            self._save_pass(pages)
            for page in pages:
                self._clear_undo(page)
            return pages

    def review_again(self, page: str, revision: int) -> list[str]:
        """Leave an unchanged page alone, including its finished snapshot and donation."""
        with self._lock:
            pending = self._second_pass
            if page not in pending:
                raise PartError("stale_page")
            text = self._text(page)
            if revision != text.revision:
                raise PartError("stale_page")
            saved = self.store.done_text(page)
            if self.store.page(page).state != "done":  # reopened by an older version
                self._read_page(page, text, {"do": "read_page", "revision": revision})
            elif saved:
                before = _keep_looked(text, replace(saved, revision=revision))
                if before != text:
                    if _without_local_markup(before) == _without_local_markup(text):
                        self.store.restore_done(page, text)
                    else:
                        settled = editing.read_page(text)
                        self._save_edit(settled, {"do": "read_page", "source": "human"})
                        self._complete(page, settled, "done", corrected=True)
            self._save_pass([p for p in pending if p != page])
            return self._second_pass

    def completion(self) -> dict:
        """Completion figures for the open book."""
        donated = getattr(self.parts.donation, "donated_pages", None)
        return {"pages": len(self.store.book().pages), "donated": donated(self.store) if donated else 0}

    @contextmanager
    def searching(self):
        """Give Find priority over opening counts and re-votes, never over edits."""
        with self._wake:
            self._searches += 1
        try:
            yield
        finally:
            with self._wake:
                self._searches -= 1
                self._wake.notify_all()

    def search_view(self, page: str) -> dict:
        """Only the words and ids used by Find. Point display options change marks, never text."""
        with self._lock:
            if self._repeat_sources == {}:
                lines = self.store.draft_lines(page)
                if lines is not None:
                    return {"text": {"lines": lines}}
            text = self._reviewed(page)
            return {"text": {"lines": [
                {"tokens": [{"id": t.id, "text": t.text} for t in line.tokens]} for line in text.lines
            ]} if text else None}

    def page_view(self, page: str, compact: bool = False) -> dict:
        """One page: its text with all choices and marks, and how each reader did."""
        with self._lock:
            record = self.store.page(page)
            text = self._review_text(self._whole_text(page), record)
            return self._page_view(record, text, compact)

    def _page_view(self, record: Page, text: PageText | None, compact: bool, *, patch: dict | None = None) -> dict:
        page = record.id
        busy = [r for p, r in self._busy if p == page]
        results = self.store.readings(page)
        readings = [{"reader": r.reader, "family": r.family, "status": r.status, "reason": r.reason,
                     "cost_usd": r.cost_usd, "seconds": r.seconds} for r in results.values()]
        pointed = bool(text and imported.pointed(text))
        offer = False
        if text and pointed:
            text, offer = self._points_view(record, text, pointed=pointed, readings=results)
        if patch is not None and not self.keep_unpointed:
            rendered = {"patch": patch}
        else:
            rendered = {"text": (_window_text(text) if compact else _full_text(text)) if text else None}
        if text and (moves := imported.move_places(pictures.shown(text))):
            rendered["moves"] = moves
        blank = self._can_finish_blank(page, text)
        details = dump(record)
        if self._second_pass:
            rendered["second_pass"] = self._second_pass
        if blank:
            details["state"] = "ready"
        if self._recuts.get(record.source_index):
            rendered["undo_cut"] = True
        return {"page": details, "blank": blank, **rendered,
                "reader_family_count": text.reader_family_count if text else 0, "compared": bool(text and imported.compared(text)),
                "comparison_lost": bool(text and imported.lost_place(text)),
                "pointed": pointed, "unpointed_offer": offer, "keep_unpointed": offer and self.keep_unpointed,
                "review_groups": editing.review_groups(text) if text else {"strong": [], "soft": []},
                "review": editing.page_review(text), "stats": editing.page_stats(text),
                "continuation": self._continuation(page, text),
                "repeated_places": editing.repeated_places(text) if text else [],
                "runs": imported.runs(pictures.shown(text)) if text else [],
                "in_picture": [line.id for line in text.lines if pictures.inside(line, text)] if text else [],
                "readings": readings, "busy": busy,
                "progress": {reader: told for reader in busy if (told := self._progress.get((page, reader)))}, "undo": bool(self._undo.get(page)),
                "redo": bool(self._redo.get(page)), "line_edits": True,
                "other_text": self.store.other_text(page) is not None, "reading_left_out": self._reading_left_out(record, text)}

    def _reading_left_out(self, record: Page, text: PageText | None) -> bool:
        """A reading of this page is saved and not in its text, because a newer version saved the text (``_draft``)."""
        if text is None or record.state == "done":
            return False
        # No line to put anything in: false when a line or a word holds something from a newer version.
        held = text.schema > SCHEMA or not keep_newer(PageText(text.page), text)
        return held and (record.id in self._left_out or not self._good(record.id).keys() <= set(text.readings))

    def _review_text(self, text: PageText | None, record: Page) -> PageText | None:
        if text and record.state != "done":
            editing.apply_repeats(text, self._repeat_answers(record.id))
        return text

    def _can_finish_blank(self, page: str, text: PageText | None) -> bool:
        if (text and text.lines or self.store.page(page).state == "done"
                or any(at == page for at, _ in self._busy)):
            return False
        results = self.store.readings(page)
        return (any(result.family == "heocr" for result in results.values())
                and all(result.status == "empty" for result in results.values())
                and all(reader.id in results or self._not_ready(reader) for reader in self._local))

    def _without_reading(self, pages: list[str], read: set[str]) -> dict[str, list[str]]:
        """The pages that gave no words to match a file by: still to be read, or read by every local reader and empty."""
        blank = []
        for page in pages:
            results = {} if page in read else {r.reader: r for r in self.store.readings(page).values() if r.family == "heocr"}
            if (results and all(result.status == "empty" for result in results.values())
                    and all(reader.id in results or self._not_ready(reader) for reader in self._local)):
                blank.append(page)
        return {"unread": [p for p in pages if p not in read and p not in blank], "blank": blank}

    def _continuation(self, page: str, text: PageText | None) -> dict | None:
        current, _, _ = printed_rows(printed_body(pictures.shown(text).lines if text else []))
        if not current or current[0].kind not in BODY_KINDS:
            return None
        pages = self.store.book().pages
        index = pages.index(page)
        if not index:
            return None
        previous = self._reviewed(pages[index-1])
        before, _, _ = printed_rows(printed_body(pictures.shown(previous).lines if previous else []))
        return {"line": current[0].id, "joins": continues_page(before, current),
                "enabled": bool(before and before[-1].kind == current[0].kind)}

    def looked(self, page: str, tokens: list[str], revision: int | None = None, compact: bool = False) -> dict:
        """Remember places seen on screen without settling them or adding an undo step."""
        if not isinstance(tokens, list) or not all(isinstance(token, str) for token in tokens):
            raise PartError("bad_change")
        with self._lock:
            text = self.store.text(page)
            accepted = text is not None and (revision is None or revision == text.revision)
            if accepted:
                ids = set(tokens)
                seen = [token for token in text.tokens() if token.id in ids and not token.looked]
                if seen:
                    for token in seen:
                        token.looked = True
                    try:
                        self._save_with_undo_revision(text)
                    except StaleText:
                        accepted = False
            if accepted and compact:
                if self.store.page(page).state != "done":
                    editing.apply_repeats(text, self._repeat_answers(page))
                if self.keep_unpointed:
                    text, _ = self._points_view(self.store.page(page), text)
                return {"review": editing.page_review(text), "looked_revision": text.revision}
            return {**self.page_view(page), "looked_revision": text.revision if accepted else None}

    def scan(self, page: str) -> Path:
        with self._scans:
            prepared = self.store.scan(page).is_file()
            path = self.parts.intake.prepare_scan(self.store, page)
        if not prepared:
            with self._wake:
                self._wake.notify_all()
        return path

    def cached_scan(self, page: str) -> bytes | None:
        """Read a prepared scan without opening its source document."""
        with self._scans:
            try:
                return self.store.scan(page).read_bytes()
            except FileNotFoundError:
                return None

    def line_choices(self, page: str, line: str) -> list[dict]:
        text = self._text(page)
        return dump(self.parts.deciding.line_choices(text, line, self._good(page)))

    def related_word(self, page: str, token: str, revision: int) -> str | None:
        """Look up a prior correction without changing the draft or any reader choices."""
        with self._lock:
            text = self._reviewed(page)
            if text is None or text.revision != revision or self.store.page(page).state == "done":
                return None
            word = next((word for word in text.tokens() if word.id == token), None)
            if word is None or word.by == "user" or not word.text:
                return None
            for source in self.store.book().pages:
                if source not in self._related_sources:
                    record = self.store.page(source)
                    draft = self.store.text(source) if record.state in ("open", "done") else None
                    self._related_sources[source] = editing.related_corrections(draft)
            return editing.related_suggestion(word, list(self._related_sources.values()))

    def next_place(self, page: str, after: str | None = None, strong_only: bool = False) -> dict | None:
        """The next place to check, on this page or a later one that has a draft: {"page", "token"}."""
        marks = ("strong",) if strong_only else ("strong", "soft")
        pages = self.store.book().pages
        for at in pages[pages.index(page):]:
            text = self._reviewed(at)
            found = editing.next_place(text, after if at == page else None, marks) if text else None
            if found:
                return {"page": at, "token": found}
        return None

    # -- what the proofreader does -----------------------------------------------------------------

    def set_book(self, **changes) -> dict:
        """``title`` only when the proofreader wrote one: it goes with the donated pages, and a file's name doesn't."""
        if "title" in changes:
            changes["donation_title"] = changes["title"]
        with self._wake:
            before = self.store.book()
            self.store.change_book(**changes)
            if before.public_domain == "yes" and changes.get("public_domain", "yes") != "yes":
                for page in before.pages:  # finished pages still waiting to be sent: the "yes" they waited under was taken back
                    self.parts.donation.page_reopened(self.store, page)
            if changes.get("print", before.print) != before.print:
                for page in before.pages:
                    record = self.store.page(page)
                    if record.print is None and record.state != "done":
                        self._reread_local(page)
            self._tried.clear()
            self._wake.notify_all()
        return self.book_view()

    def _reread_local(self, page: str) -> None:
        for reader in self._local:
            self._tried.discard((page, reader.id))
            (self.store.page_folder(page) / "readings" / f"{reader.id}.json").unlink(missing_ok=True)

    def set_page_print(self, page: str, kind: str) -> dict:
        if kind not in ("unknown", "modern", "old", "pointed"):
            raise PartError("bad_change", "print type")
        with self._wake:
            if self.store.page(page).state == "done":
                raise PartError("page_open", page)
            if self._print(page) != kind:
                self.store.change_page(page, print=kind)
                self._reread_local(page)
                self._wake.notify_all()
        return self.page_view(page)

    def show(self, page: str, compact: bool = False) -> dict:
        """The proofreader looks at this page: it and the next ones are read first."""
        with self._wake:
            self._current = self.store.book().pages.index(page)
            self._lay_now(page)
            if page != self._visible:
                self._wake.wait_for(lambda: self._voting != page)
                self._visible_weights = self.store.weights().for_vote()
                if page in self._revotes:
                    current, readings = self._vote_inputs(page)
                    if current is not None and readings:
                        draft = self.parts.deciding.decide(page, readings, self._print(page), self._visible_weights,
                                                          **self._folio_hint(page))
                        self._keep_vote(page, current, draft)
                    self._revotes.pop(page, None)
                self._visible = page
            self._wake.notify_all()
        return self.page_view(page, compact)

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

    def edit(self, page: str, change: dict, compact: bool = False) -> dict:
        """One change to the text, {"do": "read_page"}, {"do": "undo"} or {"do": "redo"}."""
        with self._lock:
            self._lay_now(page)
            action = change.get("do")
            if action == "read_page" and change.get("blank") is True:
                text = self.store.text(page)
                if not self._can_finish_blank(page, text):
                    raise PartError("stale_page", page)
                self._read_page(page, text or PageText(page), change)
                return self.page_view(page)
            empty_too = action in ("insert_line", "undo", "redo") or action in ("picture", "no_picture") and self._can_finish_blank(page, None)
            text = self._whole_text(page) or PageText(page) if empty_too else self._text(page)
            if text.schema > SCHEMA:
                raise PartError("newer_page", page)
            finish = None
            if self.store.changed_elsewhere(page) and (page in self._undo_revision or page in self._redo_revision):
                self._clear_undo(page)  # the steps belong to this computer's text, and would take the other one's words out
                if action in ("undo", "redo"):
                    raise PartError("undo_changed")
            if page in self._undo_revision and self._undo_revision[page] != text.revision:
                self._clear_undo(page)
                if action in ("undo", "redo"):
                    raise PartError("undo_changed")
            if page in self._redo_revision and self._redo_revision[page] != text.revision:
                self._drop_redo(page)
                if action == "redo":
                    raise PartError("undo_changed")
            redo = self._redo.get(page, [])
            word_patch = compact and action in ("confirm", "choose", "type")
            if word_patch:
                if change.get("revision") != text.revision:
                    raise PartError("stale_choice")
                visits = change.get("visits", [])
                if not isinstance(visits, list) or not all(isinstance(token, str) for token in visits):
                    raise PartError("bad_change")
                ids = set(visits)
                for token in text.tokens():
                    if token.id in ids:
                        token.looked = True
                before = self._repeat_answers(page)
            if action == "read_page":
                self._read_page(page, text, change)
                return self.page_view(page)
            if action == "undo":
                if not self._undo.get(page):
                    return self.page_view(page)
                previous, finish = self._undo[page][-1]
                if page in self._undo_votes:
                    previous = self.parts.deciding.refresh_weights(self._undo_votes[page], previous)
                new = _keep_looked(text, replace(previous, revision=text.revision))
            elif action == "redo":
                if not redo:
                    return self.page_view(page)
                new = _keep_looked(text, replace(redo[-1], revision=text.revision))
            elif action == "other_text":
                other = self.store.other_text(page)
                if other is None:
                    return self.page_view(page)
                self.store.keep_other_text(page, text)
                new = replace(other, revision=text.revision)
            elif word_patch:
                # The saved draft is private to this call. Only marked words and the
                # selected word can change as the confirmation and its repeats are shown.
                rows = [replace(line, tokens=[_copy_word(token, change["token"]) for token in line.tokens])
                        for line in text.lines]
                working = replace(text, lines=rows, repeat_answers=text.repeat_answers.copy())
                new = editing.apply(working, change, before, copy_page=False)
            else:
                if action == "line" and "was" in change:
                    line = next((line for line in self._reviewed(page).lines if line.id == change["line"]), None)
                    if line is None or line.text != change["was"]:
                        raise PartError("line_changed")  # while it was open: saving it would put the old words back
                    change = {key: value for key, value in change.items() if key != "was"}
                read = any(line.id == change.get("line") and line.text for line in text.lines)
                new = (self.parts.deciding.replace_line(text, change["line"], change["text"]) if action == "line" and read
                       else editing.apply(text, change, self._repeat_answers(page)
                                          if action in ("confirm", "confirm_rest", "replace_word", "type_all") else None))
            if action in ("type", "type_all", "choose", "replace_word", "insert", "delete", "remove", "delete_line"):
                new.shaped = True
            if action not in ("redo", "other_text"):  # a picture that is moved, or a vote under an undo, is made anew
                keep_newer(new, previous if action == "undo" else text)
            if word_patch:
                change = {key: value for key, value in change.items() if key not in ("revision", "visits")}
            change = self._tag_change(page, text, change)
            pending = self._second_pass
            if pending and self.store.done_text(page) is None and self.store.page(page).state == "done":
                self.store.keep_done(page)  # legacy book without a finished snapshot
            if pending and page not in pending:  # also a replacement made from another page
                self._save_pass([*pending, page])
            self._save_edit(new, change)
            if action != "undo":
                self._remember(page, text, new.revision, keep_redo=action == "redo")
            if action == "redo":
                self._redo[page] = redo[:-1]
                self._redo_revision[page] = new.revision
                if not self._redo[page]:
                    self._drop_redo(page)
            if self._repeat_sources is not None:
                if new.repeat_answers:
                    self._repeat_sources[page] = new.repeat_answers.copy()
                else:
                    self._repeat_sources.pop(page, None)
            if text.repeat_answers != new.repeat_answers:
                self._notify("page", {"page": page, "repeats": True})
            if finish:
                self.parts.donation.page_reopened(self.store, page)
                self.store.restore_done(page, finish.snapshot)
                if finish.learning is not None:
                    self._adjust_learning(page, finish.learning, -1)
                    finish.learning = None
                self.store.change_page(page, state=finish.page.state)
                self._wake.notify_all()
                self._notify("page", {"page": page})
            elif not pending and self.store.page(page).state != "open":
                if self.store.page(page).state == "done":
                    self.parts.donation.page_reopened(self.store, page)
                self.store.change_page(page, state="open")
            if action == "undo":
                self._undo[page].pop()
                if not self._undo[page]:
                    self._clear_undo(page)
                if finish is None:  # a finished page undone is finished again with "page done", not with redo
                    self._redo[page] = (redo + [text])[-UNDO:]
                    self._redo_revision[page] = new.revision
                else:
                    self._drop_redo(page)
            record = self.store.page(page)
            if word_patch:
                prior = {token.id: editing.with_repeated_choice(token, before) for token in text.tokens()}
                reviewed = self._review_text(new, record)
                # The window lays these over the words it has, so letters that are no longer raised must be said too.
                updated = [{**_window_word(token), "sup": dump(token.sup)} for token in reviewed.tokens()
                           if token.id == change["token"] or (token.text, token.mark) !=
                           (prior[token.id].text, prior[token.id].mark)]
                patch = {"revision": new.revision, "words": updated}
                return self._page_view(record, reviewed, compact, patch=patch)
            return self.page_view(page, compact)

    def _tag_change(self, page: str, before: PageText, change: dict) -> dict:
        chosen = None
        if change["do"] == "choose":
            token = next(t for t in before.tokens() if t.id == change["token"])
            chosen = (next(c for c in token.choices if c.text == change["choice_text"])
                      if "choice_text" in change else token.choices[change["choice"]])
        elif change["do"] == "line" and change.get("use_reading") is True:
            options = self.parts.deciding.line_choices(before, change["line"], self._good(page))
            chosen = next((item for item in options if item.text == change["text"]), None)
            if chosen is None:
                raise PartError("stale_choice")
        if change["do"] == "choose_run":
            return {**change, "source": "reader"}
        source = "human" if chosen is None else "gemini" if chosen.readers and all(
            reader in ("gemini", PASTED) for reader in chosen.readers) else "reader"
        return {**change, "source": source}

    def found_pictures(self, page: str) -> list[dict]:
        """The pictures that the export finds on the page by itself, beside those marked by hand: their boxes, and which are tables."""
        from heocr_proofreader.export._benyehuda import found_on

        with self._lock:
            text = self._reviewed(page) or PageText(page)
        return found_on(self.store.scan(page), text)

    def whole_book(self) -> None:
        """Raises "laying" while a typed text is still being laid over the book: what is about all of it waits for that."""
        with self._lock:
            self._laid()

    def replace_words(self, query: str, replacement: str, page: str | None) -> dict:
        """Replace matching words on the requested page or on every already-read page."""
        if not isinstance(query, str) or not query.strip() or not isinstance(replacement, str) or not replacement.strip():
            raise PartError("bad_change")
        changed = []
        count = 0
        with self._lock:
            pages = self.store.book().pages
            if page is not None and page not in pages:
                raise PartError("no_such_place")
            if page is None:
                self._laid()
            else:
                self._lay_now(page)
            for at in [page] if page is not None else pages:
                text = self._reviewed(at)
                matches = sum(1 for line in text.lines for _ in editing.line_matches(
                    [token.text for token in line.tokens if token.text], query)) if text else 0
                if matches:
                    self.edit(at, {"do": "replace_word", "query": query, "text": replacement})
                    changed.append(at)
                    count += matches
        return {"pages": changed, "count": count}

    def _about_to_change(self, page: str) -> None:
        """A file being made has each page as it was when the saving began."""
        for export in self._exports:
            try:
                export.take(page)
            except (PartError, OSError, ValueError):
                pass  # its scan was cut again, or it can't be read: the export finds that itself, and this change goes on

    def _save_with_undo_revision(self, text: PageText, change: dict | None = None) -> None:
        self._about_to_change(text.page)
        previous = text.revision
        if self.store.changed_elsewhere(text.page):
            self._clear_undo(text.page)
        self.store.save_text(text, change, check_revision=True)
        if self._undo_revision.get(text.page) == previous:
            self._undo_revision[text.page] = text.revision
        if self._redo_revision.get(text.page) == previous:
            self._redo_revision[text.page] = text.revision

    def _save_edit(self, text: PageText, change: dict) -> None:
        try:
            self._save_with_undo_revision(text, change)
            self._related_sources.pop(text.page, None)
        except StaleText as error:
            self._clear_undo(text.page)
            raise PartError("cut_elsewhere" if isinstance(error, PageGone) else "undo_changed" if change["do"] == "undo" else "stale_page") from None

    def _clear_undo(self, page: str) -> None:
        self._undo.pop(page, None)
        self._undo_votes.pop(page, None)
        self._undo_revision.pop(page, None)
        self._drop_redo(page)

    def _drop_redo(self, page: str) -> None:
        self._redo.pop(page, None)
        self._redo_revision.pop(page, None)

    def _remember(self, page: str, text: PageText, revision: int, finish: _FinishUndo | None = None, *,
                  keep_redo: bool = False) -> None:
        self._undo[page] = (self._undo.get(page, []) + [(text, finish)])[-UNDO:]
        self._undo_revision[page] = revision
        if not keep_redo:  # a new change: what was undone before it can't be put back
            self._drop_redo(page)

    def _read_page(self, page: str, text: PageText, change: dict) -> None:
        before = self.store.page(page)
        if before.state == "done":
            raise PartError("page_open", page)
        if "revision" in change and change["revision"] != text.revision:
            raise PartError("stale_page", page)
        settled = editing.read_page(self._reviewed(page) or text)
        finish = _FinishUndo(before, self.store.done_text(page))
        self._save_edit(settled, {**change, "source": "human"})
        self._remember(page, text, settled.revision, finish)
        self._complete(page, settled, before.state, finish)
        self._notify("page", {"page": page})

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

    def import_reference(self, text: str) -> dict:
        """A reference text for the whole book (e.g. from Project Ben-Yehuda), matched to the pages heocr has read, like a
        whole-book paste. Only compared, never a reading: {"pages", "left", "unsure", "unread", "blank"}. The book is free meanwhile."""
        while True:
            book = self.store.book()
            pages = [(p, r) for p in book.pages for r in self._heocr(p)]
            if not pages:
                raise PartError("read_first")
            cut = self.parts.deciding.split_pasted(text, pages)
            with self._lock:
                if self._closing.is_set():
                    raise PartError("bad_change")
                if self.store.book().pages != book.pages:
                    continue  # a spread was cut meanwhile: the pages are others now
                self.store.save_reference(text, cut.pages)
            read = {p for p, _ in pages}
            return {"pages": list(cut.pages), "left": cut.left, "unsure": cut.unsure,
                    **self._without_reading(book.pages, read)}

    def import_transcription(self, text: str, integrity: bool = False, *,
                             typed: typed_word.Typed | None = None, typed_file: bytes | None = None, as_before: dict | None = None) -> dict:
        """An existing transcription of the whole book, laid over the pages heocr has read: the transcription's words are
        the draft, and only where it differs from the OCR is a place marked. {"pages", "left", "unsure", "unread", "blank", "suspects",
        "match": how the text was cut to the images (``typed_match``)}.

        With ``typed`` (a Word file read by ``typed_word``, and ``typed_file`` its bytes) the text is the file's body, each page
        keeps where its words are in the file so the file can be given back corrected, and each footnote goes after the part
        of the page that refers to it, where the print has it. ``as_before``: how to cut it to the images, when that is known.

        The window goes on working meanwhile: the lock is held for a page at a time, and "laying" tells how far it is."""
        with self._laying_over():
            cut, order, lay, read = self._keep_transcription(text, integrity, typed, typed_file, **(as_before or {}))
            self._redraw(lay, imported_now=True)
            suspects = sum(imported.strong_places(t, "transcription") for p in order if (t := self.store.text(p)) is not None)
            marks = [tok.why for p in order if (t := self.store.text(p)) is not None
                     for tok in t.tokens() if tok.mark == "strong" and tok.why.startswith("transcription")]
        self._match_again()  # the last page may have been read meanwhile
        return {"pages": list(cut.found), "left": cut.left, "unsure": cut.unsure, "suspects": suspects,
                "changed": marks.count(imported.CHANGED),
                **self._without_reading(order, read), "match": self.typed_match()}

    def load_again(self, data: bytes) -> dict:
        """A newer copy of the typed Word file that is laid over the book, saved in Word meanwhile. What was settled stays, and each image
        keeps its part of the text, also where the proofreader said which. {"same": True} when the file is the one laid already; else what
        ``import_transcription`` returns, with "corrected": the open places that the file has put right, and "left": those open now."""
        self._laid()
        with self._lock:
            match, old = self.store.typed_match(), self.store.typed_file()
            if old is None:
                raise PartError("no_transcription")
            if old == data:
                return {"same": True}
            if match is not None and match.get("waits"):
                raise PartError("laying")
            pages, text = self.store.book().pages, self.store.typed_text()
        typed = typed_word.read(data)
        starts = self._typed_starts(match, pages) if match is not None else []
        moved = imported.same_starts(text, imported.clean(typed.text), starts)
        if moved is None:
            raise PartError("typed_other_file")
        as_before = {}
        if match is not None and match["how"] == "text":
            if moved:
                as_before = {"how": "text", "starts": moved, "unsure": match.get("unsure", [])}
        elif match is not None:
            clean, kept = imported.clean_kept(typed.text)
            parts = (typed_pages.cut(clean, None, len(pages)) if match["how"] == "breaks" else
                     typed_pages.cut(clean, [bisect_left(kept, at) for at in typed.marks], len(pages)))
            if len(parts) == len(match["parts"]):
                as_before = {"how": match["how"], "match": match["match"]}
        before = self._open_places()
        report = self.import_transcription(typed.text, self.store.typed_integrity(), typed=typed, typed_file=data, as_before=as_before)
        if as_before and match["seen"] and (now := self.store.typed_match()) is not None:
            self.store.keep_typed_match({**now, "seen": True})
            report["match"] = self.typed_match()
        after = self._open_places()
        return {**report, "corrected": (before - after).total(), "left": after.total()}

    def _open_places(self) -> Counter[tuple[str, str]]:
        """The places of the whole book that still ask the proofreader, as the window counts them, each by what was read there (or typed,
        where nothing was): a word added in the file gives the words after it other ids."""
        places: Counter[tuple[str, str]] = Counter()
        for page in self.store.book().pages:
            with self._lock:
                if (text := self._reviewed(page)) is None:
                    continue
                if self.keep_unpointed:
                    text, _ = self._points_view(self.store.page(page), text)
                groups = editing.review_groups(text)
            at = {token.id: token for token in text.tokens()}
            for first in (at[group[0]] for kind in ("strong", "soft") for group in groups[kind]):
                places[page, next((c.text for c in first.choices if "heocr" in c.readers and c.text), first.text)] += 1
        return places

    def _keep_transcription(self, text, integrity, typed, typed_file, *, how="", match=None, starts=None, unsure=(), again=False,
                            by_itself=False):
        """Cut the typed text to the pages and keep it. Nothing is laid over a page yet. ``how``, ``match`` and ``starts`` (with
        ``unsure``): as the proofreader asked. ``again``: the same text is cut in another way; only pages that get another part are
        laid, and one that the proofreader finished is not taken from them. ``by_itself``: nobody asked for it now, so a finished
        page keeps the part it has.

        While pages are still to be read, only those that were read get a part, and the match is made again after the last one
        (``_match_again``)."""
        while True:
            book = self.store.book()
            pages = [(p, r) for p in book.pages for r in self._heocr(p)]
            tried = pages or any(r.family == "heocr" for p in book.pages for r in self.store.readings(p).values())
            if not tried and not again:
                raise PartError("read_first")
            self._notify("laying", {"read": 0, "pages": 0})
            if typed is not None:
                text = typed.text
            clean, kept = imported.clean_kept(text)
            cut = self._cut_typed(clean, [bisect_left(kept, at) for at in typed.marks] if typed is not None else [],
                                  book.pages, pages, how, match, starts, unsure)
            if not pages and not again and cut.record["how"] == "text":
                raise PartError("read_first")  # nothing to find the words by
            to_read = [] if match is not None or starts is not None else self._to_read(book.pages)
            if to_read and (cut.record["how"] == "text" or len(cut.record["parts"]) != len(book.pages)):
                cut.record["waits"], cut.record["asked"] = True, how
                if cut.record["how"] == "text":  # where the others start is only a guess
                    for page in to_read:
                        cut.found.pop(page, None)
                        cut.starts.pop(page, None)
            found, places, words_read = cut.found, None, self._ocr_words(book.pages)
            if typed is not None and typed_file is not None:
                found, places = _typed_places(clean, kept, found, typed, cut.starts, words_read, book.pages)
            if cut.record["how"] == "text":  # an image with text on it that nobody typed is worth a look, a blank one is not
                cut.record["look"] = cut.record["look"] or any(
                    page not in found and len(words) > typed_words.TOP for page, words in zip(book.pages, words_read))
            with self._lock:
                if self._closing.is_set():
                    raise PartError("bad_change")
                if self.store.book().pages != book.pages:
                    continue  # a spread was cut meanwhile: the pages are others now
                read = {p for p, _ in pages}
                lay = [p for p in book.pages if p in read or p in found]
                if again:
                    lay = [p for p in book.pages if (found.get(p), (places or {}).get(p)) != (
                        (self.store.transcription(p) or (None,))[0], self.store.transcription_places(p))]
                    kept_pages = [p for p in lay if self._not_to_move(p)]
                    if kept_pages and not by_itself:
                        raise PartError("typed_finished")
                    for p in kept_pages:
                        lay.remove(p)
                        found.pop(p, None)
                        (places or {}).pop(p, None)
                        if (old := self.store.transcription(p)) is not None:
                            found[p] = old[0]
                            if places is not None and (at := self.store.transcription_places(p)) is not None:
                                places[p] = at
                        cut.record["look"] = True  # the words at its edges may stand twice now, or nowhere
                        if cut.record["how"] == "text":
                            cut.record["unsure"] = sorted({*cut.record.get("unsure", []), book.pages.index(p)})
                else:
                    self._reopen_changed(lay, found)
                self.store.save_transcription(clean, found, integrity, places=places,
                                              typed=typed_file if typed is not None else None,
                                              match={**cut.record, "seen": False})
                self._leave_to_lay(lay, True)
                return cut, book.pages, lay, read

    def _reopen_changed(self, pages: list[str], found: dict[str, str]) -> None:
        """Open the finished pages whose words in a newer typed file are neither those of the file before it nor those of the page:
        else what was corrected in the file would be lost, and given back as it was."""
        for page in pages:
            old, text = self.store.transcription(page), self.store.text(page)
            if old is None or text is None or self.store.page(page).state != "done":
                continue
            words = found.get(page, "").split()
            shown = [word for line in text.lines if line.kind not in imported.SKIP_KINDS for token in line.tokens for word in token.text.split()]
            if words not in (old[0].split(), shown):
                self.parts.donation.page_reopened(self.store, page)
                self.store.change_page(page, state="open")

    def _not_to_move(self, page: str) -> bool:
        """The proofreader finished the page, or corrected typed text on an image that nobody could read: these are their words."""
        text = self.store.text(page)
        return self.store.page(page).state == "done" or (
            text is not None and not self._good(page) and any(token.by == "user" for token in text.tokens()))

    def _cut_typed(self, text, marks, pages, readings, how, match, starts=None, unsure=()) -> _Cut:
        """The typed text cut to the images: at the pages the typist started; without any, at the light-blue marks; without
        these, by the words that were read, or where the proofreader said each image ``starts``. ``record``
        says which it was, and whether the proofreader should look at it."""
        breaks = typed_pages.cut(text, None, len(pages)) if "\f" in text else []
        blue = typed_pages.cut(text, marks, len(pages)) if marks else []
        ways = {name: parts for name, parts in (("breaks", breaks), ("marks", blue)) if len(parts) > 1}
        few = 0  # so many pages are marked in the file, and they were not used
        read = self._ocr_words(pages)
        if starts is not None:
            return _by_starts(text, pages, starts, unsure, list(ways), 0)
        whole = None
        if how != "text":
            chosen = how if how in ways else next(iter(ways), "")
            parts = ways.get(chosen, [])
            if parts and not how and len(parts) < typed_pages.FEW * len(pages):
                few, parts = len(parts), []
            if parts:
                ours = [[imported.loose(w) for w in text[a:b].split()] for a, b in parts]
                theirs = [[imported.loose(w) for w in words] for words in read]
                doubt = False
                if match is None:
                    if len(parts) == len(pages):
                        match = list(range(len(pages)))
                        doubt = typed_pages.doubtful(match, ours, theirs)
                    else:
                        match = typed_pages.best(ours, theirs)
                        whole = imported.cut_by_words(text, read, self._page_edges(pages)) if not how else None
                        by_words = imported.parts_from(text, whole[0]) if whole is not None else {}
                        if whole is not None and typed_pages.fits(
                                [[imported.loose(w) for w in by_words.get(k, "").split()] for k in range(len(pages))], theirs,
                                list(range(len(pages)))) - typed_pages.fits(ours, theirs, match) > typed_pages.CLEARLY:
                            few, parts = len(parts), []  # a break was left out somewhere: one part has the text of two images
            if parts:
                on = {page: parts[part] for page, part in zip(pages, match) if part is not None and parts[part][1] > parts[part][0]}
                return _Cut({page: text[a:b] for page, (a, b) in on.items()}, {page: a for page, (a, _) in on.items()},
                            [text[parts[k][0]:parts[k][1]] for k in typed_pages.left(match, len(parts))], [],
                            {"how": chosen, "few": 0, "ways": list(ways), "parts": [list(part) for part in parts], "match": match,
                             "doubt": doubt, "look": doubt or len(parts) != len(pages)})
        if whole is None:
            whole = imported.cut_by_words(text, read, self._page_edges(pages))
        if whole is not None:
            return _by_starts(text, pages, *whole, list(ways), few)
        matched = self.parts.deciding.split_pasted(text, readings)
        found, left, unsure = matched.pages, matched.left, matched.unsure
        begin = _found_in_order(text, [found.get(page) for page in pages])
        return _Cut(found, {page: at for page, at in zip(pages, begin or []) if at is not None}, left, unsure,
                    {"how": "text", "few": few, "ways": list(ways), "parts": [], "match": [], "doubt": False, "look": True,
                     "starts": begin or [], "unsure": [n for n, page in enumerate(pages) if page in found]})

    def typed_match(self) -> dict | None:
        """How the typed text was cut to the images: {"how": "breaks" | "marks" | "text", "few", "ways", "parts", "images", "empty":
        images with no typed text, "left": parts on no image, "unsure": the numbers of the images whose text starts at a place that is
        a guess, "look": the proofreader should look at it, "waits": None, or {"read", "pages"} while pages are still to be read: then
        nothing is said of the match yet, as it is made again after the last one}. None without one, or
        when it was laid by a version that did not keep it."""
        match = self.store.typed_match()
        if match is None or not self.store.has_transcription():
            return None
        pages = self.store.book().pages
        about = {"how": match["how"], "few": match["few"], "ways": match["ways"], "parts": len(match["parts"]), "images": len(pages)}
        if match.get("waits"):
            return {**about, "few": 0, "empty": 0, "left": 0, "unsure": [], "look": False,
                    "waits": {"read": len(pages) - len(self._to_read(pages)), "pages": len(pages)}}
        return {**about, "waits": None,
                "empty": sum(self.store.transcription(page) is None for page in pages),
                "left": len(typed_pages.left(match["match"], len(match["parts"]))),
                "unsure": [n + 1 for n in match.get("unsure", [])],
                "look": bool(match["look"] and not match["seen"])}

    def typed_table(self) -> dict | None:
        """``typed_match`` with a row for each image: {"rows": [{"page", "typed": the first words of its part, "read": the first
        words read from it, "unsure": its start is a guess, "pick": the proofreader can say where it starts (``typed_around``)}],
        "left": [the first words of each part that is on no image]}."""
        with self._lock:
            about, match = self.typed_match(), self.store.typed_match()
            if about is None:
                return None
            text = self.store.typed_text()
            pages = self.store.book().pages
            starts = self._typed_starts(match, pages)
            rows = [{"page": page, "typed": _opening((self.store.transcription(page) or ("",))[0].split()), "read": _opening(words),
                     "unsure": n + 1 in about["unsure"], "pick": _room(text, starts, n) is not None}
                    for n, (page, words) in enumerate(zip(pages, self._ocr_words(pages)))]
            out = typed_pages.left(match["match"], len(match["parts"]))
            return {**about, "rows": rows, "left_out": [_opening(text[a:b].split()) for a, b in (match["parts"][k] for k in out)]}

    @staticmethod
    def _typed_starts(match: dict, pages: list[str]) -> list[int | None]:
        """Where each image starts in the typed text, when it was cut by the words; else []."""
        starts = match.get("starts") or []
        return starts if match["how"] == "text" and len(starts) == len(pages) else []

    def typed_around(self, page: str, at: int = -1) -> dict:
        """The typed words among which the proofreader finds the first one of this image, around its start now or around ``at``:
        {"page", "words": [[place, word]], "start": the place of the first word now or None, "before", "after": there are more}."""
        with self._lock:
            match, pages = self.store.typed_match(), self.store.book().pages
            if match is None or page not in pages:
                raise PartError("bad_change")
            starts, text = self._typed_starts(match, pages), self.store.typed_text()
        n = pages.index(page)
        room = _room(text, starts, n)
        if room is None:
            raise PartError("bad_change")
        words = [[m.start(), m.group()] for m in re.finditer(r"\S+", text) if room[0] <= m.start() < room[1]]
        if at < 0:
            at = starts[n] if starts[n] is not None else room[1]
        here = bisect_left([w[0] for w in words], at)
        a, b = max(0, here - _AROUND), min(len(words), here + _AROUND)
        return {"page": page, "words": words[a:b], "start": starts[n], "before": a > 0, "after": b < len(words)}

    def match_typed(self, do: str, page: str = "", at: int = -1) -> dict | None:
        """The proofreader on the match: "start" says that the image's text starts with the word ``at``, "none" that there is no typed
        text on it, "later" and "earlier" move the text from ``page`` on by one image, "breaks", "marks" and
        "text" cut it that way, "right" says that it is as it should be. Returns ``typed_table``."""
        self._laid()
        with self._lock:
            match, book = self.store.typed_match(), self.store.book()
            if match is None:
                raise PartError("no_transcription")
            if do == "right":
                self.store.keep_typed_match({**match, "seen": True})
                return self.typed_table()
            if match.get("waits"):
                raise PartError("laying")  # it is made again after the last page, and would undo this
            how, moved, starts, unsure = do, None, None, ()
            if do in ("start", "none"):
                if page not in book.pages:
                    raise PartError("bad_change")
                how, n = "text", book.pages.index(page)
                starts = _start_at(self.store.typed_text(), self._typed_starts(match, book.pages), n, at if do == "start" else None)
                unsure = [k for k in match.get("unsure", []) if k != n]
            elif do in ("later", "earlier"):
                how = match["how"]
                if page not in book.pages or len(match["match"]) != len(book.pages):
                    raise PartError("bad_change")
                moved = typed_pages.shift(match["match"], book.pages.index(page), 1 if do == "later" else -1, len(match["parts"]))
            elif do not in ("text", *match["ways"]):
                raise PartError("bad_change")
            data = self.store.typed_file()
            typed = typed_word.read(data) if data is not None else None
            text, integrity = self.store.typed_text(), self.store.typed_integrity()
        with self._laying_over():
            _, _, lay, _ = self._keep_transcription(text, integrity, typed, data, how=how, match=moved, starts=starts,
                                                     unsure=unsure, again=True)
            self._redraw(lay, imported_now=True)
        return self.typed_table()

    def _to_read(self, pages: list[str]) -> list[str]:
        """The pages for which no local reader has an answer yet, not even that it failed."""
        return [page for page in pages if not any(r.family == "heocr" for r in self.store.readings(page).values())]

    def _match_waits(self) -> bool:
        return bool((self.store.typed_match() or {}).get("waits"))

    def _match_again(self) -> None:
        """The typed file was matched when only some of the pages were read. Match it from the start once all of them are."""
        if not self._match_waits():
            return
        with self._laying_over():
            with self._lock:
                match = self.store.typed_match()
                if not match or not match.get("waits") or self._to_read(self.store.book().pages):
                    return
                data = self.store.typed_file()
                text, integrity = self.store.typed_text(), self.store.typed_integrity()
            try:
                typed = typed_word.read(data) if data is not None else None
                _, _, lay, _ = self._keep_transcription(text, integrity, typed, data, how=match.get("asked", ""), again=True,
                                                         by_itself=True)
            except PartError:
                return  # closed on the way: it is matched when the book opens again
            self._redraw(lay, imported_now=True)

    def _redraw(self, pages: list[str], *, imported_now: bool = False) -> list[str]:
        """Make the drafts of these pages again with the typed text over them, from the page on the screen on. Each page is one
        step under the lock. The pages still left are on disk (``Store.keep_laying``)."""
        wanted, here = set(pages), self.store.book().pages[self._current:]
        order = [p for p in here if p in wanted]
        order += [p for p in pages if p not in set(order)]
        changed = []
        with self._lock:
            self._leave_to_lay(order, imported_now)
        for n, page in enumerate(order, 1):
            with self._lock:
                if self._closing.is_set():
                    return changed
                drawn = self._lay_now(page)
            if drawn:
                changed.append(page)
            self._notify("laying", {"read": n, "pages": len(order)})
            self._closing.wait(.002)  # whoever waits for the book goes first
        with self._lock:
            if self.store.has_transcription() and not self._to_lay:
                self.store.keep_laid_marks(self._marks_now())
        return changed

    @contextmanager
    def _laying_over(self):
        with self._laying:
            try:
                yield
            finally:
                self._notify("laying", {"read": 1, "pages": 1})

    def _leave_to_lay(self, pages: list[str], imported_now: bool) -> None:
        self._to_lay = dict.fromkeys(pages, imported_now)
        self.store.keep_laying(pages, imported_now)

    def _lay_now(self, page: str) -> bool:
        """This page's turn, also when the person comes to it before the others are done: they never work on a page without
        the typed text it is about to get."""
        if page not in self._to_lay:
            return False
        drawn = page in self.store.book().pages and (
            self._draft(page, imported_now=True) if self._to_lay[page] else self._remark(page))
        del self._to_lay[page]
        self.store.keep_laying(list(self._to_lay), any(self._to_lay.values()))
        if drawn:
            self._notify("page", {"page": page})
        return drawn

    def _laid(self) -> None:
        """What is about the whole book waits until the typed text lies over all of it."""
        if self._to_lay:
            raise PartError("laying")

    def wait_for_laying(self, cancelled: threading.Event) -> bool:
        """Wait until nobody lays the typed text any more. False when pages are left that nobody is working on."""
        idle = 0
        while self._to_lay and idle < 20 and not self._closing.is_set() and not cancelled.wait(.05):
            idle = 0 if self._laying.locked() else idle + 1  # who is about to begin has a second
        return idle < 20

    def _lay_rest(self) -> None:
        """The book was closed while a typed file was laid over it: go on with the pages left."""
        try:
            if self._to_lay:
                with self._laying_over():
                    self._redraw(list(self._to_lay), imported_now=any(self._to_lay.values()))
            if not self._closing.is_set():
                self._match_again()
        except (OSError, ValueError):
            traceback.print_exc()  # what is left stays on disk for the next time

    def _small_marks(self) -> dict[str, str]:
        """How small differences are marked now. "after" and "show" are one for niqqud: it never goes before letters."""
        niqqud = getattr(self.settings, "review_niqqud", imported.AUTO)
        return {"small": getattr(self.settings, "review_small", "hide"), "niqqud": "after" if niqqud == "show" else niqqud}

    def _marks_now(self) -> dict:
        """What the marks of small differences follow. A book marked by something else (an older version, or a setting changed
        while it was closed) is marked anew when it opens."""
        return {"kinds": 3, **self._small_marks()}

    def _remark(self, page: str) -> bool:
        """Mark the page's small differences by the setting. No word changes, and undo and redo stay, with the same marks."""
        part, text = self.store.transcription(page), self.store.text(page)
        if part is None or text is None or self.store.page(page).state == "done":
            return False
        def marked(one: PageText) -> PageText:
            return imported.remark(one, integrity=part[1], readings=self._good(page).values(), **self._small_marks())
        new = marked(text)
        if new == text:
            return False
        try:
            self._save_with_undo_revision(new)
        except StaleText:
            return False
        if page in self._undo:
            self._undo[page] = [(marked(one), finish) for one, finish in self._undo[page]]
        if page in self._redo:
            self._redo[page] = [marked(one) for one in self._redo[page]]
        return True

    def remark_transcription(self) -> list[str]:
        """Mark the small differences again on the pages a transcription lies over, after the person changed how they are marked.
        The words, and undo, stay as they are; a finished page is left alone. Returns the pages that changed."""
        with self._laying_over():
            if not self.store.has_transcription():
                return []
            return self._redraw([page for page in self.store.book().pages if self.store.transcription(page) is not None])

    def remark_soon(self) -> None:
        """``remark_transcription`` behind the window's back. Of several changes in a row only the last is laid."""
        self._remarks += 1
        mine = self._remarks

        def remark() -> None:
            try:
                if mine == self._remarks:
                    self.remark_transcription()
            except (OSError, ValueError):
                traceback.print_exc()

        thread = threading.Thread(target=remark, daemon=True)
        self._threads.append(thread)
        thread.start()

    def review_changes(self, source: _ReviewExport | None = None) -> dict:
        """Where the proofread text differs from the typed transcription laid over it, word by word, page by page:
        {"rows": [{"page", "line", "typed", "text", "by"}], "edits": what makes the typed Word file say the same (None
        when the transcription was not a Word file), "pages": pages compared, "undone": of them not yet done, "unwritten": automatic numbers left unchanged, "untyped": the
        pages with something on them that the typed text does not have: {"page", "text", "state", "worked", "after", "before":
        the places in the typed file it belongs between, "next": the words typed after it}}.

        ``source``: the pages as an export took them, so that its file and this list say the same."""
        with self._lock:
            if not self.store.has_transcription():
                raise PartError("no_transcription")
            word_file = self.store.typed_file() is not None
        if source is None:
            source = self._export_source(None, None, "layout")
        rows: list[dict] = []
        edits: list | None = [] if word_file else None
        compared = undone = unwritten = 0
        untyped: list[dict] = []
        behind = None  # the last place in the typed file's body so far
        for number, page in enumerate(source.book().pages, 1):
            text = source.text(page)  # as the window shows it, with the choices repeated from other pages
            with self._lock:
                part = self.store.transcription(page)
                packed = self.store.transcription_places(page) if word_file else None
                empty = self._read_and_empty(source.page(page))
            if part is None or not part[0].strip():
                state = source.page(page).state
                if has_words(text) or text is None and not empty and state != "done":
                    untyped.append({"page": number, "text": text, "state": state, "worked": worked_on(source.page(page), text),
                                    "after": behind, "before": None, "next": ""})
                continue
            if isinstance(packed, list) and (body := [run[1] for word in packed for run in word[0] if run[0] == 0]):
                for left in untyped:
                    if left["before"] is None and not left["next"]:
                        left["before"], left["next"] = min(body), " ".join(part[0].split()[:4])
                behind = max(body)
            if text is None:
                continue
            compared += 1
            undone += source.page(page).state != "done"
            typed_now = part[0].split()
            final = [(word.group(), row, token.by == "user") for row, line in
                     enumerate((line for line in text.lines if line.kind not in imported.SKIP_KINDS), 1)
                     for token in line.tokens for word in re.finditer(r"\S+", token.text)]
            high = [[[max(a, word.start()) - word.start(), min(b, word.end()) - word.start()] for a, b in token.sup
                     if a < word.end() and b > word.start()]
                    for line in text.lines if line.kind not in imported.SKIP_KINDS
                    for token in line.tokens for word in re.finditer(r"\S+", token.text)]  # the letters raised in each of them
            where = ([typed_word.unpack(w[0]) for w in packed] if isinstance(packed, list) and len(packed) == len(typed_now)
                     else None)
            spaces = [typed_word.unpack([w[1]])[0] if w[1] else None for w in packed] if where is not None else None
            ops = difflib.SequenceMatcher(None, typed_now, [w for w, _, _ in final], autojunk=False).get_opcodes()
            for tag, i1, i2, j1, j2 in ops:
                if tag == "equal":
                    for i, j in zip(range(i1, i2), range(j1, j2)):
                        if high[j]:
                            word = typed_now[i]
                            shown = word
                            for a, b in reversed(high[j]):
                                shown = f"{shown[:a]}^{{{shown[a:b]}}}{shown[b:]}"
                            rows.append({"page": number, "line": final[j][1], "typed": word, "text": shown, "by": "proofreader"})
                            if where is not None and edits is not None:
                                edits += typed_word.raise_word(where[i], high[j])
                    continue
                near = final[j1] if j1 < len(final) else final[j1 - 1] if final else ("", 0, False)
                rows.append({"page": number, "line": near[1], "typed": " ".join(typed_now[i1:i2]),
                             "text": " ".join(w for w, _, _ in final[j1:j2]),
                             "by": "proofreader" if any(by for _, _, by in final[j1:j2]) or j1 == j2 else "heocr"})
                if where is None or edits is None:
                    continue
                paired = min(i2 - i1, j2 - j1)
                for k in range(paired):
                    made = typed_word.word_edits(where[i1 + k], typed_now[i1 + k], final[j1 + k][0], high[j1 + k])
                    unwritten += not made and typed_now[i1 + k] != final[j1 + k][0]
                    edits += made
                for i in range(i1 + paired, i2):
                    made = typed_word.delete_word(where[i], spaces[i])
                    unwritten += not made
                    edits += made
                if j1 + paired < j2:
                    last = i1 + paired - 1
                    edits += typed_word.insert_words(where[last] if last >= 0 else None,
                                                     where[i2] if i2 < len(where) else None,
                                                     [typed_word.marked(final[j][0], high[j]) for j in range(j1 + paired, j2)])
        source.complete()
        return {"rows": rows, "edits": edits, "pages": compared, "undone": undone, "untyped": untyped, "unwritten": unwritten}

    def _untyped_runs(self, untyped: list[dict], rebuilt: bool) -> list[dict]:
        """The pages that were not typed, those in a row that have the same told of them as one: {"first", "last", "untyped": what
        became of their text, and of the first page "text", "state", "after", "before", "next"}."""
        out: list[dict] = []
        for page in untyped:
            how = ("added" if page["worked"] else "read" if rebuilt and page["text"] else "absent" if rebuilt else "marked")
            if out and how != "added" and out[-1]["untyped"] == how and out[-1]["last"] == page["page"] - 1:
                out[-1]["last"] = page["page"]
            else:
                out.append({**page, "first": page["page"], "last": page["page"], "untyped": how})
        return out

    def export_typed(self, target: str | Path | None, changes: str | Path | None, list_format: str = "word",
                     labels: dict | None = None, *, rebuilt: bool = False, pictures: str = 'mark', progress: Callable[[float], None] | None = None) -> dict:
        """The typed Word file with the proofreader's corrections in it (every other byte kept; ``rebuilt``: a new Ben-Yehuda file
        instead), and/or the list of changes as Word, CSV or text. A page of the scan that the typist left out is told in both: where it
        belongs stands its text, if the proofreader worked on it, or a line that it is missing. {"rows", "pages", "undone", "unwritten", "untyped": the
        numbers of those pages}. ``pictures`` and ``progress`` as in
        ``export``."""
        rebuilt = rebuilt and target is not None
        with self._lock:
            if not self.store.has_transcription():
                raise PartError("no_transcription")
            laid = self.store.transcription_stamp()
            data = self.store.typed_file() if target is not None and not rebuilt else None
        source = self._export_source(None, progress, "ben-yehuda" if rebuilt else "layout")
        found = self.review_changes(source)
        if self.store.transcription_stamp() != laid:
            raise PartError("bad_change")  # another typed text came meanwhile: the list and the places are not this one's
        left_out = self._untyped_runs(found["untyped"], rebuilt)
        if rebuilt:
            self.parts.export.export_docx(source, Path(target), preset="ben-yehuda", pictures=pictures)
        elif target is not None:
            if data is None or found["edits"] is None:
                raise PartError("no_typed_file")
            data = typed_word.patched(data, found["edits"])
            if left_out:
                data = typed_word.with_blocks(data, [(run["after"], run["before"], self._untyped_block(run)) for run in left_out])
            self.parts.export.write_file(Path(target), data)
        if changes is not None:
            rows = [(run["first"], {"page": numbers(run["first"], run["last"]), "untyped": run["untyped"]}) for run in left_out]
            rows = [row for _, row in sorted([(row["page"], row) for row in found["rows"]] + rows, key=lambda one: one[0])]
            self.parts.export.export_changes(rows, Path(changes), list_format, title=self.store.book().title,
                                             labels=labels)
        return {"rows": len(found["rows"]), "pages": found["pages"], "undone": found["undone"],
                "unwritten": 0 if rebuilt or target is None else found["unwritten"],
                "untyped": ", ".join(numbers(run["first"], run["last"]) for run in left_out)}

    def _untyped_block(self, run: dict) -> Callable[[bool], str]:
        text = run["text"] if run["untyped"] == "added" else None
        return lambda inside: self.parts.export.untyped_block(run["first"], run["last"], text, done=run["state"] == "done",
                                                              before=run["next"] if inside else "")

    def _ocr_words(self, pages: list[str]) -> list[list[str]]:
        """Each page's words as heocr read them, running heads and page numbers left out; [] for a page not read."""
        out = []
        laid = self.store.has_transcription()  # then the page's text is the typed one
        for page in pages:
            readings = self._heocr(page)
            text = self.store.text(page) if not laid else None
            if laid and readings:
                out.append([word.text for line in readings[0].lines if line.kind not in imported.SKIP_KINDS for word in line.words])
                continue
            out.append([t.text for line in text.lines if line.kind not in imported.SKIP_KINDS for t in line.tokens if t.text]
                       if readings and text is not None else [])
        return out

    def _page_edges(self, pages: list[str]) -> list[tuple[list[str], list[str]]]:
        """The running heads and page numbers read on each page: (those above its first line of text, those below it)."""
        out = []
        for page in pages:
            top, foot, begun = [], [], False
            for line in (self._heocr(page) or [Reading("", "", "empty")])[0].lines:
                if line.kind in imported.SKIP_KINDS:
                    (foot if begun else top).extend(word.text for word in line.words)
                else:
                    begun = True
            out.append((top, foot))
        return out

    def reference_diff(self, page: str) -> dict:
        """This page's lines beside its part of the reference text: {"reference": bool, "lines", "compared"}."""
        with self._lock:
            reference = self.store.reference(page)
            text = self.store.text(page)
            if reference is None or text is None:
                return {"reference": False, "lines": [], "compared": 0}
            return {"reference": True, **self.parts.deciding.reference_diff(text, reference)}

    def done(self, page: str) -> str | None:
        """"Page done". Returns the next page, or None after the last."""
        with self._lock:
            self._lay_now(page)
            before = self.store.page(page).state
            text = self._reviewed(page) or self._text(page)
            if before != "done" and any(token.review_source for token in text.tokens()):
                try:
                    self._save_with_undo_revision(text)
                except StaleText:
                    raise PartError("stale_page", page) from None
            self._complete(page, text, before)
        pages = self.store.book().pages
        at = pages.index(page) + 1
        return pages[at] if at < len(pages) else None

    def history(self) -> list[dict]:
        """Finished pages by working session, newest first. A page finished again counts in its latest session only."""
        latest: dict[str, dict] = {}
        for row in self.store.history():
            if isinstance(row.get("page"), str) and isinstance(row.get("session"), str):
                latest.pop(row["page"], None)
                latest[row["page"]] = row
        sessions: dict[str, dict] = {}
        for row in latest.values():
            day = sessions.setdefault(row["session"], {"session": row["session"], "pages": 0, **dict.fromkeys(editing.STATS, 0)})
            day["pages"] += 1
            for name in editing.STATS:
                value = row.get(name)
                day[name] += value if type(value) is int and value >= 0 else 0
        return sorted(sessions.values(), key=lambda row: row["session"], reverse=True)

    def _complete(self, page: str, text: PageText, before: str, finish: _FinishUndo | None = None, *,
                  corrected: bool = False) -> None:
        first = self.store.done_text(page) is None
        self.store.keep_done(page)
        self.store.change_page(page, state="done")
        if first:
            kind, readings = self._print(page), self._good(page)
            previous = self.store.weights()
            shadow = previous.learned_vote()
            check = None
            if shadow != Weights() and readings:
                hint = self._folio_hint(page)
                priors = self.parts.deciding.decide(page, readings, kind, Weights(), **hint)
                learned = self.parts.deciding.decide(page, readings, kind, shadow, **hint)
                check = self.parts.deciding.check_weights(pictures.shown(text), priors, learned)
            learning = self.parts.deciding.learn(Weights(), kind, readings, pictures.shown(text))
            self._adjust_learning(page, learning, 1, check)
            if finish is not None:
                finish.learning = learning
        if before != "done" or corrected:
            try:
                self.store.add_history({"session": self._started, "page": page, **editing.page_stats(text)})
            except OSError:
                pass  # the history is a count to look back on; the page itself is saved
            self.parts.donation.page_done(self.store, page, self.settings)
        self._wake.notify_all()

    def _adjust_learning(self, page: str, learning: Weights, direction: int, check: list[int] | None = None) -> None:
        """Undo subtracts this page's contribution while preserving other pages' counts."""
        previous = self.store.weights()
        weights = deepcopy(previous)
        for counts, delta in ((weights.letters, learning.letters), (weights.point_evidence, learning.point_evidence)):
            for kind, readers in delta.items():
                totals = counts.setdefault(kind, {})
                for reader, (right, asked) in readers.items():
                    prior_right, prior_asked = totals.get(reader, [0, 0])
                    totals[reader] = [prior_right + direction * right, prior_asked + direction * asked]
                    if totals[reader] == [0, 0]:
                        del totals[reader]
                if not totals:
                    del counts[kind]
        for pair, pages in learning.point_pairs.items():
            count = weights.point_pairs.get(pair, 0) + direction * pages
            if count:
                weights.point_pairs[pair] = count
            else:
                weights.point_pairs.pop(pair, None)
        if direction < 0:
            weights.checks.pop(page, None)
        elif check is not None:
            weights.checks[page] = check
        if weights != previous:
            self.store.save_weights(weights)
        if weights.for_vote() != previous.for_vote():
            pages = self.store.book().pages
            at = pages.index(page) + 1
            self._revotes = dict.fromkeys(pages[at:] + pages[:at])
            self._weight_generation += 1

    def set_split(self, source_index: int, at: float | None, rotation: int | None = None) -> list[str]:
        """Cut a source page again. Readings of the old cut that are being made now are thrown away when they come. A page that was
        worked on keeps its work: its halves share it by its place on the scan (``recut.py``), and ``undo_split`` takes the cut back."""
        with self._scans, self._wake:
            old = [p for p in self.store.book().pages if self.store.page(p).source_index == source_index]
            pages = [self.store.page(p) for p in old]
            if any(p.state in ("open", "done") or corrected(self.store, p.id) for p in pages):
                return self._share(source_index, pages, at, rotation)
            new = self.parts.intake.set_split(self.store, source_index, at, rotation)
            self._recuts.pop(source_index, None)
            self._pages_replaced(old, new)
            return new

    def _share(self, source_index: int, pages: list[Page], at: float | None, rotation: int | None) -> list[str]:
        for tries in (1, 2, 3):
            try:
                return self._share_once(source_index, pages, at, rotation)
            except StaleText:  # another window saved one of the pages meanwhile: with what it saved
                pages = [self.store.page(p.id) for p in pages if p.id in self.store.book().pages]
                if not pages or tries == 3:
                    raise PartError("stale_page") from None
        raise AssertionError

    def _share_once(self, source_index: int, pages: list[Page], at: float | None, rotation: int | None) -> list[str]:
        old = [p.id for p in pages]
        if at is not None and not 0 < at < 1:
            raise ValueError("invalid split")
        if rotation is not None and rotation != pages[0].rotation:
            raise PartError("cut_turn")
        if at == next((p.crop[0] for p in pages if p.side == "right"), None):
            return old
        sheets = [self.store.sheet(p) for p in old]  # first: what changes after this is noticed when the pages are replaced
        if self.store.has_transcription():
            raise PartError("cut_typed")  # the typed file knows its words by their page
        if any(self.store.has_other_text(p) for p in old):
            raise PartError("cut_other_text")
        if any(text is not None and text.schema > SCHEMA for s in sheets for text in (s.text, s.done)):
            raise PartError("newer_page")
        if any(s.text is None and not any(r.status == "empty" for r in s.readings.values()) for s in sheets):
            raise PartError("not_read_yet")  # a page without its text would stay without it
        new = recut.again(sheets, at)
        if recut.words(new) != recut.words(sheets):
            raise PartError("bad_change")  # never: but better no cut than a lost word
        steps = {name: {p: value[p] for p in old if p in value} for name in _STEPS for value in [getattr(self, name)]}
        pending = self._second_pass
        # A different window may save immediately after replace_pages publishes the new ids.
        prepared = [(_unseen(sheet.text), sheet.reference) for sheet in new]
        cut = self.store.replace_pages(old, new)
        ids = cut["new"]
        self._recuts.setdefault(source_index, []).append(
            _Recut(old, ids, dict(zip(ids, prepared, strict=True)), steps, pending))
        if waiting := [p for p in pending if p in old]:  # still to check again: so are the new ones
            where = pending.index(waiting[0])
            rest = [p for p in pending if p not in old]
            self._move_pass(rest[:where] + ids + rest[where:])
        self._donate_again(old, ids)
        self._pages_replaced(old, ids)
        return ids

    def undo_split(self, page: str) -> list[str]:
        """Take back the last cut or join of a page somebody had worked on: the pages are as they were before it. Returns them.
        PartError("cut_changed") when one of the new pages was worked on since: joining them keeps that work."""
        with self._scans, self._wake:
            source = self.store.page(page).source_index
            done = self._recuts.get(source)
            if not done:
                raise PartError("bad_change")
            last = done[-1]
            if self.store.has_transcription() or not set(last.new) <= set(self.store.book().pages):
                raise PartError("cut_changed")
            for p, (text, reference) in last.texts.items():
                sheet = self.store.sheet(p)  # put_back verifies this snapshot under the writer lock
                # The page may have saved successfully even if appending its history failed.
                if _unseen(sheet.text) != text or sheet.reference != reference:
                    raise PartError("cut_changed")
            try:
                self.store.put_back(last.new, last.old)
            except StaleText:
                raise PartError("cut_changed") from None
            done.pop()
            if self._second_pass != last.pending:
                self._move_pass([p for p in last.pending if p in last.old or p in self._second_pass])
            self._donate_again(last.new, last.old)
            self._pages_replaced(last.new, last.old)
            for name, values in last.steps.items():  # the page's own steps back go on from here
                getattr(self, name).update(values)
            return last.old

    def _donate_again(self, old: list[str], new: list[str]) -> None:
        for page in old:
            try:
                self.parts.donation.page_reopened(self.store, page)
            except OSError:
                traceback.print_exc()
        for page in new:
            if self.store.page(page).state == "done":
                try:
                    self.parts.intake.prepare_scan(self.store, page)
                    self.parts.donation.page_done(self.store, page, self.settings)
                except (PartError, OSError, ValueError):
                    traceback.print_exc()  # the cut is made; the page waits in the list of finished pages not sent

    def _pages_replaced(self, old: list[str], new: list[str]) -> None:
        self._repeat_sources = None
        self._related_sources.clear()
        for page in {*old, *new}:
            self._cut[page] = self._cut.get(page, 0) + 1
            self._clear_undo(page)
            self._revotes.pop(page, None)
            self._counts.pop(page, None)
            self._tried = {t for t in self._tried if t[0] != page}
        self._wake.notify_all()

    def keep_whole(self, page: str) -> None:
        """This wide scan is one page: the window does not ask about it again. What was read stays."""
        with self._lock:
            self.store.change_page(page, one_page=True)

    def export(self, target: str | Path, *, preserve_lines: bool = False, preset: str = 'layout', pictures: str = 'mark',
               pages: tuple[int, int] | None = None, progress: Callable[[float], None] | None = None) -> dict:
        """``pictures``: at their places in a Ben-Yehuda file a "mark", the "picture" cut from the scan, or "none"."""
        source = self._export_source(pages, progress, preset, layout_scans=preset == "layout")
        if preset == 'ben-yehuda':
            return self.parts.export.export_docx(source, Path(target), preset=preset, pictures=pictures)
        if preset != 'layout':
            return self.parts.export.export_docx(source, Path(target), preset=preset)
        if preserve_lines:
            return self.parts.export.export_docx(source, Path(target), preserve_lines=True)
        return self.parts.export.export_docx(source, Path(target))

    def export_text(self, target: str | Path, *, keep_marks: bool = True, preset: str = 'layout', pictures: str = 'mark',
                    pages: tuple[int, int] | None = None, progress: Callable[[float], None] | None = None) -> dict:
        if preset == 'ben-yehuda':
            return self.parts.export.export_text(self._export_source(pages, progress, preset), Path(target), keep_marks=keep_marks,
                                                 preset=preset, pictures=pictures)
        return self.parts.export.export_text(self._export_source(pages, progress, preset), Path(target), keep_marks=keep_marks, preset=preset)

    def _export_source(self, pages: tuple[int, int] | None, progress: Callable[[float], None] | None, preset: str,
                       *, layout_scans: bool = False) -> _ReviewExport:
        with self._lock:
            self._laid()
            chosen = self._range(pages)
        return _ReviewExport(self, chosen, progress, pictures=layout_scans or preset == 'ben-yehuda')

    def _range(self, pages: tuple[int, int] | None) -> tuple[int, int] | None:
        """Pages first to last as numbers from 1, kept inside the book; None for the whole book."""
        if pages is None:
            return None
        count = len(self.store.book().pages)
        first, last = pages
        if not (isinstance(first, int) and isinstance(last, int)) or isinstance(first, bool) or isinstance(last, bool):
            raise PartError('bad_change')
        first, last = max(1, first), min(count, last)
        if first > last:
            raise PartError('bad_change')
        return (first, last) if (first, last) != (1, count) else None

    # -- helpers -----------------------------------------------------------------------------------

    def _repeat_answers(self, page: str, sources: dict[str, dict[str, str]] | None = None) -> dict[str, tuple[str, str]]:
        """What was chosen for a doubtful word, for the same word on this page. ``sources``: the choices as they were earlier."""
        if sources is None and self._repeat_sources is None:
            self._repeat_sources = {
                p: answers for p in self.store.book().pages
                if (answers := self.store.repeat_answers(p))
            }
        sources = self._repeat_sources if sources is None else sources
        answers = {}
        conflicts = set()
        for source, choices in sources.items():
            for key, value in choices.items():
                previous = answers.setdefault(key, (value, source))
                if previous[0] != value:
                    conflicts.add(key)
        for key in conflicts:
            del answers[key]
        answers.update((key, (value, page)) for key, value in sources.get(page, {}).items())
        return answers

    def _reviewed(self, page: str, choices: dict[str, dict[str, str]] | None = None) -> PageText | None:
        with self._lock:
            text = self._whole_text(page)
            if text and self.store.page(page).state != "done":
                editing.apply_repeats(text, self._repeat_answers(page, choices))
            return text

    def _text(self, page: str) -> PageText:
        with self._lock:
            text = self._whole_text(page)
        if text is None:
            raise PartError("not_read_yet", page)
        return text

    def _whole_text(self, page: str) -> PageText | None:
        """The page's text. When its file was damaged and there is no finished text to go back to, it is drafted again."""
        text = self.store.text(page)
        if text is None and self.store.text_lost(page) and self._good(page) and self._draft(page):
            text = self.store.text(page)
        return text

    def _print(self, page: str) -> str:
        return self.store.page(page).print or self.store.book().print

    def _good(self, page: str) -> dict[str, Reading]:
        return {name: r for name, r in self.store.readings(page).items() if r.status == "ok"}

    def _heocr(self, page: str) -> list[Reading]:
        good = [r for r in self._good(page).values() if r.family == "heocr"]
        return good[:1]

    def _vote_inputs(self, page: str) -> tuple[PageText | None, dict[str, Reading]]:
        if self.store.page(page).state == 'done':
            return None, {}
        current = self.store.text(page)
        return current, self._good(page) if current is not None else {}

    def _keep_vote(self, page: str, current: PageText, draft: PageText) -> bool:
        updated = self.parts.deciding.refresh_weights(draft, current)
        keep_newer(updated, current)
        if self._undo.get(page):
            self._undo_votes[page] = draft
        if updated != current:
            try:
                self._save_with_undo_revision(updated)
            except StaleText:
                return False
            self._drop_redo(page)  # the undone texts were voted with the old weights
            return True
        return False

    def _refresh_votes(self) -> None:
        while True:
            with self._wake:
                self._wake.wait_for(lambda: not self._searches or self._closing.is_set())
                if self._closing.is_set():
                    return
                page = next((p for p in self._revotes if p != self._visible), None)
                if page is None:
                    self._wake.wait()
                    continue
                current, readings = self._vote_inputs(page)
                if current is None or not readings:
                    self._revotes.pop(page)
                    continue
                generation, cut = self._weight_generation, self._cut.get(page, 0)
                kind, weights = self._print(page), self.store.weights().for_vote()
                hint = self._folio_hint(page)
                self._voting = page
            try:
                draft = self.parts.deciding.decide(page, readings, kind, weights, **hint)
                with self._wake:
                    if (self._closing.is_set() or page == self._visible or page not in self._revotes
                            or generation != self._weight_generation or cut != self._cut.get(page, 0)):
                        continue
                    if self.store.page(page).state == 'done':
                        self._revotes.pop(page)
                        continue
                    if self.store.text(page) != current:
                        continue  # another edit or reading changed the draft while the vote ran
                    changed = self._keep_vote(page, current, draft)
                    self._revotes.pop(page)
            except Exception:  # noqa: BLE001 - leave the saved draft usable if a vote fails
                traceback.print_exc()
                with self._wake:
                    if generation == self._weight_generation:
                        self._revotes.pop(page, None)
                continue
            finally:
                with self._wake:
                    self._voting = None
                    self._wake.notify_all()
            if changed:
                self._notify('page', {'page': page})

    # -- the readers at work -----------------------------------------------------------------------

    def _prepare_next_scan(self) -> None:
        """Render one page ahead as soon as the displayed scan is on disk."""
        attempted = set()
        while not self._closing.is_set():
            with self._wake:
                pages = self.store.book().pages
                visible = self._visible
                following = self._current + 1
                if visible is None or following >= len(pages) or not self.store.scan(visible).is_file():
                    self._wake.wait()
                    continue
                page = pages[following]
                key = page, self._cut.get(page, 0)
                if key in attempted or self.store.scan(page).is_file():
                    self._wake.wait()
                    continue
            with self._scans:
                with self._wake:
                    if self._closing.is_set() or visible != self._visible or key[1] != self._cut.get(page, 0):
                        continue
                    attempted.add(key)
                try:
                    self.scan(page)
                except (OSError, PartError):
                    pass  # explicit opening still prepares the image and reports failures

    def _wanted(self, page: str, reader: Reader, book) -> bool:
        if (page, reader.id) in self._busy or (page, reader.id) in self._tried or self._not_ready(reader):
            return False
        if reader.family != "heocr" and reader.family not in book.families:
            return False
        done = self.store.page_folder(page) / "readings"
        if (done / f"{reader.id}.json").is_file():
            return False
        if reader.family == "gemini" and (done / f"{PASTED}.json").is_file() and not book.api_despite_paste:
            return False
        return self.store.page(page).state != "done"

    def _not_ready(self, reader: Reader) -> str:
        at, code = self._ready.get(reader.id, (-READY, ""))
        if time.monotonic() - at >= READY:
            code = reader.ready()
            self._ready[reader.id] = (time.monotonic(), code)
        return code

    def _next_job(self, readers: list[Reader]) -> tuple[str, Reader] | None:
        book = self.store.book()
        here = min(self._current, max(0, len(book.pages) - 1))
        near = list(range(here, min(len(book.pages), here + 1 + AHEAD)))
        order = near + ([i for i in range(len(book.pages)) if i not in near] if self._all else [])
        for at in order:
            for reader in readers:
                if self._wanted(book.pages[at], reader, book):
                    return book.pages[at], reader
        return None

    def _work(self, readers: list[Reader]) -> None:
        while not self._closing.is_set():
            with self._wake:
                try:
                    job = self._next_job(readers)
                except Exception:  # noqa: BLE001 - a file that cannot be read now (in iCloud, held by another program): look again soon
                    traceback.print_exc()
                    self._wake.wait(RETRY)
                    continue
                if job is None:
                    self._wake.wait(30)
                    continue
                self._busy.add((job[0], job[1].id))
                cut = self._cut.get(job[0], 0)
            try:
                self._read(*job, cut)
            except Exception:  # noqa: BLE001 - a reader's bug must not stop the others
                traceback.print_exc()
                try:
                    self._save(job[0], cut=cut, reading=Reading(reader=job[1].id, family=job[1].family, status="failed", reason="bug", created=now()))
                except Exception:  # noqa: BLE001 - nothing could be written (a full disk): this reader waits, and is not lost
                    traceback.print_exc()
                    with self._wake:
                        self._wake.wait(RETRY)
            finally:
                with self._wake:
                    self._busy.discard((job[0], job[1].id))
                    self._progress.pop((job[0], job[1].id), None)
                    self._wake.notify_all()
                self._notify("page", {"page": job[0]})

    def _read(self, page: str, reader: Reader, cut: int) -> None:
        with self._lock:
            if cut != self._cut.get(page, 0):
                return
            if self.store.page(page).state == "new":
                self.store.change_page(page, state="reading")
        self._notify("page", {"page": page})
        book = self.store.book()
        reserved = recorded = 0.0
        finished = False

        def reserve(amount: float) -> bool:
            nonlocal reserved
            with self._wake:
                while not (finished or self._closing.is_set()):
                    spent, cap = self.store.spent(), self.store.book().cap_usd
                    if spent + amount > cap:
                        return False
                    if spent + self._held + amount <= cap:
                        self._held += amount
                        reserved = amount
                        return True
                    self._wake.wait(1)  # another reading may cost less than its reservation
            return False

        def reserve_retry(cost: float, amount: float) -> bool:
            nonlocal reserved, recorded
            with self._wake:
                if finished or self._closing.is_set():
                    return False
                if cost:
                    self.store.add_cost(reader.id, page, cost)
                    recorded = cost
                # Release the original hold before waiting, so concurrent
                # retries cannot keep one another from reserving the halves.
                self._held -= reserved
                reserved = 0.0
                self._wake.notify_all()
                return reserve(amount)

        def tell(progress: Progress) -> None:
            # Without the lock: a reader never waits for the window here, nor the window for a reader.
            if not finished:
                told = dump(progress)
                self._progress[page, reader.id] = told
                self._notify("progress", {"page": page, "reader": reader.id, **told})

        job = PageJob(page=page, scan=self.scan(page), print=self._print(page), instructions=book.instructions,
                      reserve_retry=reserve_retry if reader.paid else None, tell=tell)
        most = reader.estimate(job) if reader.paid else 0.0
        if most and not reserve(most):
            if self._closing.is_set():
                return
            with self._wake:
                self._tried.add((page, reader.id))  # no file: it is asked again when the cap is raised
            self._notify("over_cap", {"page": page, "reader": reader.id})
            return
        started = time.monotonic()
        reading = None
        try:
            reading = reader.read(job, self._closing)
        finally:
            with self._wake:
                finished = True
                self._held -= reserved
                try:
                    if reading and reading.cost_usd > recorded:
                        self.store.add_cost(reader.id, page, reading.cost_usd - recorded)
                finally:
                    self._wake.notify_all()
        if self._closing.is_set() and reading.status != "ok":
            return
        reading = replace(reading, seconds=round(time.monotonic() - started, 1), created=reading.created or now())
        self._save(page, reading, cut, expected_print=job.print if reader.family == "heocr" else None)

    def _read_folio(self, page: str) -> int | None:
        if self.store.page(page).state == "done" and (text := self.store.text(page)):
            values = {int(value) for line in text.lines if line.kind == "page_number"
                      and (value := folio_value(line.text)) is not None}
            return next(iter(values)) if len(values) == 1 else None
        return observed_folio(self._good(page).values())

    def _folio_hint(self, page: str) -> dict[str, int]:
        pages = self.store.book().pages
        index = pages.index(page)
        before = self._read_folio(pages[index-1]) if index else None
        after = self._read_folio(pages[index+1]) if index+1 < len(pages) else None
        if before is not None and after is not None and after - before == 4:
            return {"expected_folio": before + 2}  # Only every second page has its number, or only those were scanned.
        neighbours = {value for value in (None if before is None else before+1,
                                          None if after is None else after-1)
                      if value is not None and value > 0}
        return {"expected_folio": neighbours.pop()} if len(neighbours) == 1 else {}

    def _draft(self, page: str, *, imported_now: bool = False, read_now: bool = False) -> bool:
        good = self._good(page)
        state = self.store.page(page).state
        if state == "done" or not good and not imported_now:
            return False
        stamp = self.store.text_stamp(page)
        current = self.store.text(page)
        weights = self._visible_weights if page == self._visible else self.store.weights().for_vote()
        transcription = self.store.transcription(page)
        if not good and transcription is None and current is None:
            return False
        if imported_now and current and transcription is not None:
            current = imported.pending_answers(current)
        if current and not current.readings and not any(token.by == "user" for token in current.tokens()):
            current_words = None  # typed text on an image that nobody had read: nothing of it was decided
        else:
            current_words = current
        if transcription is not None and (read_now or imported_now):
            good = imported.column_readings(good, transcription[0])
        if current and current.schema > SCHEMA:
            if read_now:
                self._left_out.add(page)
            return False
        draft = None
        if read_now and transcription is not None and current_words:
            separate = imported.separated_readings(current_words, good)
            if separate:
                # The other saved reader may still have the old, joined rows.
                fresh = self.parts.deciding.decide(page, separate, self._print(page), weights, **self._folio_hint(page))
                laid = imported.apply(fresh, transcription[0], integrity=transcription[1],
                                      **self._small_marks(), readings=separate.values())
                draft = imported.restore_answers(current_words, laid)
                if draft is not None:
                    good = separate
        if draft is None:
            anew = transcription is not None and not imported_now and current_words is not None and imported.untouched(current_words)
            known = (None if anew else imported.held(current_words) if current_words and transcription is not None and not imported_now
                     else current_words)
            draft = (self.parts.deciding.decide(page, good, self._print(page), weights, known, **self._folio_hint(page)) if good
                     else PageText(page))
            if transcription is not None and not good and imported_now and current_words and not current_words.readings:
                draft = imported.unread_again(current_words, transcription[0])
            elif transcription is not None:
                draft = imported.apply(draft, transcription[0], integrity=transcription[1],
                                       **self._small_marks(), readings=good.values(),
                                       before=None if imported_now or anew else current_words)
                if anew:
                    imported.seen_before(draft, current_words)
        if current:
            draft.revision = current.revision
            if not keep_newer(draft, current):
                if not imported_now:
                    if read_now:
                        self._left_out.add(page)
                    return False  # the page stays as it is: the newer version will put this reading into it
                self.store.keep_other_text(page, current)  # the person brought another text: what was here stays beside it
        self._left_out.discard(page)
        draft.readings = sorted(good)
        if page != self._visible:
            self._revotes.pop(page, None)
        if self.store.text_stamp(page) != stamp:
            return False  # another computer's text came while this draft was made; its revision may well be the same
        if current and replace(draft, revision=current.revision) == current:
            return False
        self._about_to_change(page)
        try:
            self.store.save_text(draft, check_revision=True)
        except StaleText:
            return False
        self._clear_undo(page)  # the undo steps belong to the previous draft
        if state in ("new", "reading"):
            self.store.change_page(page, state="ready")
        return True

    def _save(self, page: str, reading: Reading, cut: int | None = None, *, expected_print: str | None = None) -> None:
        """Keep a reading, and make the page's draft again."""
        changed = [page]
        with self._lock:
            pages = self.store.book().pages
            if page not in pages or cut is not None and cut != self._cut.get(page, 0):
                return  # the spread was cut elsewhere while this was read
            if expected_print is not None and expected_print != self._print(page):
                return
            index = pages.index(page)
            local = reading.family == "heocr"
            old_folio = self._read_folio(page) if local else None
            self.store.save_reading(page, replace(reading, page=page))
            if reading.status != "ok":
                self._tried.add((page, reading.reader))

            self._draft(page, read_now=reading.status == "ok")
            if local and self._read_folio(page) != old_folio:
                for i in (index-1, index+1):
                    if 0 <= i < len(pages) and self.store.page(pages[i]).state == "ready" and self._draft(pages[i]):
                        changed.append(pages[i])
        for updated in changed:
            self._notify("page", {"page": updated})
        if local and self._review_read is not None:
            self._review_step(page)
        elif local:
            self._match_again()

    def review_view(self) -> dict | None:
        """{"state": "reading" | "laid" | "failed", "read", "pages", "error"} for a book opened for review, else None."""
        review = self.store.review()
        if review is None:
            return None
        pages = len(self.store.book().pages)
        if review.get("laid"):
            return {"state": "laid", "read": pages, "pages": pages, "error": ""}
        if review.get("error"):
            return {"state": "failed", "read": 0, "pages": pages, "error": review["error"]}
        read = self._review_read
        return {"state": "reading", "read": len(read) if read is not None else pages, "pages": pages, "error": ""}

    def _review_step(self, page: str) -> None:
        """A local reader answered for ``page``: once every page has an answer, lay the typed file over the book."""
        with self._lock:
            if self._review_read is None:
                return
            self._review_read.add(page)
            ready = len(self._review_read) >= len(self.store.book().pages)
            if ready:
                self._review_read = None
        if ready:
            self._lay_review()
        self._notify("review", self.review_view() or {})

    def _lay_waiting(self) -> None:
        self._lay_review()
        self._notify("review", self.review_view() or {})

    def _lay_review(self) -> None:
        found = self.store.review_file()
        review = self.store.review() or {}
        if found is None:
            return
        data, text = found
        try:
            if data is not None:
                typed = typed_word.read(data)
                self.import_transcription(typed.text, typed=typed, typed_file=data)
            else:
                self.import_transcription(text or "")
        except PartError as error:
            if not self._closing.is_set():
                self.store.finish_review(error.code)
            return
        except (OSError, ValueError):
            self.store.finish_review("unreadable")
            return
        if not self._closing.is_set():  # closed on the way: the file waits, and is laid when the book opens again
            self.store.finish_review()

    def send_now(self) -> None:
        """Wake the sender: pages were just queued outside ``done``."""
        with self._wake:
            self._wake.notify_all()

    def _donate(self) -> None:
        while not self._closing.is_set():
            try:
                self.parts.donation.send_waiting(self.settings, self._closing)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            with self._wake:
                self._wake.wait(60)


@dataclass
class _Cut:
    """The typed text cut to the images."""

    found: dict[str, str]  # page -> its part
    starts: dict[str, int]  # page -> where its part starts in the text, when that is known
    left: list[str]
    unsure: list[str]
    record: dict  # what ``Store.typed_match`` keeps


_AROUND = 50  # so many words before and after a start are shown to choose from


def _opening(words: list[str]) -> str:
    return " ".join(words[:7])


def _by_starts(text: str, pages: list[str], starts: list[int | None], unsure, ways: list[str], few: int) -> _Cut:
    parts = imported.parts_from(text, starts)
    return _Cut({pages[n]: part for n, part in parts.items()}, {pages[n]: starts[n] for n in parts}, [], [],
                {"how": "text", "few": few, "ways": ways, "parts": [], "match": [], "doubt": False, "look": bool(few or unsure),
                 "starts": list(starts), "unsure": list(unsure)})


def _found_in_order(text: str, parts: list[str | None]) -> list[int | None] | None:
    """Where each part starts in the text, by its words; None when one is not there after the one before it."""
    words = list(re.finditer(r"\S+", text))
    plain, cursor, out = [m.group() for m in words], 0, []
    for part in parts:
        head = (part or "").split()
        if not head:
            out.append(None)
            continue
        at = next((k for k in range(cursor, len(plain) - len(head) + 1) if plain[k] == head[0] and plain[k:k + len(head)] == head), None)
        if at is None:
            return None
        out.append(words[at].start())
        cursor = at + len(head)
    return out


def _room(text: str, starts: list[int | None], n: int) -> tuple[int, int] | None:
    """Between which places image ``n`` may start: after the first word of the image before it, and before the next one's."""
    if not starts:
        return None
    before = [at for at in starts[:n] if at is not None]
    after = next((at for at in starts[n + 1:] if at is not None), len(text))
    if not before and (n == 0 or starts[n] is None):
        return None  # the text starts here, or on an image after this one
    low = before[-1] + 1 if before else 0
    return (low, after) if re.search(r"\S", text[low:after]) and (low == 0 or re.search(r"\s\S", text[low:after])) else None


def _start_at(text: str, starts: list[int | None], n: int, at: int | None) -> list[int | None]:
    """The starts after the proofreader said where image ``n`` starts, or (None) that nothing was typed from it. The first image with
    text has the text from its beginning: when that one is moved on, the words before it go to the image before."""
    if not starts:
        raise PartError("bad_change")
    new = list(starts)
    room = _room(text, starts, n)
    if at is not None:
        if room is None or not room[0] <= at < room[1] or text[at].isspace() or (at and not text[at - 1].isspace()):
            raise PartError("bad_change")
    elif sum(start is not None for start in starts) < 2:
        raise PartError("bad_change")  # the text has to be somewhere
    new[n] = at
    first = next(k for k, start in enumerate(new) if start is not None)
    if new[first]:
        if at is not None and first == n:
            new[n - 1] = 0
        else:
            new[first] = 0
    return new


def _typed_places(text: str, kept: list[int], found: dict[str, str], typed: typed_word.Typed, starts: dict[str, int],
                  read: list[list[str]], pages: list[str]) -> tuple[dict[str, str], dict[str, list]]:
    """Each page's part with its footnotes after it, and where each of its words is in the typed Word file: for each word,
    its letters' places (``typed_word.pack``) and the place of the space before it, or None. A note goes after the text that
    refers to it, or on the later image it was read from: notes printed together at the end of a chapter, or one that goes on
    at the foot of the next page. ``read``: the words read from each of the book's ``pages``."""
    places = [typed.places[k] for k in kept]

    def mapped(whole: str, at: list, a: int, b: int) -> list:
        """The words of ``whole`` from ``a`` to ``b``; ``at``: the place of each of its letters."""
        words = []
        for m in re.finditer(r"\S+", whole[a:b]):
            first, last = a + m.start(), a + m.end()
            space = at[first - 1] if first and whole[first - 1].isspace() else None
            words.append([typed_word.pack(at[first:last]), typed_word.pack([space])[0] if space else None])
        return words

    parts: dict[str, str] = {}
    maps: dict[str, list] = {}
    spans: dict[str, tuple[int, int]] = {}
    cursor = 0
    for page, part in found.items():
        start = starts[page] if page in starts else text.find(part, cursor)
        if start < 0:
            start = text.find(part)
        parts[page] = part
        if start < 0:
            continue
        spans[page] = (start, start + len(part))
        cursor = start + len(part)
        maps[page] = mapped(text, places, start, start + len(part))

    notes, on = [], []  # the notes some image's text refers to, and which
    for note in typed.notes:
        at = bisect_left(kept, note.at)
        page = next((page for page, (a, b) in spans.items() if a <= at and not text[b:at].strip()), None)  # also after a space
        body, note_kept = imported.clean_kept(note.text)
        if page is not None and body.strip():
            notes.append((body, [note.places[i] for i in note_kept]))
            on.append(pages.index(page))
    homes = imported.note_homes([body for body, _ in notes], on, [found.get(page, "") for page in pages], read)
    put = []
    for (body, at), home in zip(notes, homes):
        words = [m.start() for m in re.finditer(r"\S+", body)]
        edges = [words[n] for _, n in home] + [len(body)]
        edges[0] = 0
        put += [(image, body, at, a, b) for (image, _), a, b in zip(home, edges, edges[1:])]
    for image, body, at, a, b in put:
        page = pages[image]
        if page in parts and page not in maps:
            continue  # its text was not found in the file, so nothing on it can be put back there
        inside = body[a:b].rstrip()
        parts[page] = parts[page] + "\n\n" + inside if parts.get(page) else inside
        maps.setdefault(page, []).extend(mapped(body, at, a, b))
    return parts, maps
