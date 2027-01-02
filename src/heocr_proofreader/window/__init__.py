"""The desktop window and its narrow bridge to an open book."""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import webbrowser
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Callable
from uuid import uuid4

from heocr_proofreader import __version__, intake, report, services, typed_word, updates
from heocr_proofreader.parts import Notify, PartError, file_problem
from heocr_proofreader.settings import CONSENT_VERSION, Settings, app_folder
from heocr_proofreader.store import Store, now
from heocr_proofreader.workflow import UNDO, Session, set_consent

from .credits import catalog
from .failure import describe
from .search import BookSearch
from .word import read_word

UI = Path(__file__).resolve().parent / "ui"
SESSION_CALLS = {
    "book_view", "page_view", "show", "peek", "edit", "done", "next_place", "line_choices", "related_word", "looked",
    "set_book", "set_page_print", "replace_words", "set_split", "undo_split", "keep_whole", "read_all", "read_again", "paste", "completion", "history",
    "reference_diff", "keep_text", "found_pictures", "start_second_pass", "review_again",
}
REFERENCE_MAX_BYTES = 32 * 1024 * 1024


def read_reference(path: Path) -> str:
    """A reference .txt as text: UTF-8 (with or without a BOM), else the older Hebrew Windows encoding. A .docx gives its
    body text, paragraphs apart, like the Word file of a pasted book."""
    if path.suffix.lower() == ".docx":
        try:
            text = read_word(path)
        except PartError as error:
            raise ValueError(error.code) from error
        if len(text.encode("utf-8")) > REFERENCE_MAX_BYTES:
            raise ValueError("reference text too large")
        return text
    data = path.read_bytes()
    if len(data) > REFERENCE_MAX_BYTES:
        raise ValueError("reference text too large")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1255")
    if not text.strip():
        raise ValueError("empty reference text")
    return text
BOOK_FIELDS = {"title", "public_domain", "scan_from", "instructions", "print", "families", "api_despite_paste", "cap_usd"}
PAID = {"gemini", "claude"}
READERS = {"heocr", "heocr-n2"} | PAID
KEY_CODES = {"bad_key", "no_network", "no_quota", "slow", "busy", "bad_answer", "bug", "no_key"}


def _strings() -> dict:
    return json.loads((UI / "strings.json").read_text(encoding="utf-8"))


def page_html(bridge: str = "") -> str:
    """Assemble the offline page. The localhost preview supplies its own bridge."""
    def read(name: str) -> str:
        return (UI / name).read_text(encoding="utf-8")

    strings = json.dumps(_strings(), ensure_ascii=True).replace("<", "\\u003c")
    topics = json.dumps(json.loads(read("help.json")), ensure_ascii=True).replace("<", "\\u003c")
    info = json.dumps(dict(report.details(), address=report.EMAIL)).replace("<", "\\u003c")
    script = f"{bridge}\nconst REPORT_INFO = {info};\nconst STRINGS = {strings};\nconst HELP = {topics};\nconst APP_VERSION = {json.dumps(__version__)};\n{read('reader-notice.js')}\n{read('band.js')}\n{read('pictures.js')}\n{read('differences.js')}\n{read('proofreader.js')}\n{read('credits.js')}\n{read('help.js')}"
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode("ascii")

    def font_url(match: re.Match[str]) -> str:
        encoded = base64.b64encode((UI / match[1]).read_bytes()).decode("ascii")
        return f'url("data:font/woff2;base64,{encoded}")'

    fonts = re.sub(r"url\((fonts/[a-z0-9-]+\.woff2)\)", font_url, read("fonts.css"))
    style = f"{fonts}\n{read('style.css')}\n{read('way-in.css')}\n{read('readers.css')}\n{read('messages.css')}\n{read('credits.css')}"
    # pywebview's native DOM drop registration uses evaluate_js (which wraps eval).
    return (read("index.html").replace("SCRIPT_HASH", digest)
            .replace("DOM_EVAL", "" if bridge else " 'unsafe-eval'")
            .replace("PREVIEW_CONNECT", "connect-src 'self';" if bridge else "")
            .replace("INLINE_STYLE", style).replace("INLINE_ICONS", read("icons.svg"))
            .replace("INLINE_SCRIPT", script))


# How long a book that book_download found ready opens without being listed again: the window opens it right after.
READY_FOR = 10


class _Download:
    """A book's files brought back from iCloud in a daemon thread: one per book, however often the window asks."""

    def __init__(self, store: Store) -> None:
        self.left = self.total = 0
        self.failed = False
        self.file = ""  # the one that did not come, within the book's folder
        self.done = Event()
        Thread(target=self._run, args=(store,), daemon=True).start()

    def _progress(self, left: int, total: int) -> None:
        self.left, self.total = left, total

    def _run(self, store: Store) -> None:
        try:
            store.download(self._progress)
        except OSError as error:  # no network, or iCloud refused: asking again starts a new download
            self.failed = True
            if error.filename and Path(error.filename) != store.folder:
                self.file = os.path.relpath(error.filename, store.folder).replace(os.sep, "/")
        finally:
            self.done.set()


def _digest(path: Path) -> bytes | None:
    try:
        return hashlib.sha256(path.read_bytes()).digest()
    except OSError:
        return None


class Api:
    """Only public methods are callable from the page."""

    def __init__(self, settings: Settings, position_file: Path | None = None) -> None:
        self._settings, self._window, self._session = settings, None, None
        self._lock = Lock()
        self._event_lock = Lock()
        self._drop_setup = Lock()
        self._reporting = Lock()
        self._report_id = uuid4().hex
        self._review_pair: dict[str, Path] = {}  # only native picker results, held until comparison starts
        self._adding = Lock()  # one new book is made at a time
        self._exporting = Lock()  # one file is written at a time, and nothing else waits for it
        self._export_cancelled = Event()
        self._closing = Event()
        self._unsaved = self._close_refused = False  # typed text in the editor; closing was refused once because of it
        self._library_lock = Lock()
        self._library_done = Event()
        self._lists_written: dict[Path, bytes] = {}  # the lists of changes this window saved, as their sha256
        self._downloads: dict[str, _Download] = {}  # books being brought back from iCloud before they open
        self._download_lock = Lock()
        self._ready: dict[str, float] = {}  # books book_download just found ready: when, so open_book need not list them again
        self._library_done.set()
        self._library_stale = False
        self._library_result: list[dict] | dict = []
        self._update_url: str | None = None
        self._dropped: list[Path] = []
        self._generation = 0
        self._pending: dict[tuple, dict] = {}
        self._position_file = position_file or app_folder() / "window-positions.json"
        self._book_id: str | None = None
        self._opened_at = ""
        self._last_export: Path | None = None
        self._credits: tuple[dict, tuple[str, ...]] | None = None
        self._shown_page: str | None = None
        self._preview: dict | None = None
        self._page_ids: tuple[str, ...] = ()
        self._search = BookSearch()
        self._undo_groups: dict[str, list[int]] = {}
        self._redo_groups: dict[str, list[int]] = {}  # the groups undo took back, last first out
        self._changed_transcripts: set[str] = set()
        try:
            saved = json.loads(self._position_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        self._positions = saved if isinstance(saved, dict) else {}
        self._typed_files_file = self._position_file.with_name("typed-files.json")  # not in the book: a path is of this computer only
        self._typed_files = self._read_typed_files()

    def _event(self, generation: int, name: str, data: dict) -> None:
        # Session can call this while holding its own lock. Never call back from here.
        with self._event_lock:
            if generation == self._generation:
                self._pending[name, data.get("page"), data.get("reader")] = {"name": name, **data}
                if name == "page":
                    if data.get("repeats"):
                        self._changed_transcripts.update(self._page_ids)
                    else:
                        self._changed_transcripts.add(data["page"])

    def _stop(self) -> None:
        self._book_id = self._shown_page = self._last_export = None
        self._preview = None
        self._page_ids = ()
        self._search = BookSearch()
        self._undo_groups.clear()
        self._redo_groups.clear()
        with self._event_lock:
            self._generation += 1
            self._pending.clear()
            self._changed_transcripts.clear()
        if self._session:
            self._session.close()
            self._session = None

    def _open(self, store: Store) -> dict:
        # A cloud read begun on the welcome screen can outlive an import.
        with self._library_lock:
            self._library_stale = True
        self._stop()
        generation = self._generation
        self._session = self._make_session(store, lambda name, data: self._event(generation, name, data))
        book = self._session.book_view(count=False)  # a long book opens now; its pages are counted after
        book["folder"] = getattr(getattr(store, "folder", None), "name", "")  # the library's name for this book: to open it again from the library
        self._set_window_title(book.get("title"))
        self._book_id = book["id"]
        self._opened_at = now()
        self._page_ids = tuple(page["id"] for page in book["pages"])
        saved = self._positions.get(self._book_id)
        if isinstance(saved, dict) and saved.get("keep_unpointed") is True:
            self._session.set_unpointed(True)
            for page in book["pages"]:
                page["counted"] = False
        if isinstance(saved, dict) and saved.get("copy_explained") is True:
            book["copy_explained"] = True
        pages = book["pages"]
        pending = set(book.get("second_pass", []))
        if (isinstance(saved, dict) and (not pending or saved.get("page") in pending)
                and any(page["id"] == saved.get("page") for page in pages)
                and (saved.get("token") is None or isinstance(saved["token"], str))):
            book["position"] = {"page": saved["page"], "token": saved.get("token")}
            book["resumed"] = True
        else:
            page = next((page for page in pages if page["id"] in pending or page["state"] != "done"), pages[0] if pages else None)
            book["position"] = {"page": page["id"], "token": None} if page else None
        return book

    def _read_typed_files(self) -> dict[str, str]:
        """Book -> where its typed Word file was chosen."""
        try:
            found = json.loads(self._typed_files_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {book: path for book, path in found.items() if isinstance(path, str)} if isinstance(found, dict) else {}

    def _keep_typed_file(self, book: str | None, path: Path | None) -> None:
        """Remember the typed Word file of a book, or forget it (None). When that can't be saved, the file is asked for again."""
        if not book or self._typed_files.get(book) == (str(path) if path else None):
            return
        self._typed_files = {name: at for name, at in self._typed_files.items() if name != book} | ({book: str(path)} if path else {})
        temp = self._typed_files_file.with_suffix(".new")
        try:
            temp.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(self._typed_files, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self._typed_files_file)
        except OSError:
            pass

    def _set_window_title(self, book_title: str | None = None) -> None:
        window = self._window
        if not hasattr(window, "set_title") or self._closing.is_set():
            return
        strings = _strings()
        app = strings.get(self._settings.language, strings["he"])["app"]
        window.set_title(f"\u2068{book_title}\u2069 · {app}" if book_title else app)

    def _make_session(self, store: Store, notify: Notify) -> Session:
        return Session(store, self._settings, notify)

    def updates(self) -> list[dict]:
        """Drain coalesced updates without making calls into a closing web view."""
        with self._event_lock:
            events = list(self._pending.values())
            self._pending.clear()
            return events

    def remember(self, book: str, page: str, token: str | None, copy_explained: bool = False,
                 keep_unpointed: bool | None = None) -> None | dict:
        """Keep the last place for each book in the window's app data."""
        if not isinstance(book, str) or not isinstance(page, str) or token is not None and not isinstance(token, str):
            return {"error": "bad_change"}
        with self._lock:
            if (book, page) != (self._book_id, self._shown_page):
                return None  # a delayed click from a page that has been left
            position = {"page": page, "token": token, "opened": self._opened_at}
            previous = self._positions.get(book)
            if copy_explained is True or isinstance(previous, dict) and previous.get("copy_explained") is True:
                position["copy_explained"] = True
            if keep_unpointed is not None and type(keep_unpointed) is not bool:
                return {"error": "bad_change"}
            if keep_unpointed is True or keep_unpointed is None and isinstance(previous, dict) and previous.get("keep_unpointed") is True:
                position["keep_unpointed"] = True
            if previous == position:
                return None
            saved = {**self._positions, book: position}
            temp = self._position_file.with_suffix(".new")
            try:
                temp.parent.mkdir(parents=True, exist_ok=True)
                temp.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
                os.replace(temp, self._position_file)
            except OSError:
                return {"error": "positionNotSaved"}
            self._positions = saved
            if keep_unpointed is not None:
                self._session.set_unpointed(keep_unpointed)
        return None

    def _note_previews(self, pages: list[str]) -> list[dict] | dict:
        """Only for Find. Never include private notes in the ordinary page cards or search index."""
        rows = []
        for page in pages:
            try:
                text = self._session.store.text(page)
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}
            if text is None:
                continue
            for note in text.notes:
                words = note.text.split(maxsplit=7)
                if words:
                    start = " ".join(words[:7])
                    preview = start[:64] + ("…" if len(words) > 7 or len(start) > 64 else "")
                    rows.append({"page": page, "token": note.token, "preview": preview})
        return rows

    def page_summaries(self, pages: list[str], notes_for: str | None = None) -> list[dict] | dict:
        """Read a batch of page cards, or only note previews for the requested book."""
        if not isinstance(pages, list) or len(pages) > 20 or not all(isinstance(page, str) for page in pages):
            return {"error": "bad_change"}
        with self._lock:
            if self._session is None:
                return []
            if notes_for is not None:
                if notes_for != self._book_id or any(page not in self._page_ids for page in pages):
                    return {"error": "bad_change"}
                return self._note_previews(pages)
            rows = []
            for page in pages:
                if page not in self._page_ids:
                    continue
                try:
                    view = self._session.page_view(page)
                except OSError:
                    continue
                if view.get("compared"):
                    # Match book_view and the open page. A repeated choice can settle several marks together.
                    strong, soft = (len(view["review_groups"][kind]) for kind in ("strong", "soft"))
                else:
                    marks = [token["mark"] for line in (view["text"] or {}).get("lines", []) for token in line["tokens"]]
                    strong, soft = marks.count("strong"), marks.count("soft")
                rows.append({**view["page"], "strong": strong, "soft": soft,
                             "reader_family_count": view["reader_family_count"], "compared": view.get("compared", False)})
            return rows

    def search(self, query: str, page: str | None = None, whole_words: bool = False, offset: int = 0,
               after: list[str] | None = None) -> dict:
        if not isinstance(query, str) or not isinstance(whole_words, bool) or type(offset) is not int or offset < 0:
            return {"error": "bad_change"}
        if after is not None and (not whole_words or offset or not isinstance(after, list) or len(after) != 2
                                  or not all(isinstance(key, str) and key for key in after)):
            return {"error": "bad_change"}
        with self._lock:
            session, book = self._session, self._search
            if session is None:
                return {"error": "bad_change"}
            if page is not None and page not in self._page_ids:
                return {"error": "no_such_place"}
            pages = self._page_ids if page is None else (page,)
        try:
            while True:
                with self._lock:
                    if self._search is not book or self._closing.is_set():
                        return {"error": "bad_change"}
                    # A save between reads may have changed an earlier page.
                    self._forget_changed_pages()
                    missing = book.missing(pages)
                    if not missing:
                        snapshot = book.snapshot()
                        break
                with session.searching():
                    for at in missing:
                        with self._lock:
                            if self._search is not book or self._closing.is_set():
                                return {"error": "bad_change"}
                            revision = book.revision
                        # Session protects the read. Let a click enter even during slow I/O.
                        view = session.search_view(at)
                        with self._lock:
                            if self._search is not book:
                                return {"error": "bad_change"}
                            if book.revision == revision:  # an edit during the read wins
                                book.add(at, lambda _: view)
            if after is not None:
                return snapshot.next_word(query, pages, session.search_view, *after)
            return snapshot.find(query, pages, session.search_view, whole_words=whole_words, offset=offset)
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)}

    def _forget_changed_pages(self) -> None:
        with self._event_lock:
            dirty, self._changed_transcripts = self._changed_transcripts, set()
        for page in dirty:
            self._search.invalidate(page)

    def _register_drop(self) -> None:
        from webview.dom import DOMEventHandler

        with self._drop_setup:
            if not self._closing.is_set():
                target = self._window.dom.get_element("#welcome")
                if target is not None:
                    target.on("drop", DOMEventHandler(self._receive_drop, prevent_default=True))

    def _begin_close(self) -> bool:
        # A close request on the GUI thread must never block native DOM setup.
        if not self._drop_setup.acquire(blocking=False):
            return False
        try:
            if self._unsaved and not self._close_refused:
                self._close_refused = True  # told of once: the next request closes, so the window can always be closed
                with self._event_lock:
                    self._pending["close_refused", None, None] = {"name": "close_refused"}
                return False
            self._closing.set()
            return True
        finally:
            self._drop_setup.release()

    def unsaved(self, on: bool) -> None:
        """The page tells when the editor has text that is not saved: a close request can't wait for an answer from the page."""
        self._unsaved = on is True
        if not self._unsaved:
            self._close_refused = False

    def _receive_drop(self, event: dict) -> None:
        files = event.get("dataTransfer", {}).get("files", [])
        with self._event_lock:
            if not self._closing.is_set():
                self._dropped = [Path(file["pywebviewFullPath"]) for file in files if file.get("pywebviewFullPath")]
                self._pending["drop", None, None] = {"name": "drop"}

    def library(self, refresh: bool = True) -> list[dict] | dict:
        """One bounded, daemon-backed scan. No filesystem operation holds the bridge lock."""
        if refresh:
            self._set_window_title()
        with self._library_lock:
            if (refresh or self._library_stale) and self._library_done.is_set():
                self._library_stale = False
                self._library_result = {"loading": True, "cloud": False, "books": []}
                self._library_done.clear()
                Thread(target=self._load_library, daemon=True).start()
        if refresh:
            # Preserve a single round trip for local libraries, with a firm upper bound.
            self._library_done.wait(0.1)
        with self._library_lock:
            return self._library_result

    def _load_library(self) -> None:
        result = {"error": "unreadable"}
        try:
            stores = []
            Store.clear_removed(self._settings.library_folder)
            for path in Store.books(self._settings.library_folder):
                store = Store(path)
                try:
                    stores.append((store.cloud_only(), store))
                except OSError:
                    continue  # the book disappeared between listing and stat
            if not stores and self._settings.library and not self._settings.library_folder.is_dir():
                # The folder the person chose was moved, renamed or is on a drive that is not connected.
                result = {"missing": self._settings.library, "loading": False, "books": []}
                return
            books = []
            for cloud, store in sorted(stores, key=lambda pair: pair[0]):
                if self._closing.is_set():
                    return
                if cloud:
                    with self._library_lock:
                        self._library_result = {"loading": True, "cloud": True, "books": list(books)}
                path = store.folder
                entry = {"id": path.name, "title": path.stem, "total": 0, "done": None,
                         "page": 1, "started": False, "opened": ""}
                try:
                    lost = store.without_details()  # its book.json may still be on its way from another computer: write none
                    book = store.as_found() if lost else store.book()
                    saved = self._positions.get(book.id, {})
                    if not isinstance(saved, dict):
                        saved = {}
                    progress = None if lost else book.progress
                    saved_page = saved.get("page")
                    position = book.pages.index(saved_page) if saved_page in book.pages else (progress.first if progress else 0)
                    entry.update(title=book.title, total=progress.total if progress else len(book.pages),
                                 done=progress.done if progress else None, page=position + 1,
                                 started=bool(saved_page or (progress and progress.states)),
                                 opened=str(saved.get("opened") or ""))
                except (OSError, ValueError, TypeError, AttributeError):
                    pass  # keep a damaged book available to report its error on open
                if entry["total"] == 0 and self._adding.locked():
                    continue  # the book being made now: listed once its pages are there
                books.append(entry)
            result = sorted(books, key=lambda book: book["opened"], reverse=True)
        except OSError:
            pass
        finally:
            with self._library_lock:
                self._library_result = result
                self._library_done.set()

    def _add_book(self, chosen: list[Path], typed: dict | None = None) -> dict | None:
        """Make a book and open it. A long PDF takes a while, so the bridge lock is not held: the window goes on working. If the
        person opened another book meanwhile, theirs stays open and the answer is {"added": the new book's title}."""
        if not self._adding.acquire(blocking=False):
            return {"error": "bad_change"}
        try:
            generation = self._generation
            try:
                store = intake.create_book(chosen, self._settings.library_folder, on_pages=self._import_progress)
            finally:
                self._adding.release()
            if typed is not None:
                try:
                    store.start_review(**typed)
                except BaseException:
                    shutil.rmtree(store.folder, ignore_errors=True)  # without its typed file it is not the book that was asked for
                    raise
            with self._lock:
                if self._closing.is_set():
                    return None
                if generation == self._generation:
                    return self._open(store)
                with self._library_lock:
                    self._library_stale = True
                return {"added": store.book().title}
        except PartError as error:
            return None if self._closing.is_set() else {"error": error.code}
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)}

    def _import_progress(self, count: int) -> None:
        if self._closing.is_set():
            raise PartError("bad_change")  # the app is closing: the half-made book is removed
        with self._event_lock:
            if not self._closing.is_set():
                self._pending["import_progress", None, None] = {"name": "import_progress", "count": count}

    def book_download(self, name: str) -> dict:
        """Bring back from iCloud a library book's files that are only in the cloud, off the bridge: {"loading": True, "left",
        "total"} while they come, asked again as often as needed (one download per book), then {"loading": False}, or the
        error with the "file" that did not come. It
        changes nothing in the window, so the window asks it outside its action guard and every button keeps working."""
        if not isinstance(name, str):
            return {"error": "unreadable"}
        try:
            path = next((path for path in Store.books(self._settings.library_folder) if path.name == name), None)
        except OSError as problem:
            return {"error": file_problem(problem)}
        if path is None:
            return {"error": "unreadable"}
        with self._download_lock:
            download = self._downloads.get(name)
            if download is None:
                download = self._downloads[name] = _Download(Store(path))
        if not download.done.wait(0.2):
            return {"loading": True, "cloud": True, "left": download.left, "total": download.total}
        with self._download_lock:
            if self._downloads.get(name) is download:
                del self._downloads[name]
            if not download.failed:
                self._ready[name] = time.monotonic()
        return {"error": "cloud_unavailable", "file": download.file} if download.failed else {"loading": False}

    def open_book(self, name: str) -> dict:
        """Open a book from the library; a book still in iCloud answers as ``book_download`` does, and is not waited for."""
        with self._download_lock:
            checked = time.monotonic() - self._ready.pop(name, -math.inf) < READY_FOR
        if not checked:  # listing the book again can take longer than one wait of book_download: not right after it said ready
            ready = self.book_download(name)
            if ready.get("loading") or "error" in ready:
                return ready
        with self._lock:
            try:
                for path in Store.books(self._settings.library_folder):
                    if path.name == name:
                        return self._open(Store(path))
                return {"error": "unreadable"}
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}

    def unsent_pages(self, names: list[str]) -> dict:
        """{"count"}: pages of these books that wait to be donated, and are not sent any more once the books are removed."""
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            return {"error": "bad_change"}
        folder, donation = Path(self._settings.library_folder), self._donation()
        try:
            return {"count": sum(donation.unsent(folder / name, self._settings) for name in names)}
        except OSError as problem:
            return {"error": file_problem(problem)}

    def _forget_unsent(self, folder: Path) -> None:
        try:
            self._donation().book_removed(folder)
        except OSError:  # held by another program: the book is marked as removed, and the sender sees that
            traceback.print_exc()

    def delete_books(self, names: list[str]) -> dict:
        """Remove books from the library: their scans, readings and edits. Files the person exported are not touched.

        Only books the library lists, by their folder names. If one of them is the open book, it is closed first."""
        if not isinstance(names, list) or not names or not all(isinstance(name, str) for name in names):
            return {"error": "bad_change"}
        with self._lock:
            try:
                found = [path for path in Store.books(self._settings.library_folder) if path.name in names]
            except OSError as problem:
                return {"error": file_problem(problem)}
            if not found:
                return {"error": "unreadable"}
            self._stop()
            removed = 0  # one that is no longer there needs no removing
            for path in found:
                try:  # a book still in iCloud is removed without downloading it
                    ident = path.name if Store(path).cloud_only() else Store(path).book().id
                except (OSError, ValueError):
                    ident = path.name
                try:
                    Store.remove(path, lambda path=path: self._forget_unsent(path))
                except OSError:
                    continue  # the others can go
                self._keep_typed_file(ident, None)
                self._positions.pop(ident, None)
                self._positions.pop(path.name, None)
                removed += 1
            with self._library_lock:
                self._library_stale = True
            if removed != len(found):
                return {"error": "unreadable", "removed": removed}
            self._set_window_title()
            return {"removed": removed}

    def new_book(self, source: str = "files") -> dict | None:
        import webview

        if source == "drop":
            with self._event_lock:
                chosen, self._dropped = self._dropped, []
            if not chosen:
                return {"error": "unreadable"}
        elif source in {"files", "folder"}:
            mode = webview.FileDialog.FOLDER if source == "folder" else webview.FileDialog.OPEN
            chosen = self._window.create_file_dialog(mode, allow_multiple=source == "files")
        else:
            return {"error": "bad_change"}
        if chosen:
            return self._add_book([Path(p) for p in ((chosen,) if isinstance(chosen, str) else chosen)])
        return None

    def new_review(self, source: str = "files") -> dict | None:
        """Choose the PDF and Word file separately, or use the original two pickers for pictures, folders and text."""
        import webview

        if source in ("pick-scan", "pick-typed"):
            suffix = ".pdf" if source == "pick-scan" else ".docx"
            kind = "PDF" if source == "pick-scan" else "Word"
            picked = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=(f"{kind} (*{suffix})",))
            if not picked:
                return None
            path = Path(picked if isinstance(picked, str) else picked[0])
            if path.suffix.lower() != suffix:
                return {"error": "unreadable"}
            self._review_pair[source] = path
            return {"name": path.name}
        if source == "pair":
            if len(self._review_pair) != 2:
                return {"error": "bad_change"}
            result = self._start_review([self._review_pair["pick-scan"]], self._review_pair["pick-typed"])
            if result and "error" not in result:
                self._review_pair.clear()
            return result
        if source not in ("files", "folder"):
            return {"error": "bad_change"}
        mode = webview.FileDialog.FOLDER if source == "folder" else webview.FileDialog.OPEN
        chosen = self._window.create_file_dialog(mode, allow_multiple=source == "files")
        if not chosen:
            return None
        chosen = (chosen,) if isinstance(chosen, str) else chosen
        path = self._pick_reference()
        return self._start_review([Path(p) for p in chosen], path) if path else None

    def _start_review(self, scans: list[Path], path: Path) -> dict | None:
        try:
            if path.suffix.lower() == ".docx":
                data = path.read_bytes()
                typed = typed_word.read(data)  # read now, so a file that can't be laid over is told before the book is made
                if not typed.text.strip() or len(typed.text.encode("utf-8")) > REFERENCE_MAX_BYTES:
                    raise ValueError("reference text too large or empty")
                pending = {"data": data}
            else:
                pending = {"text": read_reference(path)}
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)}
        added = self._add_book(scans, pending)
        if added and "data" in pending and added.get("id"):
            self._keep_typed_file(added["id"], path)
        return added

    def _set_book(self, changes: dict) -> dict:
        if not isinstance(changes, dict) or not changes.keys() <= BOOK_FIELDS | {"rights_ok"}:
            return {"error": "bad_change"}
        changes = dict(changes)
        rights_ok = changes.pop("rights_ok", False) is True
        if "title" in changes and (not isinstance(changes["title"], str) or not changes["title"].strip()):
            return {"error": "bad_change"}
        if any(not isinstance(changes.get(field, ""), str) for field in ("scan_from", "instructions")):
            return {"error": "bad_change"}
        if changes.get("public_domain", "unknown") not in {"yes", "no", "unknown"}:
            return {"error": "bad_change"}
        if changes.get("print", "unknown") not in {"unknown", "modern", "old", "pointed"}:
            return {"error": "bad_change"}
        cap = changes.get("cap_usd", 0)
        if type(cap) not in (float, int) or not math.isfinite(cap) or cap < 0:
            return {"error": "bad_change"}
        if not isinstance(changes.get("api_despite_paste", False), bool):
            return {"error": "bad_change"}
        if "families" in changes:
            families = changes["families"]
            if not isinstance(families, list) or not set(families) <= {"heocr"} | PAID:
                return {"error": "bad_change"}
            changes = {**changes, "families": ["heocr", *(service for service in sorted(PAID) if service in families)]}
        if not rights_ok and self._rights_question(changes):
            return {"error": "rights_question"}
        book = self._session.set_book(**changes)
        if "title" in changes:
            self._set_window_title(book.get("title"))
        return book

    def _rights_question(self, changes: dict) -> bool:
        """Would this begin to send a book that is not known to be in the public domain to an outside service? The person is
        asked when a service is switched on for such a book, and when the answer changes while one is on."""
        if not changes.keys() & {"public_domain", "families"}:
            return False
        book = self._session.store.book()
        domain = changes.get("public_domain", book.public_domain)
        services = PAID & set(changes.get("families", book.families))
        return domain != "yes" and bool(services) and (domain != book.public_domain or bool(services - set(book.families)))

    def _page_with_undo(self, page: str, view: dict) -> dict:
        if view.get("redo") is False:
            self._redo_groups.pop(page, None)
        if view.get("undo") is False:
            self._undo_groups.pop(page, None)
        elif self._undo_groups.get(page) == []:
            # Only a fragment of an old group can remain in Session at this point.
            return {**view, "undo": False}
        return view

    def _record_undo(self, page: str, count: int, *, redo: bool = False) -> None:
        changes = self._undo_groups.setdefault(page, [])
        changes.append(count)
        while sum(changes) > UNDO:
            changes.pop(0)
        if not redo:  # a new change: Session forgets what was undone before it, and so do the groups
            self._redo_groups.pop(page, None)

    def _undo_edit(self, page: str) -> dict:
        groups = self._undo_groups.get(page)
        if groups is None:
            view = self._session.edit(page, {"do": "undo"})
            if view.get("redo"):
                self._redo_groups.setdefault(page, []).append(1)
            return view
        view = self._session.page_view(page)
        if not groups or view.get("undo") is False:
            return self._page_with_undo(page, view)
        count = groups[-1]
        while groups[-1]:
            view = self._session.edit(page, {"do": "undo"})
            groups[-1] -= 1
        groups.pop()
        if view.get("redo"):
            self._redo_groups.setdefault(page, []).append(count)
        return self._page_with_undo(page, view)

    def _redo_edit(self, page: str) -> dict:
        """Put back what the last undo took back: a group (several lines' kind, a replace on the page) as one step."""
        groups = self._redo_groups.get(page)
        count = groups.pop() if groups else 1
        view = self._session.page_view(page)
        done = 0
        while done < count and view.get("redo"):
            view = self._session.edit(page, {"do": "redo"})
            done += 1
        if done:
            self._record_undo(page, done, redo=True)
        return self._page_with_undo(page, view)

    def _save_change(self, page: str, change: dict, compact: bool = False) -> dict:
        store = getattr(self._session, "store", None)
        before = store.text_stamp(page) if store is not None else None
        try:
            view = self._edit_page(page, change, compact)
        except PartError as error:
            if error.code == "not_read_yet" and store is not None and not store.folder.is_dir():
                return {"error": "book_missing"}
            raise
        except OSError as error:
            # Replacing text.json precedes writing history and updating page state.
            # Retrying a partially completed edit can duplicate an insertion.
            if store is None:
                raise
            after = store.text_stamp(page)
            if after and after[0] > (before[0] if before else 0):
                self._search.invalidate(page)
                return {"error": "edit_partial"}
            if file_problem(error) == "disk_full":
                return {"error": "edit_full"}
            if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                return {"error": "edit_denied"}
            if error.errno == errno.ENOENT and not store.folder.is_dir():
                return {"error": "book_missing"}
            raise
        self._search.invalidate(page)
        return view

    def _edit_page(self, page: str, change: dict, compact: bool = False) -> dict:
        if not isinstance(change, dict):
            raise PartError("bad_change")
        if change.get("do") == "undo":
            return self._undo_edit(page)
        if change.get("do") == "redo":
            return self._redo_edit(page)
        if change.get("do") != "kind" or "lines" not in change:
            view = self._session.edit(page, change, True) if compact else self._session.edit(page, change)
            self._record_undo(page, 1)
            return view
        selected = change["lines"]
        if (not isinstance(selected, list) or not 1 <= len(selected) <= UNDO
                or not all(isinstance(line, str) for line in selected)):
            raise PartError("bad_change")
        view = self._session.page_view(page)
        wanted = set(selected)
        rows = [row for row in (view["text"] or {}).get("lines", []) if row["id"] in wanted]
        if len(rows) != len(wanted):
            raise PartError("no_such_place")
        changed = 0
        try:
            for row in rows:
                if row["kind"] != change["kind"] or row["by"] != "user":
                    view = self._session.edit(page, {"do": "kind", "line": row["id"], "kind": change["kind"]})
                    changed += 1
        except (PartError, OSError, KeyError, TypeError, ValueError):
            if changed:
                self._record_undo(page, changed)
                self._undo_edit(page)
            raise
        if changed:
            self._record_undo(page, changed)
        return self._page_with_undo(page, view)

    def _scan_in_view(self, page: str, view: dict) -> None:
        try:
            scan = self._session.cached_scan(page)
        except OSError:
            scan = None
        if scan is not None:
            view["scan"] = "data:image/jpeg;base64," + base64.b64encode(scan).decode("ascii")

    def _peek(self, page: str) -> dict | None:
        view = self._page_with_undo(page, self._session.page_view(page, True))
        self._scan_in_view(page, view)
        self._preview = view if view["text"] is not None and "scan" in view else None
        return self._preview

    def _show(self, page: str, compact: bool = False, include_scan: bool = False, reuse: bool = False) -> dict:
        view = self._session.show(page, True) if compact else self._session.show(page)
        self._shown_page = page
        view = self._page_with_undo(page, view)
        if include_scan:
            self._scan_in_view(page, view)
        previous, self._preview = self._preview, None
        return {"unchanged": True} if reuse and view == previous else view

    def call(self, name: str, *args) -> object:
        """The page-facing subset of Session's commands."""
        if name == "replace_words" and len(args) == 3 and args[2] is None:
            return self._replace_in_book(*args[:2])
        with self._lock:
            if self._session is None or not isinstance(name, str) or name not in SESSION_CALLS:
                return {"error": "bad_change"}
            try:
                if name == "set_book":
                    changes, = args
                    return self._set_book(changes)
                if name == "show":
                    return self._show(*args)
                if name == "peek":
                    return self._peek(*args)
                if name in ("page_view", "looked"):
                    return self._page_with_undo(args[0], getattr(self._session, name)(*args))
                if name == "book_view":
                    book = self._session.book_view()
                    self._page_ids = tuple(page["id"] for page in book["pages"])
                    return book
                if name == "start_second_pass":
                    pending = self._session.start_second_pass()
                    self._undo_groups.clear()
                    self._redo_groups.clear()
                    return pending
                if name == "edit":
                    page = args[0]
                    return self._save_change(*args)
                if name == "replace_words":
                    result = self._session.replace_words(*args)
                    for page in result["pages"]:
                        self._record_undo(page, 1)
                        self._search.invalidate(page)
                    return result
                if name == "read_again":
                    page, reader = args
                    if reader not in READERS:
                        return {"error": "bad_change"}
                    if self._session.page_view(page)["page"]["state"] == "done":
                        return {"error": "page_open"}
                if name == "set_split":
                    source, at, rotation = args
                    if (type(source) is not int or source < 0
                            or at is not None and (type(at) not in (int, float) or not 0 < at < 1)
                            or rotation not in (None, 0, 90, 180, 270)):
                        return {"error": "bad_change"}
                    cut = self._session.set_split(source, at, rotation)
                    self._search = BookSearch()
                    return cut
                if name == "undo_split":
                    self._search = BookSearch()
                return getattr(self._session, name)(*args)
            except PartError as error:
                if error.code in ("unread_places", "stale_page"):
                    return {"error": "bad_change", "reason": error.code}
                return {"error": error.code}
            except StopIteration:
                return {"error": "no_such_place"}
            except (KeyError, IndexError, TypeError, ValueError):
                return {"error": "bad_change"}
            except OSError as problem:
                return {"error": file_problem(problem)}

    def _replace_in_book(self, query: str, replacement: str) -> dict:
        """Replace on every page, one page at a time: over a long book this takes seconds, and another button is not to wait."""
        with self._lock:
            session = self._session
        changed, count = [], 0
        try:
            if session is None:
                raise PartError("bad_change")
            with self._lock:
                session.whole_book()
                pages = session.store.book().pages
            for page in pages:
                with self._lock:
                    if self._session is not session or self._closing.is_set():
                        raise PartError("bad_change")
                    if page not in session.store.book().pages:
                        continue  # the scan was cut elsewhere meanwhile
                    found = session.replace_words(query, replacement, page)
                    if found["count"]:
                        self._record_undo(page, 1)
                        self._search.invalidate(page)
                        changed.append(page)
                        count += found["count"]
                self._closing.wait(.001)  # whoever waits for the book goes first
        except PartError as error:
            return {"error": error.code}
        except (KeyError, IndexError, TypeError, ValueError):
            return {"error": "bad_change"}
        except OSError as problem:
            return {"error": file_problem(problem)}
        return {"pages": changed, "count": count}

    def scan(self, page: str) -> str | dict:
        with self._lock:
            if self._session is None:
                return {"error": "bad_change"}
            try:
                scan = self._session.scan(page).read_bytes()
            except PartError as error:
                return {"error": error.code}
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}
            return "data:image/jpeg;base64," + base64.b64encode(scan).decode("ascii")

    def key(self, service: str, action: str, value: str | None = None) -> dict:
        """Return keychain presence and check codes without exposing a key."""
        if not isinstance(service, str) or service not in PAID:
            return {"error": "bad_change"}
        try:
            store = services.keys()
            if action == "status":
                return {"stored": store.has(service)}
            if action == "forget":
                store.forget(service)
                return {"stored": False, "result": "keyDeleted"}
            if action == "save":
                if not isinstance(value, str) or not value.strip():
                    return {"error": "bad_key"}
                store.set(service, value.strip())
            elif action != "check":
                return {"error": "bad_change"}
            if not store.has(service):
                return {"stored": False, "result": "no_key"}
            code = services.check_key(service)
            return {"stored": True, "result": "keyValid" if not code else code if code in KEY_CODES else "bug"}
        except Exception:
            # Neither pywebview nor a keychain backend error should display the input value.
            return {"error": "key_access"}

    def _donation(self):
        session = self._session
        if session is not None:
            return session.parts.donation
        from heocr_proofreader.parts import Parts
        return Parts().donation

    def _library_stores(self) -> list[Store]:
        """Every book in the library folder, the open one as the session holds it. Books still in iCloud only are left out."""
        session = self._session
        stores = []
        try:
            paths = Store.books(self._settings.library_folder)
        except OSError:
            return stores
        for path in paths:
            if session is not None and Path(path) == Path(session.store.folder):
                stores.append(session.store)
                continue
            store = Store(path)
            try:
                if not store.cloud_only() and not store.without_details():
                    stores.append(store)
            except OSError:
                continue
        return stores

    def donation_status(self) -> dict:
        """{"sent", "waiting", "last_sent", "finished"}: "finished" counts done public-domain pages never sent."""
        donation = self._donation()
        try:
            finished = len(donation.finished_pages(self._library_stores()))
            return {**donation.status(), "finished": finished}
        except OSError as problem:
            return {"error": file_problem(problem)}

    def send_finished(self) -> dict:
        """After one confirmation: queue the pages ``donation_status`` counts as finished, and start sending."""
        if self.preferences()["consent"] != "yes":
            return {"error": "bad_change"}
        donation = self._donation()
        try:
            queued = donation.queue_finished(self._library_stores(), self._settings)
        except OSError as problem:
            return {"error": file_problem(problem)}
        session = self._session
        if session is not None:
            session.send_now()
        elif queued:
            Thread(target=donation.send_waiting, args=(self._settings, self._closing), daemon=True).start()
        return {**self.donation_status(), "queued": queued}

    def retry_donation(self, book: str | None = None, page: str | None = None) -> dict:
        """Queue again the pages the server refused (one, or all), and start sending. Only with the current yes."""
        if self.preferences()["consent"] != "yes":
            return {"error": "bad_change"}
        donation = self._donation()
        try:
            queued = donation.retry_refused(self._library_stores(), self._settings, book, page)
        except OSError as problem:
            return {"error": file_problem(problem)}
        session = self._session
        if session is not None:
            session.send_now()
        elif queued:
            Thread(target=donation.send_waiting, args=(self._settings, self._closing), daemon=True).start()
        return {**self.donation_status(), "queued": queued}

    def consent_seen(self) -> dict:
        """Remember the one-time invitation without recording a consent choice."""
        with self._lock:
            if not self._settings.consent_reasked:
                try:
                    replace(self._settings, consent_reasked=True).save()
                except OSError as problem:
                    return {"error": file_problem(problem)}
                self._settings.consent_reasked = True
        return self.preferences()

    def donation_pages(self) -> dict:
        """``donation_status`` plus the pages behind its counts: each done public-domain page not yet sent, and why."""
        donation = self._donation()
        try:
            pages = donation.pending_pages(self._library_stores(), self.preferences()["consent"] == "yes")
        except OSError as problem:
            return {"error": file_problem(problem)}
        return {**self.donation_status(), "pages": pages}

    def preferences(self) -> dict:
        consent = self._settings.consent
        if consent == "yes" and self._settings.consent_version != CONSENT_VERSION:
            consent = "unasked"
        # Before Fit, 22 was the implicit default. Negative values retain an
        # explicit choice even at 22, using the existing integer setting.
        size = self._settings.text_size
        return {
            "language": self._settings.language,
            "text_size": 0 if size == 22 else abs(size),
            "consent": consent,
            # Both invitations wait until a book is saved. Neither changes the consent choice.
            "offer_after_save": consent == "unasked" and not self._settings.consent_reasked,
            "reask_consent": consent == "no" and not self._settings.consent_reasked,
            "scan_share": self._settings.scan_share,
            "text_face": self._settings.text_face,
            "updates": self._settings.updates,
            "review_file": self._settings.review_file,
            "by_pictures": self._settings.by_pictures,
            "review_list": self._settings.review_list,
            "review_small": self._settings.review_small,
            "review_niqqud": self._settings.review_niqqud,
        }

    def preference(self, name: str, value: str | int) -> dict:
        allowed = (
            name == "consent" and value in ("yes", "no")
            or name == "language" and value in ("he", "en")
            or name == "text_size" and type(value) is int and (value == 0 or 11 <= value <= 44)
            or name == "text_face" and value in ("frank", "noto")
            or name == "scan_share" and type(value) is int and 25 <= value <= 75
            or name == "updates" and value in ("yes", "no")
            or name == "review_file" and value in ("typed", "ben-yehuda")
            or name == "by_pictures" and value in ("mark", "picture", "none")
            or name == "review_list" and value in ("word", "csv", "text")
            or name == "review_small" and value in ("after", "show", "hide")
            or name == "review_niqqud" and value in ("auto", "show", "hide")
        )
        if not allowed:
            return {"error": "bad_change"}
        with self._lock:
            try:
                if name == "consent":
                    set_consent(self._settings, value, self._session.parts if self._session else None)
                    return self.preferences()
                if name == "text_size":
                    value = -value
                # Update the live Session settings only after the choice is saved.
                replace(self._settings, **{name: value}).save()
            except OSError as problem:
                return {"error": file_problem(problem)}
            setattr(self._settings, name, value)
            if name in ("review_small", "review_niqqud") and self._session is not None:
                setattr(self._session.settings, name, value)
                self._session.remark_soon()
            return self.preferences()

    def library_folder(self, action: str = "show") -> dict | None:
        """The folder with the books: ``show`` it, ``choose`` another with the system's folder picker, or go back to the ``default``.

        Books already in the old folder stay there; the library lists the books of the folder in use."""
        import webview

        if action not in ("show", "choose", "default"):
            return {"error": "bad_change"}
        if action != "show":
            if action == "choose":
                chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER)
                if not chosen:
                    return None
                folder = Path(chosen if isinstance(chosen, str) else chosen[0])
                if not folder.is_dir() or not os.access(folder, os.W_OK):
                    return {"error": "unreadable"}
                value = str(folder)
            else:
                value = ""
            with self._lock:
                try:
                    replace(self._settings, library=value).save()
                except OSError as problem:
                    return {"error": file_problem(problem)}
                self._settings.library = value
                with self._library_lock:
                    self._library_stale = True
        return {"path": str(self._settings.library_folder), "default": not self._settings.library}

    def _pick_pasted_word(self) -> Path | None:
        import webview

        strings = _strings()
        labels = strings.get(self._settings.language, strings["he"])
        chosen = self._window.create_file_dialog(webview.FileDialog.OPEN,
                                                 file_types=(f"{labels['wordFile']} (*.docx)",))
        if not chosen:
            return None
        return Path(chosen if isinstance(chosen, str) else chosen[0])

    def _pick_reference(self) -> Path | None:
        import webview

        strings = _strings()
        labels = strings.get(self._settings.language, strings["he"])
        chosen = self._window.create_file_dialog(webview.FileDialog.OPEN,
                                                 file_types=(f"{labels['typedFile']} (*.docx;*.txt)",))
        if not chosen:
            return None
        return Path(chosen if isinstance(chosen, str) else chosen[0])

    def import_reference(self) -> dict | None:
        """Open a native picker for the book's reference text (.txt) and match it to the pages. For comparison only."""
        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
        path = self._pick_reference()
        if path is None:
            return None
        try:
            text = read_reference(path)
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)}
        try:  # not under the lock: over a long book this takes seconds
            report = session.import_reference(text)
        except PartError as error:
            return {"error": error.code}
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)}
        return report if self._session is session else None

    def import_transcription(self, integrity: bool = False) -> dict | None:
        """Open a native picker for an existing transcription (.docx or .txt) and lay it over the pages heocr has read."""
        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
        path = self._pick_reference()
        if path is None:
            return None
        typed = data = None
        try:
            if path.suffix.lower() == ".docx":
                # Read as it came, with the place of every letter, so the file can be given back corrected.
                data = path.read_bytes()
                typed = typed_word.read(data)
                if len(typed.text.encode("utf-8")) > REFERENCE_MAX_BYTES or not typed.text.strip():
                    raise ValueError("reference text too large or empty")
                text = typed.text
            else:
                text = read_reference(path)
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)}
        with self._lock:
            if self._session is not session or self._closing.is_set():
                return {"error": "bad_change"}
        try:  # not under the lock: over a long book this takes a while, and the window goes on meanwhile
            report = session.import_transcription(text, bool(integrity), typed=typed, typed_file=data)
        except PartError as error:
            return {"error": error.code} if self._session is session else None
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)} if self._session is session else None
        if data is not None:
            self._keep_typed_file(session.store.book().id, path)
        return report if self._session is session else None  # else the person left the book; what is left is laid when it opens again

    def load_typed_again(self) -> dict | None:
        """Read the typed Word file of this book again, after it was corrected in Word (``Session.load_again``). It is asked for only when
        it is not where it was. Not under the lock: laying it over a long book takes a while."""
        import webview

        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
            book = session.store.book().id
        known = self._typed_files.get(book)
        path = Path(known) if known else None
        try:
            there = path is not None and path.is_file()
        except OSError:
            there = False
        if not there:
            chosen = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("Word (*.docx)",))
            if not chosen:
                return None
            path = Path(chosen if isinstance(chosen, str) else chosen[0])
        try:
            data = path.read_bytes()
        except PermissionError:  # Word on Windows keeps an open file to itself
            return {"error": "typed_file_open"}
        except OSError as problem:
            return {"error": file_problem(problem)}
        with self._lock:
            if self._session is not session or self._closing.is_set():
                return {"error": "bad_change"}
        try:
            report = session.load_again(data)
        except PartError as error:
            return {"error": error.code} if self._session is session else None
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)} if self._session is session else None
        self._keep_typed_file(book, path)
        self._search = BookSearch()
        return {**report, "file": path.name} if self._session is session else None

    def match_typed(self, do: str = "", page: str = "", at: int = -1) -> dict | None:
        """How the typed file was cut to the images, with a row for each; with ``do``, after it was changed (``Session.match_typed``);
        "around" gives the words to choose an image's first one from (``Session.typed_around``).
        Not under the lock: laying the text again takes a while in a long book."""
        with self._lock:
            session = self._session
        if session is None or not isinstance(do, str) or not isinstance(page, str) or type(at) is not int:
            return {"error": "bad_change"}
        try:
            if do == "around":
                around = session.typed_around(page, at)
                return around if self._session is session else None
            found = session.match_typed(do, page, at) if do else session.typed_table()
        except PartError as error:
            return {"error": error.code} if self._session is session else None
        except (OSError, ValueError) as problem:
            return {"error": file_problem(problem)} if self._session is session else None
        if do:
            self._search = BookSearch()
        return found if self._session is session else None

    def paste_word(self, page: str | None = None) -> dict | None:
        """Open a native picker and give the selected document's text to Session."""
        if page is not None and not isinstance(page, str):
            return {"error": "bad_change"}
        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
        path = self._pick_pasted_word()
        if path is None:
            return None
        with self._lock:
            if self._session is not session or self._closing.is_set():
                return {"error": "bad_change"}
            try:
                if page is not None:
                    session.page_view(page)
                return session.paste(read_word(path), page)
            except PartError as error:
                return {"error": error.code}
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}

    def export_word(self, layout: bool = False, ben_yehuda: bool = False, first: int | None = None, last: int | None = None) -> dict | None:
        """Save the book as Word: the proofreading-ready text (default), with ``layout`` the printed lines and layout, or with
        ``ben_yehuda`` a file that follows the Project Ben-Yehuda digitisation rules."""
        import webview

        if not isinstance(layout, bool) or not isinstance(ben_yehuda, bool):
            return {"error": "bad_change"}
        if (first is None) != (last is None):
            return {"error": "bad_change"}
        pages = None if first is None else (first, last)
        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
            try:
                title = session.store.book().title
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}
        strings = _strings()
        labels = strings.get(self._settings.language, strings["he"])
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .")[:80] or labels["untitled"]
        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{stem}.docx",
                                                 file_types=(f"{labels['wordFile']} (*.docx)",))
        if not chosen:
            return None
        target = Path(chosen if isinstance(chosen, str) else chosen[0])
        if target.suffix.lower() != ".docx":
            return {"error": "docx_extension"}
        pictures = self._settings.by_pictures
        return self._write_export(session, target, "export to Word (Ben-Yehuda)" if ben_yehuda else "export to Word", lambda: (
            session.export(target, preset="ben-yehuda", pictures=pictures, pages=pages, progress=self._export_progress) if ben_yehuda
            else session.export(target, preserve_lines=True, pages=pages, progress=self._export_progress) if layout
            else session.export(target, preset="proofreading-ready", pages=pages, progress=self._export_progress)))

    def cancel_export(self) -> None:
        """Stop making the file. Nothing is written, and a file that was there stays as it was."""
        self._export_cancelled.set()

    def _export_progress(self, done: float) -> None:
        if self._export_cancelled.is_set():
            raise PartError("export_cancelled")
        with self._event_lock:
            self._pending["export_progress", None, None] = {"name": "export_progress", "percent": int(100 * done)}

    def _write_export(self, session: Session, target: Path, what: str, write: Callable[[], dict]) -> dict:
        """Make the file without holding the window: a long book takes a while, and the person works on meanwhile."""
        with self._exporting:
            self._export_cancelled.clear()
            with self._lock:
                if self._session is not session or self._closing.is_set():
                    return {"error": "bad_change"}
            try:
                while True:
                    try:
                        result = write()
                        break
                    except PartError as error:
                        # The typed text is still being laid, or marked anew after a setting was changed: the file is saved after it.
                        if error.code != "laying" or not session.wait_for_laying(self._export_cancelled):
                            raise
                    self._export_progress(0)  # raises when the person cancelled meanwhile
                    if self._closing.is_set() or self._session is not session:
                        return {"error": "bad_change"}
            except PartError as error:
                return {"error": error.code}
            except OSError as problem:
                return {"error": file_problem(problem)}
            except Exception as error:  # anything else: say so, with a code and details to send, not a bare "something went wrong"
                return describe(error, what=what, library=self._settings.library)
            with self._lock:
                self._last_export = target
            return {**result, "path": str(target)}

    def _list_path(self, path: Path) -> Path:
        """The save dialog asks only about the typed file. A list beside it that this window did not write, or that someone
        wrote in since, is not replaced: the new one is saved under the next free number."""
        found, n = path, 1
        while found.exists() and (self._lists_written.get(found) is None or self._lists_written[found] != _digest(found)):
            n += 1
            found = path.with_name(f"{path.stem} {n}{path.suffix}")
        return found

    def export_typed(self) -> dict | None:
        """Save the typed Word file the book was reviewed against with the corrections in it (or, with the setting, a new
        Ben-Yehuda file), and beside it the list of changes in the format chosen in Settings."""
        import webview

        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
            try:
                title = session.store.book().title
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}
        strings = _strings()
        labels = strings.get(self._settings.language, strings["he"])
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .")[:80] or labels["untitled"]
        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{stem} - {labels['correctedSuffix']}.docx",
                                                 file_types=(f"{labels['wordFile']} (*.docx)",))
        if not chosen:
            return None
        target = Path(chosen if isinstance(chosen, str) else chosen[0])
        if target.suffix.lower() != ".docx":
            return {"error": "docx_extension"}
        kind = self._settings.review_list
        names = {"page": "changesPage", "line": "changesLine", "typed": "changesTyped", "text": "changesText", "by": "changesBy",
                 "proofreader": "changesByProofreader", "heocr": "changesByHeocr", "untyped": "changesUntyped",
                 "added": "changesPageAdded", "marked": "changesPageMarked", "read": "changesPageRead", "absent": "changesPageAbsent"}
        headers = {key: labels[name] for key, name in names.items()}
        rebuilt = self._settings.review_file == "ben-yehuda"
        pictures = self._settings.by_pictures

        def write() -> dict:
            changes = self._list_path(target.with_name(
                f"{target.stem} - {labels['changesSuffix']}.{ {'word': 'docx', 'csv': 'csv', 'text': 'txt'}[kind] }"))
            result = session.export_typed(target, changes, kind, headers, rebuilt=rebuilt, pictures=pictures,
                                          progress=self._export_progress)
            self._lists_written[changes] = _digest(changes)
            return {**result, "changes": str(changes)}

        return self._write_export(session, target, "save the corrected typed file", write)

    def export_text(self, keep_marks: bool = True, layout: bool = False, first: int | None = None, last: int | None = None,
                    ben_yehuda: bool = False) -> dict | None:
        """Save the book as a plain .txt, the typed marks (bold, superscript, footnotes) kept or stripped."""
        import webview

        if (not isinstance(keep_marks, bool) or not isinstance(layout, bool) or not isinstance(ben_yehuda, bool)
                or (first is None) != (last is None)):
            return {"error": "bad_change"}
        pages = None if first is None else (first, last)
        with self._lock:
            session = self._session
            if session is None:
                return {"error": "bad_change"}
            try:
                title = session.store.book().title
            except (OSError, ValueError) as problem:
                return {"error": file_problem(problem)}
        strings = _strings()
        labels = strings.get(self._settings.language, strings["he"])
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .")[:80] or labels["untitled"]
        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=f"{stem}.txt",
                                                 file_types=(f"{labels['textFile']} (*.txt)",))
        if not chosen:
            return None
        target = Path(chosen if isinstance(chosen, str) else chosen[0])
        if target.suffix.lower() != ".txt":
            return {"error": "txt_extension"}
        return self._write_export(session, target, "save as text", lambda: session.export_text(
            target, keep_marks=keep_marks, pictures=self._settings.by_pictures, pages=pages, progress=self._export_progress,
            preset="ben-yehuda" if ben_yehuda else "layout" if layout else "proofreading-ready"))

    def credits(self) -> dict:
        with self._lock:
            if self._credits is None:
                self._credits = catalog()
            return self._credits[0]

    def open_credit_link(self, index: int) -> None | dict:
        with self._lock:
            if (self._closing.is_set() or self._credits is None or type(index) is not int
                    or not 0 <= index < len(self._credits[1])):
                return {"error": "bad_change"}
            url = self._credits[1][index]
        try:
            if webbrowser.open(url, new=2):
                return None
        except (OSError, webbrowser.Error):
            pass
        return {"error": "creditLinkFailed"}

    def new_version(self) -> dict | None:
        """A newer release than this one, if the person asked to hear of them: {"version", "url"}."""
        if self._settings.updates != "yes":
            return None
        found = updates.check(app_folder() / "update-check.json")
        with self._lock:
            self._update_url = found["url"] if found else None
        return found

    def open_updates(self, what: str) -> None | dict:
        """Open a page in the browser: "release" (the newer one found), "releases", "email" (the sign-up) or "guide"."""
        with self._lock:
            url = {"release": self._update_url or updates.DOWNLOAD_PAGE, "releases": updates.DOWNLOAD_PAGE,
                   "email": updates.EMAIL_SIGNUP or updates.DOWNLOAD_PAGE, "guide": updates.GUIDE}.get(what) if isinstance(what, str) else None
        if url is None:
            return {"error": "bad_change"}
        try:
            if webbrowser.open(url, new=2):
                return None
        except (OSError, webbrowser.Error):
            pass
        return {"error": "creditLinkFailed"}

    def send_report(self, message: str, email: str) -> str | None:
        """Run on pywebview's bridge thread without blocking book work or allowing a double send."""
        if not self._reporting.acquire(blocking=False):
            return None
        try:
            number = report.send(message, email, self._report_id)
            if number is not None:
                self._report_id = uuid4().hex
            return number
        finally:
            self._reporting.release()

    def report_problem(self, how: str) -> None | dict:
        """Open a letter to us in the person's mail program ("mail"), or our page about it ("page"). Nothing is sent here."""
        language = "en" if self._settings.language == "en" else "he"
        urls = {"mail": report.letter(language), "page": report.PAGE[language], "gmail": report.gmail(language),
                "privacy": "https://heocr.org/" + ("en/" if language == "en" else "") + "privacy"}
        url = urls.get(how) if isinstance(how, str) else None
        if url is None:
            return {"error": "bad_change"}
        try:
            if webbrowser.open(url, new=2):
                return None
        except (OSError, webbrowser.Error):
            pass
        return {"error": "reportMailFailed" if how == "mail" else "creditLinkFailed"}

    def reveal_export(self) -> None | dict:
        """Reveal the last successful export, with no path argument from the page."""
        with self._lock:
            target = self._last_export
        if target is None or not target.is_file():
            return {"error": "file_missing"}
        if sys.platform == "darwin":
            command = ["/usr/bin/open", "-R", str(target)]
        elif sys.platform == "win32":
            command = f'explorer /select,"{target}"'  # Explorer wants the quotes round the path only, not round it all
        else:
            command = ["xdg-open", str(target.parent)]
        try:
            subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as problem:
            return {"error": file_problem(problem)}
        return None


def run(settings: Settings, check_into: Path | None = None) -> None:
    """``check_into``: don't show the window, only see that it works (``check.py``)."""
    import webview

    api = Api(settings)
    strings = _strings()
    title = strings.get(settings.language, strings["he"])["app"]
    api._window = webview.create_window(title, html=page_html(), js_api=api, width=1280,
                                        height=860, min_size=(900, 600), text_select=True,
                                        hidden=check_into is not None)
    api._window.events.loaded += api._register_drop
    api._window.events.closing += api._begin_close
    if check_into is not None:
        from . import check

        check.stay_behind()
        check.watch(api._window, check_into)
    try:
        webview.start(private_mode=True, http_server=False)
    finally:
        with api._lock:
            api._stop()
