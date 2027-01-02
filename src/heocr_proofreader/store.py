"""One folder per book, saved as it changes. The only code that reads and writes a book's files.

    <title>.heocrbook/
        book.json                       the book (model.Book)
        source/                         the opened files, copied, never changed
        pages/<page id>/page.json       model.Page
        pages/<page id>/scan.jpg        the page's picture, cropped and upright
        pages/<page id>/readings/*.json model.Reading, one file a reader
        pages/<page id>/text.json       model.PageText
        pages/<page id>/log.jsonl       every change the proofreader made, in order
        cuts/<n>.json                   which pages took the place of which when a page somebody had worked on was cut or joined. The
                                        old ones stay in pages/ as they were; only book.json says which are the book's
        second-pass.json                optional list of pages still to check again
        weights.json                    model.Weights
        costs.jsonl                     one line a paid call
        pasted/                         pasted text as it came
        transcription/                  a typed transcription laid over the pages: book.txt, pages/<page id>.txt;
                                        for a Word file, typed.docx as it came and pages/<page id>.places.json
                                        review.json, and pending.docx or pending.txt until it is laid over

A file is written beside its place and then moved over it, so a crash leaves the old file or the new one, never half of one. The
last text of a page before each "page done" is kept as ``text.done.json``.

A page file that is damaged all the same (a power cut on a drive that reorders writes, a sync client's half copy) costs that
page at most: a whole ``.new`` copy takes its place, a text goes back to ``text.done.json`` or is drafted again, a reading is
read again. A damaged ``book.json`` or ``page.json`` is put together from the book's folder; when the copy of ``book.json`` is whole
after all, its details come back. The damaged file is kept beside it as
``<name>.damaged``. A file that is still changing is waited for, and a text that turns out whole after it was put aside is told
of like another computer's.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from heocr_proofreader.model import SCHEMA, Book, LibraryProgress, Page, PageText, Reading, Source, Weights, dump, load

SUFFIX = ".heocrbook"
REMOVED = ".removed"  # in a book the person removed, while some of its files cannot be deleted yet
_READER = re.compile(r"[a-z0-9-]+")
# How sync clients name the second of two texts: "text 2", "text (1)", "text (conflicted copy ...)"; OneDrive "text-<computer>";
# Syncthing "text.sync-conflict-<when>-<device>".
_OTHER_TEXT = re.compile(r"text(?: ?(?:\d+|\(.+\))|-.+|\.sync-conflict-.+)\.json")
_PUT_ASIDE = re.compile(r"text\.json\.damaged(?:\d*|-lost)")
# A page's id: its place in the source, "-2" and on for pages that took the place of others, and which half of a spread.
_PAGE = re.compile(r"p(\d{4,})((?:-\d+)?)([rl]?)")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


DOWNLOADS = 24  # files of a book asked of iCloud at a time: they are small, and nearly all of the time is waiting for its answer
DOWNLOAD_WAITS = (1, 4)  # seconds before a file iCloud did not give is asked for again
DOWNLOAD_STALLED = 600  # seconds without one more file: then the person is told, and is not left waiting


def folder_name(title: str) -> str:
    """A title as a folder's name, on every system."""
    return (re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .")[:80] or "book") + SUFFIX


# Windows refuses to replace a file another program has open for a moment: a sync client (OneDrive, Dropbox) or an antivirus
# reading the file just written. Its errors: 5 access denied, 32 in use by another process, 33 part of it locked.
_IN_USE = (5, 32, 33)
_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8, 0.8, 0.8)  # about 3 seconds in all, then the error stands


def replace_file(new: Path, path: Path) -> None:
    """``os.replace``, tried again for a few seconds while Windows says another program has the file open."""
    for wait in (*_WAITS, None):
        try:
            os.replace(new, path)
            return
        except PermissionError as error:
            if wait is None or getattr(error, "winerror", None) not in _IN_USE:
                raise
            time.sleep(wait)


def _clear(folder: Path) -> bool:
    """Delete a removed book's files, its mark last. What is in use stays; a read-only file (a scan copied with that mark) does not."""
    def writable(function, path, _error):
        try:
            if os.path.islink(path):
                return
            os.chmod(path, stat.S_IRWXU if os.path.isdir(path) else stat.S_IRUSR | stat.S_IWUSR)
            function(path)
        except OSError:
            pass  # in use: it goes the next time

    try:
        inside = [path for path in folder.iterdir() if path.name != REMOVED]
    except OSError:
        return not folder.exists()
    for path in inside:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, onexc=writable)
        else:
            try:
                path.unlink()
            except OSError as error:
                writable(os.unlink, path, error)
    if all(path.name == REMOVED for path in folder.iterdir()):
        shutil.rmtree(folder, onexc=writable)
    return not folder.exists()


def _settle(folder: Path) -> None:
    """The names in a folder are on the disk, not only in memory: what is written after this is not there without them."""
    if os.name == "nt" or not folder.is_dir():
        return
    try:
        handle = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass  # a drive that can't
    finally:
        os.close(handle)


@dataclass
class Sheet:
    """All that is known of one page."""

    page: Page
    text: PageText | None = None
    done: PageText | None = None  # the text as it was when the page was finished
    readings: dict[str, Reading] = field(default_factory=dict)
    log: list[dict] = field(default_factory=list)
    reference: str | None = None


class StaleText(Exception):
    """The page changed since the caller read its revision."""


class PageGone(StaleText):
    """Another window cut or joined the page: it is not in the book any more, and nothing saved in it would be seen."""


class NewerText(StaleText):
    """A newer version saved the page in a form that this one would break (a higher ``schema``). It is shown, and never saved."""


def _dataless(path: Path) -> bool:
    """A file whose contents are only in iCloud: a metadata query, which downloads nothing."""
    return bool(getattr(path.stat(), "st_flags", 0) & getattr(stat, "SF_DATALESS", 0x40000000))


def _has_pages(folder: Path) -> bool:
    """A book's folder with pages in it: also a book whose ``book.json`` was lost, or has not come yet from another computer."""
    return any(_PAGE.fullmatch(p.name) for p in (folder / "pages").glob("p*"))


def _work(text: PageText) -> tuple:
    """What a person can have changed in a page and would miss: its words line by line, what they said of a line, the notes and the pictures."""
    return ([(line.text, line.kind if line.by == "user" else "", line.starts, line.frame, line.frame_align, [token.sup for token in line.tokens if token.sup])
             for line in text.lines if line.text],
            sorted((note.text, note.token or "") for note in text.notes),
            sorted((picture.kind, *picture.box) for picture in text.pictures))


def _mark(text: PageText) -> str:
    """Tells one text from another by what a person would miss."""
    return hashlib.sha256(json.dumps(_work(text), ensure_ascii=False).encode("utf-8")).hexdigest()


class Store:
    """A book's folder. Safe to use from several threads."""

    def __init__(self, folder: str | os.PathLike[str]) -> None:
        self.folder = Path(folder)
        self._lock = threading.RLock()
        self._text_saves: dict[str, int] = {}
        self._text_written: dict[str, str] = {}  # what this app last wrote as each page's text (its sha256)
        self._seen: dict[str, str] = {}
        self._waited_in_vain = float("-inf")  # when a damaged file was last waited for and did not change
        self._late_looked = float("-inf")  # when a damaged copy of book.json was last looked for
        self._book_parts: dict[Path, list] = {}  # damaged copies of book.json that were looked at: their size and time
        self._writers = 0  # how deep this thread is in ``writing``
        self._text_marks: dict[Path, tuple[tuple, PageText | None]] = {}  # the files of pages put aside, as they were last read
        self._stamps: dict[str, dict] = {}  # the files of each page when ``sheet`` read it

    # -- making and finding books ------------------------------------------------------------------

    @classmethod
    def create(cls, library: str | os.PathLike[str], title: str, source: Source | None = None) -> "Store":
        """A new, empty book in ``library``. A second book of the same title gets a number."""
        base = Path(library) / folder_name(title)
        folder, n = base, 1
        while True:
            try:
                folder.mkdir(parents=True)
                break
            except FileExistsError:
                n += 1
                folder = base.with_name(f"{base.name.removesuffix(SUFFIX)} ({n}){SUFFIX}")
        store = cls(folder)
        store.source.mkdir()
        store.save_book(Book(id=secrets.token_hex(8), title=title, source=source or Source(),
                             created=now(), progress=LibraryProgress()))
        return store

    @staticmethod
    def books(library: str | os.PathLike[str]) -> list[Path]:
        """The books in a library, the last changed first. OSError when the folder is there and may not be read."""
        try:
            with os.scandir(library):  # ``glob`` finds nothing in a folder it may not read, and doesn't say so
                pass
        except (FileNotFoundError, NotADirectoryError):
            return []
        found = [p for p in Path(library).glob("*" + SUFFIX) if ((p / "book.json").is_file() or _has_pages(p)) and not (p / REMOVED).exists()]
        return sorted(found, key=lambda p: (p / "book.json" if (p / "book.json").is_file() else p).stat().st_mtime, reverse=True)

    @staticmethod
    def remove(folder: str | os.PathLike[str]) -> bool:
        """Remove a book. True when nothing of it is left on the disk.

        On Windows a file that another program holds open cannot be deleted. The book is marked first, so that it leaves the
        library whole and never stays there with half its files; ``clear_removed`` deletes what is left. OSError when the book
        cannot be marked: then nothing of it was touched."""
        folder = Path(folder)
        if folder.is_symlink():
            raise OSError(errno.EINVAL, "a link, not a book")
        (folder / REMOVED).touch()
        return _clear(folder)

    @staticmethod
    def clear_removed(library: str | os.PathLike[str]) -> None:
        """Delete what is left of removed books whose files were in use."""
        for mark in Path(library).glob(f"*{SUFFIX}/{REMOVED}"):
            _clear(mark.parent)

    # -- paths -------------------------------------------------------------------------------------

    @property
    def source(self) -> Path:
        return self.folder / "source"

    def page_folder(self, page: str) -> Path:
        if not re.fullmatch(r"[a-z0-9-]+", page):
            raise ValueError(f"not a page id: {page!r}")
        return self.folder / "pages" / page

    def scan(self, page: str) -> Path:
        return self.page_folder(page) / "scan.jpg"

    # -- JSON files --------------------------------------------------------------------------------

    def _read(self, path: Path) -> Any:
        with self._lock:
            return json.loads(path.read_text("utf-8"))

    def _arrived(self, path: Path) -> Any:
        """What is in a JSON file. ValueError when it is damaged. A file that is still changing is not: a program that copies in
        place is not done with it. One that goes away meanwhile was put aside by another window or a sync client, and is waited
        for a moment: the window that did it writes another."""
        damaged = False
        with self._lock:
            for _ in range(11):  # about 2 seconds
                try:
                    # Only a file that was found damaged is asked about: turning a page reads many, and while a long job runs
                    # each question to the disk waits for its turn.
                    before = path.stat() if damaged else None
                    return self._read(path)
                except FileNotFoundError:
                    if not damaged and not path.with_name(path.name + ".damaged").exists():
                        raise
                    time.sleep(.1)
                    continue
                except ValueError:  # bad JSON or bad UTF-8
                    damaged = True
                    if before is None:
                        continue
                # Nobody is copying a file that is a few seconds old. After an interrupted copy a book can have hundreds of damaged
                # files: once one was waited for in vain, only a file that changed this moment is waited for.
                age = time.time() - before.st_mtime
                if abs(age) > 5 or age > .25 and time.monotonic() - self._waited_in_vain < 30:
                    break
                time.sleep(.2)
                try:
                    after = path.stat()
                except FileNotFoundError:
                    continue
                if (before.st_size, before.st_mtime_ns, before.st_ino) == (after.st_size, after.st_mtime_ns, after.st_ino):
                    self._waited_in_vain = time.monotonic()
                    break
        raise ValueError(f"damaged: {path.name}")

    def _recover(self, path: Path) -> Any | None:
        """A page's JSON file, or None when it is damaged (cut short by a crash, a full disk or a sync client) and the copy
        that was being written then (``<name>.new``) is not whole either. A whole ``.new`` takes its place. The damaged file
        is never deleted: it is kept beside as ``<name>.damaged``, so the page opens again and nothing is lost. A page's text is
        kept as ``text.json.damaged-lost`` until another text took its place (``text_lost``)."""
        with self._lock:
            try:
                return self._arrived(path)
            except ValueError:
                pass
            aside = self._aside(path)
            try:
                replace_file(path, aside)
            except FileNotFoundError:  # another window was first
                return None
            try:
                value = self._read(aside)
            except (OSError, ValueError):
                pass
            else:  # it became whole in the last moment, or another window had already put a whole one there
                replace_file(aside, path)
                return value
            new = path.with_name(path.name + ".new")
            try:
                value = json.loads(new.read_text("utf-8"))
            except (OSError, ValueError):
                if path.name == "text.json":
                    self._not_lost(path.parent.name)
                    replace_file(aside, path.with_name("text.json.damaged-lost"))
                return None
            replace_file(new, path)
            return value

    def _if_there(self, path: Path) -> Any | None:
        """``_recover``, and None for a file that is not there. Another thread or window may be putting it aside this moment."""
        with self._lock:
            try:
                return self._recover(path) if path.is_file() else None
            except FileNotFoundError:
                return None

    @staticmethod
    def _aside(path: Path) -> Path:
        """A free name beside a damaged file, to keep it under."""
        aside, n = path.with_name(path.name + ".damaged"), 1
        while aside.exists():
            n += 1
            aside = path.with_name(f"{path.name}.damaged{n}")
        return aside

    def _write(self, path: Path, value: Any, *, indent: int | None = 1) -> str:
        """Returns what was written."""
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = path.with_name(path.name + ".new")
            written = json.dumps(dump(value), ensure_ascii=False, indent=indent)
            for last in (False, False, True):
                with open(new, "w", encoding="utf-8") as f:
                    f.write(written)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    replace_file(new, path)
                    break
                except FileNotFoundError:  # another window was writing the same file and took ours away with its own
                    if last:
                        raise
            return written

    def _write_bytes(self, path: Path, data: bytes) -> None:
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = path.with_name(path.name + ".new")
            with open(new, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            replace_file(new, path)

    # A folder of files that belong together (the typed file, its part for each page and where each word is in it): half of the
    # old and half of the new would put a correction in the wrong place of the file. So a new set is made beside the old one
    # (``<name>.new``) and takes its place whole; until then the old one stays as it is.

    @contextmanager
    def _whole_folder(self, name: str):
        path = self._whole(name)
        new, old = path.with_name(name + ".new"), path.with_name(name + ".old")
        shutil.rmtree(new, ignore_errors=True)
        try:
            new.mkdir()
            yield new
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            raise
        shutil.rmtree(old, ignore_errors=True)
        if path.is_dir():
            replace_file(path, old)
        replace_file(new, path)
        shutil.rmtree(old, ignore_errors=True)

    def _whole(self, name: str) -> Path:
        """The folder ``name``. When the app stopped just as a new one was taking its place, the new one, which is whole, does."""
        path = self.folder / name
        new, old = path.with_name(name + ".new"), path.with_name(name + ".old")
        if not path.is_dir() and old.is_dir():
            with self._lock:
                if not path.is_dir() and old.is_dir():
                    replace_file(new if new.is_dir() else old, path)
        return path

    @property
    def _laid(self) -> Path:
        return self._whole("transcription")

    def _append(self, path: Path, value: dict) -> None:
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a+b") as f:
                cut = False  # a last line cut short when the computer stopped: this one must not be glued to it
                if f.seek(0, os.SEEK_END):
                    f.seek(-1, os.SEEK_END)
                    cut = f.read(1) != b"\n"
                f.write(("\n" * cut + json.dumps({"at": now(), **value}, ensure_ascii=False) + "\n").encode("utf-8"))

    def _rows(self, path: Path) -> list[dict]:
        """The whole lines of a file written by ``_append``; one cut short is passed over."""
        with self._lock:
            if not path.is_file():
                return []
            rows = []
            for line in path.read_bytes().splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
            return [row for row in rows if isinstance(row, dict)]

    # -- the book ----------------------------------------------------------------------------------

    def cloud_only(self) -> bool:
        """A metadata query only. Opening the file may start a long iCloud download."""
        return not self.without_details() and _dataless(self.folder / "book.json")

    def without_details(self) -> bool:
        """The pages are here and ``book.json`` is not."""
        return not (self.folder / "book.json").is_file() and _has_pages(self.folder)

    def download(self, progress: Callable[[int, int], None] = lambda left, total: None) -> None:
        """Bring back the book's files that iCloud keeps only in the cloud (macOS evicts them when the disk is short), by
        reading each one. Each read can wait for its download as long as iCloud takes, so this is called off the bridge.
        Most of that wait is for iCloud to answer, so ``DOWNLOADS`` files are asked for at a time. ``progress(left, total)``
        is told at the start and after each file. A file that can't be had is asked for again (``DOWNLOAD_WAITS``); if it still
        doesn't come, that ends the download with an OSError whose ``filename`` is that file. What has come stays."""
        evicted = []
        for root, folders, files in os.walk(self.folder):  # listing an evicted folder downloads its listing
            evicted += [Path(root, name) for name in files if _dataless(Path(root, name))]
        progress(len(evicted), len(evicted))
        waiting, ended, over = iter(evicted), queue.SimpleQueue(), threading.Event()
        take, reading = threading.Lock(), {}

        def read(path: Path) -> OSError | None:
            for wait in (*DOWNLOAD_WAITS, None):
                try:
                    with open(path, "rb") as f:
                        while f.read(1 << 20):
                            pass
                    return None
                except OSError as error:
                    if wait is None or over.wait(wait):
                        error.filename = str(path)  # an error while reading, unlike one while opening, doesn't say
                        return error

        def fetch() -> None:
            while not over.is_set():
                with take:
                    path = next(waiting, None)
                    if path is None:
                        return
                    reading[path] = True
                error = read(path)
                with take:
                    del reading[path]
                ended.put(error)

        for _ in range(min(DOWNLOADS, len(evicted))):  # daemons: closing the app doesn't wait for iCloud, as a pool would
            threading.Thread(target=fetch, daemon=True).start()
        try:
            for left in range(len(evicted) - 1, -1, -1):
                try:
                    error = ended.get(timeout=DOWNLOAD_STALLED)
                except queue.Empty:
                    with take:
                        error = OSError(errno.ETIMEDOUT, "iCloud does not answer", str(next(iter(reading), self.folder)))
                if error:
                    raise error
                progress(left, len(evicted))
        finally:
            over.set()

    def book(self) -> Book:
        """A damaged book.json (cut short by a crash, a full disk or a sync client) must not keep the person from their pages:
        a whole copy that was being written then is taken, and otherwise the book is put together from its folder. The
        details typed for the book go back to their defaults, so nothing is donated by mistake. So does a missing one, when
        the pages are here; only opening the book writes a new one (``as_found``)."""
        path = self.folder / "book.json"
        with self._lock:
            late = time.monotonic() - self._late_looked >= .5 and path.with_name("book.json.damaged").exists()  # asked before it is read
            try:
                book = self._with_late_details(load(Book, self._arrived(path)))
                if late and not path.with_name("book.json.damaged").exists():  # this window or another brought the details back
                    return load(Book, self._arrived(path))
                return book
            except ValueError:
                pass
            except FileNotFoundError:
                if not _has_pages(self.folder):
                    raise
            try:
                book = load(Book, self._read(path.with_name("book.json.new")))
            except (OSError, ValueError):
                book = self.as_found()
            try:  # book.json itself stays in its place until the new one is whole: without it the library doesn't list the book
                self._replace_damaged_book(path, book)
            except OSError:
                pass  # a full disk: the book opens all the same, and is put together again the next time
            return book

    def _replace_damaged_book(self, path: Path, book: Book) -> None:
        """The damaged file stays under a second name, and is that same file and not a copy of it: a program that is still
        writing it goes on under that name, and its details are there when it is done (``_with_late_details``)."""
        if path.exists() and not any(kept.samefile(path) for kept in self.folder.glob("book.json.damaged*")):
            aside = self._aside(path)
            try:
                os.link(path, aside)
            except OSError:  # a drive without links, like most USB sticks: the file is moved, once the new one is ready
                ready = path.with_name("book.json.ready")
                try:
                    self._write(ready, book)
                    os.replace(path, aside)  # Windows refuses while the file is being written: it stays, and is whole later
                    try:
                        replace_file(ready, path)
                    except OSError:
                        os.replace(aside, path)
                        raise
                finally:
                    ready.unlink(missing_ok=True)
                return
        self._write(path, book)

    def _with_late_details(self, book: Book) -> Book:
        """The book, with its details from a book.json that was put aside while it was still being copied and is whole now. What
        the person typed since then stands."""
        if time.monotonic() - self._late_looked < .5:  # the book is asked for many times in a page turn
            return book
        self._late_looked = time.monotonic()
        path = self.folder / "book.json"
        if not path.with_name("book.json.damaged").exists():
            return book
        found = []
        for late in self.folder.glob("book.json.damaged*"):
            try:
                found.append((late.stat().st_mtime_ns, late.stat().st_size, late))
            except FileNotFoundError:  # another window has it
                pass
        for *state, late in sorted(found, reverse=True):
            if self._book_parts.get(late) == state:
                continue
            self._book_parts[late] = state
            try:
                whole = load(Book, self._read(late))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            alone = Book(book.id, self.folder.name.removesuffix(SUFFIX), book.source, book.pages, created=book.created,
                         progress=book.progress)
            try:
                if book == alone:  # as it was put together: nothing typed since
                    if not set(book.pages) <= set(whole.pages):  # pages were added meanwhile
                        whole = replace(whole, pages=book.pages, source=book.source)
                    if whole.progress is not None:  # pages were finished, or opened again, meanwhile
                        states = {**whole.progress.states, **(book.progress.states if book.progress else {})}
                        whole.progress = LibraryProgress.from_pages(whole.pages, states | self._states_now(states))
                    book = whole
                    self._write(path, book)
                kept, n = path.with_name("book.json.kept"), 1
                while kept.exists():
                    n += 1
                    kept = path.with_name(f"book.json.kept{n}")
                replace_file(late, kept)
            except OSError:
                pass
        return book

    def _states_now(self, states: dict[str, str]) -> dict[str, str]:
        """The pages that had another state when this window last saw them, as their own files say it: either can be the newer."""
        now = {}
        for page in [p for p, state in self._seen.items() if state != states.get(p) and (state in ("open", "done") or p in states)]:
            try:
                now[page] = self._read(self.page_folder(page) / "page.json")["state"]
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return now

    def as_found(self) -> Book:
        """The book as its folder shows it, without book.json. Nothing is written."""
        away = {page for cut in self._cuts() for page in cut["old" if cut.get("made") else "new"]}
        found = [match for p in (self.folder / "pages").glob("p*") if (match := _PAGE.fullmatch(p.name)) and p.name not in away]
        found.sort(key=lambda m: (int(m[1]), -int(m[2] or 0), m[3] == "l"))  # the right page of a spread comes first
        pages = [match[0] for match in found]
        files = sorted((p.name for p in self.source.glob("*") if p.is_file() and not p.name.startswith(".")),
                       key=lambda name: [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", name)])
        suffix = Path(files[0]).suffix.lower() if files else ""
        kind = suffix[1:] if suffix in (".pdf", ".docx") else "images" if len(files) > 1 else "image"
        if kind == "image" and pages:  # the pages of one picture file (TIFF)
            files *= int(found[-1][1])
        return Book(id=secrets.token_hex(8), title=self.folder.name.removesuffix(SUFFIX), pages=pages, created=now(),
                    source=Source(kind=kind, files=files), progress=LibraryProgress())

    def save_book(self, book: Book) -> None:
        with self.writing():
            if book.progress is not None:
                book.progress = LibraryProgress.from_pages(book.pages, book.progress.states)
            self._write(self.folder / "book.json", book)

    def change_book(self, **changes: Any) -> Book:
        with self.writing():  # another window's change, or its cut, must not be written over with what was there before
            book = self.book()
            for name, value in changes.items():
                if not hasattr(book, name):
                    raise AttributeError(name)
                setattr(book, name, value)
            self.save_book(book)
            return book

    # -- pages -------------------------------------------------------------------------------------

    def page(self, page: str) -> Page:
        with self._lock:
            path = self.page_folder(page) / "page.json"
            value = self._recover(path)
            found = load(Page, value) if value is not None else self._found_page(page)
            if value is None:
                self._write(path, found)
            self._seen[page] = found.state
            return found

    def _found_page(self, page: str) -> Page:
        """A page whose page.json was damaged, from its name, its other half and the book's index. Its text is a file of its own."""
        match = _PAGE.fullmatch(page)
        if match is None:
            raise ValueError(f"damaged page: {page}")
        state = (self.book().progress or LibraryProgress()).states.get(page)
        if state not in ("open", "done"):
            state = "open" if (self.page_folder(page) / "text.json").is_file() else "new"
        found = Page(page, int(match[1]) - 1, state=state)
        if match[3]:
            cut, rotation = 0.5, 0
            try:
                other = load(Page, self._read(self.page_folder(page[:-1] + ("l" if match[3] == "r" else "r")) / "page.json"))
                cut, rotation = other.crop[2 if match[3] == "r" else 0], other.rotation
            except (OSError, ValueError):
                pass
            found.side, found.rotation = "right" if match[3] == "r" else "left", rotation
            found.crop = (cut, 0.0, 1.0, 1.0) if match[3] == "r" else (0.0, 0.0, cut, 1.0)
        return found

    def sync_progress(self) -> None:
        """Repair an old or stale index using pages already read for the open book."""
        with self._lock:
            book = self.book()
            self._note_cuts(book)
            if not all(p in self._seen for p in book.pages) or book.progress == LibraryProgress.from_pages(book.pages, self._seen):
                return
            try:
                with self.writing():
                    book = self.book()
                    if all(p in self._seen for p in book.pages):
                        book.progress = LibraryProgress.from_pages(book.pages, self._seen)
                        self._cache_progress(book)
            except OSError:
                pass  # a book that can't be written to opens all the same

    def _cache_progress(self, book: Book) -> None:
        try:
            self.save_book(book)
        except OSError:
            # A read-only manifest must not prevent opening a book or invalidate
            # an already committed page. Retry on the next full book view.
            pass

    def save_page(self, page: Page) -> None:
        with self.writing():
            path = self.page_folder(page.id) / "page.json"
            fresh = page.state == "new" and not path.exists()
            self._write(path, page)
            previous = self._seen.get(page.id)
            self._seen[page.id] = page.state
            # Imports add new pages before their ids are committed to book.pages.
            if fresh or previous == page.state:
                return
            if previous in ("new", "reading", "ready") and page.state in ("new", "reading", "ready"):
                return
            book = self.book()
            if book.progress is None or page.id not in book.pages:
                return
            book.progress.states[page.id] = page.state
            self._cache_progress(book)

    # -- pages that take the place of others, with somebody's work in them (``recut.py``) -------------

    # The new pages get names that no page of the book ever had, and are whole on the disk before the book lists them. The old ones
    # are not touched. So one file, book.json, goes from the pages before to the pages after, and the book opens whole with either.

    def sheet(self, page: str) -> Sheet:
        """All that is known of a page. ``replace_pages`` and ``put_back`` refuse when any of it changed since."""
        with self._lock:
            self._stamps[page] = self._stamp(page)  # first: a change while the rest is read shows as one
            return Sheet(self.page(page), self.text(page), self.done_text(page), self.readings(page),
                         self._rows(self.page_folder(page) / "log.jsonl"), self.reference(page))

    def _stamp(self, page: str) -> dict[str, str]:
        """What is in each file of a page, but for its picture, which is made from the source again."""
        folder = self.page_folder(page)
        found = {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.rglob("*"))
                 if path.is_file() and not path.name.startswith((".scan-", "scan.jpg")) and not path.name.endswith(".new")}
        return {**found, "reference": self.reference(page) or ""}

    def _unchanged(self, pages: list[str]) -> bool:
        try:
            return all(self._stamps[page] == self._stamp(page) for page in pages)
        except FileNotFoundError:
            return False  # this moment: another program is at it

    def log_size(self, page: str) -> int:
        """Grows with every change a proofreader makes."""
        try:
            return (self.page_folder(page) / "log.jsonl").stat().st_size
        except OSError:
            return 0

    def _cuts(self) -> list[dict]:
        """What ``replace_pages`` noted, the first first: {"old", "new": page ids, "made": the new ones are the book's}."""
        found = []
        for path in (self.folder / "cuts").glob("*.json"):
            try:
                cut = self._read(path)
                if path.stem.isdigit() and all(isinstance(page, str) for name in ("old", "new") for page in cut[name]):
                    found.append((int(path.stem), cut))
            except (OSError, ValueError, TypeError, KeyError):
                continue  # damaged: a book put together from its folder then lists both, and nothing is missing
        return [cut for _, cut in sorted(found, key=lambda row: row[0])]

    def same_scan(self) -> dict[str, set[str]]:
        """For each page that was cut or joined after somebody worked on it, or came of it: all those that ever stood for its scan."""
        found: dict[str, set[str]] = {}
        for cut in self._cuts():
            pages = {*cut["old"], *cut["new"]}.union(*(found.get(page, ()) for page in cut["old"] + cut["new"]))
            found.update(dict.fromkeys(pages, pages))
        return found

    def _note_cuts(self, book: Book) -> None:
        """Note which pages are the book's, for the day when book.json is lost. It is no loss when this fails."""
        pages = set(book.pages)
        for path in (self.folder / "cuts").glob("*.json"):
            try:
                cut = self._read(path)
                made = True if pages.issuperset(cut["new"]) else False if pages.issuperset(cut["old"]) else cut.get("made", False)
                if made != cut.get("made", False):
                    self._write(path, {**cut, "made": made})
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue

    def _marks(self, pages: list[str]) -> dict[str, list[str]]:
        """Which texts these pages have now that they are put aside: another one that is there later came from another computer."""
        return {page: sorted({_mark(text) for text in self._loaded(page, [self.page_folder(page) / "text.json", *self._other_texts(page)])})
                for page in pages}

    def late_texts(self) -> list[tuple[str, str, PageText]]:
        """Corrections that another computer made on a page before it was cut or joined here, and that came afterwards: the page that
        was put aside, what tells this text from others (for ``settle_late_text``), and the text. None is ever put into the book."""
        pages, known = set(self.book().pages), {}
        for cut in self._cuts():
            for page, marks in (cut.get("texts") or {}).items():
                known.setdefault(page, set()).update(marks)
        found = []
        for page in known:
            if page in pages:
                continue
            for path in [self.page_folder(page) / "text.json", *self._other_texts(page)]:
                try:
                    stat = path.stat()
                except OSError:
                    continue
                stamp, text = self._text_marks.get(path, (None, None))
                if stamp != (stat.st_mtime_ns, stat.st_size):
                    text = next(self._loaded(page, [path]), None)  # None: still coming, or damaged
                    self._text_marks[path] = (stat.st_mtime_ns, stat.st_size), text
                if text is not None and (mark := _mark(text)) not in known[page]:
                    known[page].add(mark)  # the same one under two names is told of once
                    found.append((page, mark, text))
        return found

    def settle_late_text(self, page: str, mark: str) -> None:
        """The person looked at it. Its file stays where it is."""
        with self.writing():
            for path in (self.folder / "cuts").glob("*.json"):
                try:
                    cut = self._read(path)
                    marks = cut["texts"][page]
                except (OSError, ValueError, TypeError, KeyError):
                    continue
                self._write(path, {**cut, "texts": {**cut["texts"], page: sorted({*marks, mark})}})

    def _gone(self, page: str) -> bool:
        """The book has other pages of the same scan, and not this one. (A page that is being imported is not listed yet either.)"""
        number = _PAGE.fullmatch(page)
        if number is None:
            return False
        try:
            pages = self.book().pages
        except (OSError, ValueError):
            return False
        return page not in pages and any((other := _PAGE.fullmatch(p)) and other[1] == number[1] for p in pages)

    def page_name(self, source_index: int) -> str:
        """The name for the pages of a scan nobody worked on: "p0001", and another one when pages that were put aside have it."""
        number = f"p{source_index + 1:04}"
        taken = any(page.rstrip("rl").split("-")[0] == number for cut in self._cuts() for page in cut["old"] + cut["new"])
        return self._fresh_name(source_index) if taken else number

    def _fresh_name(self, source_index: int) -> str:
        """One that no page of the book ever had."""
        noted = {page.rstrip("rl") for cut in self._cuts() for page in cut["old"] + cut["new"]}
        n = 2
        while (name := f"p{source_index + 1:04}-{n}") in noted or any(self.page_folder(name + half).exists() for half in ("", "r", "l")):
            n += 1
        return name

    def replace_pages(self, old: list[str], sheets: list[Sheet]) -> dict:
        """Put new pages in the place of ``old``, which ``sheet`` read, and name them: the ids in ``sheets`` are changed. Returns what was
        noted ("old", "new"). All of it happens, or nothing does. StaleText when another window changed an old page since,
        or laid a typed text over the book, which knows its words by their page."""
        with self.writing():
            book = self.book()
            if not set(old) <= set(book.pages) or not self._unchanged(old) or self.has_transcription():
                raise StaleText
            name = self._fresh_name(sheets[0].page.source_index)
            for sheet in sheets:
                ident = name + {"right": "r", "left": "l"}.get(sheet.page.side, "")
                sheet.page.id = ident
                for part in (sheet.text, sheet.done, *sheet.readings.values()):
                    if part is not None:
                        part.page = ident
            new = [sheet.page.id for sheet in sheets]
            n = max((int(p.stem) for p in (self.folder / "cuts").glob("*.json") if p.stem.isdigit()), default=0) + 1
            note, cut = self.folder / "cuts" / f"{n}.json", {"old": old, "new": new, "made": False, "texts": self._marks(old)}
            parts = [self._whole("reference") / "pages" / f"{page}.txt" for page in new]
            try:
                self._write(note, cut)
                for sheet, part in zip(sheets, parts, strict=True):
                    self._write_sheet(sheet, part)
                for folder in {note.parent, self.folder / "pages", self.folder}:
                    _settle(folder)
                self._list_instead(book, old, {sheet.page.id: sheet.page.state for sheet in sheets})
            except BaseException:
                if not set(new) <= set(self.book().pages):  # what can't be deleted does no harm: the book doesn't list it
                    for page in new:
                        shutil.rmtree(self.page_folder(page), ignore_errors=True)
                    for path in (*parts, note):
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            pass
                raise
            self._note_cuts(book)
            return cut

    def _write_sheet(self, sheet: Sheet, reference: Path) -> None:
        folder = self.page_folder(sheet.page.id)
        self._write(folder / "page.json", sheet.page)
        for name, text in (("text.json", sheet.text), ("text.done.json", sheet.done)):
            if text is not None:
                self._write(folder / name, text, indent=None if name == "text.json" else 1)
        for reader, reading in sheet.readings.items():
            self._write(folder / "readings" / f"{reader}.json", reading)
        if sheet.log:
            self._write_bytes(folder / "log.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in sheet.log).encode("utf-8"))
        if sheet.reference is not None:
            self._write_bytes(reference, sheet.reference.encode("utf-8"))
            _settle(reference.parent)
        for inside in (folder / "readings", folder):
            _settle(inside)

    def put_back(self, now: list[str], old: list[str], cut: dict | None = None) -> None:
        """The pages that ``replace_pages`` put others in the place of, as they were. StaleText when one of those was read by ``sheet`` and
        changed since, or is not in the book."""
        with self.writing():
            book = self.book()
            if not set(now) <= set(book.pages) or not self._unchanged([page for page in now if page in self._stamps]):
                raise StaleText
            for path in (self.folder / "cuts").glob("*.json"):
                try:
                    noted = self._read(path)
                    last = set(noted["new"]) == set(now)
                except (OSError, ValueError, TypeError, KeyError):
                    continue
                if last:
                    self._write(path, {**noted, "texts": {**noted.get("texts", {}), **self._marks(now)}})
            self._list_instead(book, now, {page: self._read(self.page_folder(page) / "page.json")["state"] for page in old})
            self._note_cuts(book)

    def _list_instead(self, book: Book, old: list[str], states: dict[str, str]) -> None:
        """The one step in which the book goes from some pages to others: book.json is written beside its place and moved over it."""
        where = min(book.pages.index(page) for page in old)
        rest = [page for page in book.pages if page not in old]
        book.pages = rest[:where] + list(states) + rest[where:]
        if book.progress is not None:
            book.progress.states |= states
        self.save_book(book)
        for page in {*old, *states}:
            self._seen.pop(page, None)
            self._stamps.pop(page, None)
            self._text_written.pop(page, None)
            self._text_saves[page] = self._text_saves.get(page, 0) + 1
        self._seen.update(states)

    def change_page(self, page: str, **changes: Any) -> Page:
        with self.writing():
            found = self.page(page)
            for name, value in changes.items():
                if not hasattr(found, name):
                    raise AttributeError(name)
                setattr(found, name, value)
            self.save_page(found)
            return found

    # -- readings ----------------------------------------------------------------------------------

    def readings(self, page: str) -> dict[str, Reading]:
        folder = self.page_folder(page) / "readings"
        if not folder.is_dir():
            return {}
        # A damaged reading is put aside, so the reader reads the page again.
        # A sync client's second copy ("heocr 2.json", "heocr-macbook.json") is not one more reader: the name in it is the first's.
        found = {p.stem: self._recover(p) for p in sorted(folder.glob("*.json")) if _READER.fullmatch(p.stem)}
        return {reader: load(Reading, value) for reader, value in found.items()
                if value is not None and value.get("reader", reader) == reader}

    def save_reading(self, page: str, reading: Reading) -> None:
        if not _READER.fullmatch(reading.reader):
            raise ValueError(f"not a reader id: {reading.reader!r}")
        self._write(self.page_folder(page) / "readings" / f"{reading.reader}.json", reading)

    # -- the text ----------------------------------------------------------------------------------

    def text(self, page: str) -> PageText | None:
        path = self.page_folder(page) / "text.json"
        with self._lock:  # another thread may be putting the file aside
            there = path.is_file()
            if not there and self.text_lost(page):
                lost = path.with_name("text.json.damaged-lost")
                if self._whole_text_in(lost, page):  # it was still being copied when it was put aside
                    replace_file(lost, path)
                    there = True
            if there:
                try:
                    value = self._recover(path)
                except FileNotFoundError:  # it went away this moment: another window is putting it aside
                    value = None
                if value is not None:
                    return load(PageText, value)
            elif not self.text_lost(page):
                return None
            # Damaged: the text as it was at the last "page done", if there is one; otherwise the draft is made again from the
            # readings. The damaged file stays beside it (text.json.damaged).
            done = self.done_text(page)
            if done is not None:
                self._write(path, done, indent=None)
                self._not_lost(page)
            return done

    def _whole_text_in(self, path: Path, page: str) -> bool:
        return next(self._loaded(page, [path]), None) is not None

    def text_lost(self, page: str) -> bool:
        """The page's damaged text was put aside, in this window or an earlier one, and nothing took its place yet. A text that
        is only not there may still be on its way from another computer: a new draft must not take its name."""
        return (self.page_folder(page) / "text.json.damaged-lost").is_file()

    def _not_lost(self, page: str) -> None:
        """Another text took the place of the lost one, which is kept like any damaged file."""
        lost = self.page_folder(page) / "text.json.damaged-lost"
        if lost.is_file():
            replace_file(lost, self._aside(lost.with_name("text.json")))

    def changed(self, page: str) -> bool:
        """The proofreader changed something on the page: each change is in its log."""
        try:
            return (self.page_folder(page) / "log.jsonl").stat().st_size > 0
        except OSError:
            return False

    # When a book in iCloud (or another synced folder) was edited on two computers, the sync client keeps one text.json and puts
    # the other beside it as "text 2.json" or "text (1).json". Its corrections are someone's work: the window tells of it.

    # So is a text that was put aside as damaged while it was still being copied, and is whole now.

    def _other_texts(self, page: str) -> list[Path]:
        """The files of other texts, the last written first."""
        found = []
        try:
            for path in self.page_folder(page).iterdir():
                if _OTHER_TEXT.fullmatch(path.name) or _PUT_ASIDE.fullmatch(path.name):
                    found.append((path.stat().st_mtime_ns, path.name, path))
        except OSError:
            return []
        return [path for *_, path in sorted(found, reverse=True)]

    def pages_with_other_text(self) -> list[str]:
        """The pages that have one."""
        return [page for page in self.book().pages if self.has_other_text(page)]

    def has_other_text(self, page: str) -> bool:
        """Only looks: no file is moved, and no page's own text is read where there is no file of another."""
        others = self._other_texts(page)
        own = next(self._loaded(page, [self.page_folder(page) / "text.json"]), None) if others else None
        return self._other_than(own, page, others) is not None

    def _other_than(self, text: PageText | None, page: str, others: list[Path]) -> PageText | None:
        here = _work(text or PageText(page))
        return next((other for other in self._loaded(page, others) if _work(other) != here), None)

    def other_text(self, page: str) -> PageText | None:
        """The page's text from another computer, when it is not the same as this one's (``_work``). The last written first."""
        others = self._other_texts(page)
        return self._other_than(self.text(page), page, others) if others else None

    def _loaded(self, page: str, paths: list[Path]) -> Iterator[PageText]:
        for path in paths:
            try:
                # Without the lock: a file that is only in the cloud is fetched here, and the window must not wait for that.
                other = load(PageText, json.loads(path.read_text("utf-8")))
                if other.page == page:
                    yield other
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue  # still coming from the cloud, or damaged: it stays where it is

    def keep_other_text(self, page: str, text: PageText) -> None:
        """Put the text shown now beside the other one, before the other takes its place."""
        if any(_work(other) == _work(text) for other in self._loaded(page, self._other_texts(page))):
            return
        n = 1
        while (path := self.page_folder(page) / f"text (this computer {n}).json").exists():
            n += 1
        self._write(path, text, indent=None)

    def settle_other_texts(self, page: str) -> None:
        """The editor chose the text shown over the other one. The files are not deleted, only no longer told of. A third text, which
        they were not shown yet, is told of next."""
        with self._lock:
            offered = self.other_text(page)
            settled = [_work(text) for text in (self.text(page), offered) if text is not None]
            for path in self._other_texts(page):
                if not any(_work(other) in settled for other in self._loaded(page, [path])):
                    continue
                aside, n = path.with_name(path.name + ".kept"), 1
                while aside.exists():
                    n += 1
                    aside = path.with_name(f"{path.name}.kept{n}")
                replace_file(path, aside)

    def text_stamp(self, page: str) -> tuple | None:
        """Changes with every save of the page's text, also one by another window or a sync client. Cheap: the file is not read."""
        try:
            found = (self.page_folder(page) / "text.json").stat()
        except OSError:
            return None
        return self._text_saves.get(page, 0), found.st_mtime_ns, found.st_size

    def changed_elsewhere(self, page: str) -> bool:
        """The page's text is not what this app last wrote: a sync client brought another computer's. Its revision may be the
        same, when both computers changed the page as many times."""
        known = self._text_written.get(page)
        if known is None:
            return False
        try:
            return hashlib.sha256((self.page_folder(page) / "text.json").read_bytes()).hexdigest() != known
        except OSError:
            return False

    def draft_lines(self, page: str) -> list[dict] | None:
        """For Find, skip constructing every choice and box. None requires normal text recovery."""
        value = self._if_there(self.page_folder(page) / "text.json")
        return value.get("lines", []) if isinstance(value, dict) else None

    def repeat_answers(self, page: str) -> dict[str, str]:
        """Read the draft's repeat decisions without loading its lines and choices."""
        path = self.page_folder(page) / "text.json"
        value = self._if_there(path)
        return value.get("repeat_answers", {}) if isinstance(value, dict) else {}

    @contextmanager
    def writing(self):
        """One writer at a time in the whole book, also across windows and processes: for what is read, checked and written."""
        with self._lock:
            if self._writers:
                yield
                return
            with open(self.folder / ".text.lock", "a+b") as lock:
                if os.name == "nt":
                    import msvcrt

                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock, fcntl.LOCK_EX)
                self._writers += 1
                try:
                    yield  # Closing the descriptor releases either kind of lock.
                finally:
                    self._writers -= 1

    def save_text(self, text: PageText, change: dict | None = None, *, check_revision: bool = False) -> PageText:
        """Save a page's text and record a proofreader's change when supplied."""
        if text.schema > SCHEMA:
            raise NewerText
        with self.writing():
            if self._gone(text.page):
                raise PageGone
            path = self.page_folder(text.page) / "text.json"
            if check_revision:
                value = self._if_there(path)
                revision = value.get("revision", 0) if isinstance(value, dict) else 0
                if isinstance(value, dict) and value.get("schema", SCHEMA) > SCHEMA:
                    raise NewerText
                if text.revision != revision:
                    raise StaleText
            text.revision += 1
            written = self._write(path, text, indent=None)
            self._text_written[text.page] = hashlib.sha256(written.encode("utf-8")).hexdigest()
            self._text_saves[text.page] = self._text_saves.get(text.page, 0) + 1
            self._not_lost(text.page)
            if change is not None:
                # Each change keeps the moment it was made (UTC, to the second).
                self._append(self.page_folder(text.page) / "log.jsonl", {**change, "at": change.get("at") or now()})
            return text

    def second_pass(self) -> list[str]:
        """Page IDs still to check. Older versions ignore this optional file."""
        pending = self._if_there(self.folder / "second-pass.json")
        if not isinstance(pending, list) or not all(isinstance(p, str) for p in pending):
            return []
        cuts = self._cuts()
        if not cuts:
            return pending
        pages = self.book().pages
        return [*dict.fromkeys(now for page in pending for now in self._stand_for(page, pages, cuts))]

    @staticmethod
    def _stand_for(page: str, pages: list[str], cuts: list[dict]) -> list[str]:
        """The page, or those that are in the book now in its place. One that was never there stays as it is."""
        if page in pages:
            return [page]
        seen, groups = {page}, [[page]]
        for group in groups:
            for cut in cuts:
                for here, there in ((cut["old"], cut["new"]), (cut["new"], cut["old"])):
                    if set(group) & set(here) and not seen & set(there):
                        if set(there) <= set(pages):
                            return there
                        seen |= set(there)
                        groups.append(there)
        return [page]

    def save_second_pass(self, pending: list[str]) -> None:
        self._write(self.folder / "second-pass.json", pending, indent=None)

    def keep_done(self, page: str) -> None:
        text = self.text(page)
        if text is not None:
            self.restore_done(page, text)

    def done_text(self, page: str) -> PageText | None:
        path = self.page_folder(page) / "text.done.json"
        value = self._if_there(path)
        return load(PageText, value) if value is not None else None

    def restore_done(self, page: str, text: PageText | None) -> None:
        path = self.page_folder(page) / "text.done.json"
        if text is None:
            path.unlink(missing_ok=True)
        else:
            self._write(path, text)

    # -- weights and costs -------------------------------------------------------------------------

    def weights(self) -> Weights:
        path = self.folder / "weights.json"
        value = self._if_there(path)
        return load(Weights, value) if value is not None else Weights()  # damaged: learned again from the next pages

    def save_weights(self, weights: Weights) -> None:
        self._write(self.folder / "weights.json", weights)

    def add_cost(self, reader: str, page: str, usd: float) -> None:
        self._append(self.folder / "costs.jsonl", {"reader": reader, "page": page, "usd": usd})

    def spent(self) -> float:
        """What the services have cost for this book so far, in US dollars."""
        return sum((row["usd"] for row in self._rows(self.folder / "costs.jsonl") if isinstance(row.get("usd"), (int, float))), 0.0)

    def add_history(self, row: dict) -> None:
        """One finished page and what happened to its marked places (``editing.page_stats``)."""
        self._append(self.folder / "history.jsonl", row)

    def history(self) -> list[dict]:
        return self._rows(self.folder / "history.jsonl")

    # -- the reference text: another edition of the book, for comparison only ------------------------

    def save_reference(self, text: str, pages: dict[str, str]) -> None:
        """Keep the reference file as it came and its part for each page; a new file replaces the old one entirely."""
        with self.writing():
            for page in pages:
                self.page_folder(page)  # checks the id
            with self._whole_folder("reference") as folder:
                for page, part in pages.items():
                    self._write_bytes(folder / "pages" / f"{page}.txt", part.encode("utf-8"))
                self._write_bytes(folder / "book.txt", text.encode("utf-8"))

    def has_reference(self) -> bool:
        return (self._whole("reference") / "book.txt").is_file()

    def reference(self, page: str) -> str | None:
        self.page_folder(page)
        try:
            return (self._whole("reference") / "pages" / f"{page}.txt").read_text("utf-8")
        except FileNotFoundError:
            return None

    # -- an existing transcription, laid over the draft of each page -----------------------------------

    def save_transcription(self, text: str, pages: dict[str, str], integrity: bool = False, *,
                           places: dict[str, list] | None = None, typed: bytes | None = None,
                           match: dict | None = None) -> None:
        """Keep the transcription as it came, its part for each page, and the option; a new one replaces the old. For a typed
        Word file, also the file itself and, for each page, where each word of its part is in the file (``typed_word``).
        ``match``: how it was cut to the images (``typed_match``)."""
        with self.writing():
            for page in {*pages, *(places or {})}:
                self.page_folder(page)  # checks the id
            old = self._laid
            with self._whole_folder("transcription") as folder:
                for page, part in pages.items():
                    self._write_bytes(folder / "pages" / f"{page}.txt", part.encode("utf-8"))
                for page, words in (places or {}).items():
                    self._write(folder / "pages" / f"{page}.places.json", words, indent=None)
                if typed is not None:
                    self._write_bytes(folder / "typed.docx", typed)
                self._write_bytes(folder / "book.txt", text.encode("utf-8"))
                self._write(folder / "options.json", {"integrity": bool(integrity)})
                if match is not None:
                    self._write(folder / "match.json", match, indent=None)
                for name in ("review.json", "pending.docx", "pending.txt"):  # the review it came with goes on
                    if (old / name).is_file():
                        self._write_bytes(folder / name, (old / name).read_bytes())

    def transcription(self, page: str) -> tuple[str, bool] | None:
        """This page's part of the transcription and whether unclosed quotes and brackets are marked."""
        self.page_folder(page)
        folder = self._laid
        try:
            part = (folder / "pages" / f"{page}.txt").read_text("utf-8")
        except FileNotFoundError:
            return None
        options = self._read(folder / "options.json") if (folder / "options.json").is_file() else {}
        return part, bool((options or {}).get("integrity"))

    def is_typed(self, page: str) -> bool:
        """The transcription has words for this page. Cheap: they are not read."""
        try:
            return (self._laid / "pages" / f"{page}.txt").stat().st_size > 0
        except OSError:
            return False

    def typed_match(self) -> dict | None:
        """How the typed text was cut to the images: {"how", "few", "ways", "parts": [[from, to] in ``typed_text``], "match": the part on
        each image, "doubt", "look", "seen"}; None for a text laid by a version that did not keep it."""
        found = self._if_there(self._laid / "match.json")
        return found if isinstance(found, dict) and {"how", "few", "ways", "parts", "match", "look", "seen"} <= found.keys() else None

    def keep_typed_match(self, match: dict) -> None:
        with self._lock:
            self._write(self._laid / "match.json", match, indent=None)

    def laid_marks(self) -> dict | None:
        """What the small differences of the typed text were marked by last."""
        return self._if_there(self._laid / "marks.json")

    def keep_laid_marks(self, marks: dict) -> None:
        with self._lock:
            self._write(self._laid / "marks.json", marks, indent=None)

    def typed_text(self) -> str:
        """The whole typed text that is laid over the pages."""
        return (self._laid / "book.txt").read_bytes().decode("utf-8")

    def typed_integrity(self) -> bool:
        options = self._if_there(self._laid / "options.json")
        return bool(isinstance(options, dict) and options.get("integrity"))

    def transcription_places(self, page: str) -> list | None:
        """Where each word of this page's part is in the typed Word file; None when there is no such file or map."""
        self.page_folder(page)
        path = self._laid / "pages" / f"{page}.places.json"
        return self._if_there(path)

    def typed_file(self) -> bytes | None:
        """The typed Word file laid over the pages, as it came; None when the transcription was not a Word file."""
        try:
            return (self._laid / "typed.docx").read_bytes()
        except FileNotFoundError:
            return None

    # -- review: a typed file opened with its scan, laid over the pages once they are read ------------------

    def start_review(self, *, data: bytes | None = None, text: str | None = None) -> None:
        """Keep the typed file (a Word file's bytes or a text) until the pages are read and it can be laid over them."""
        with self._lock:
            folder = self._laid
            folder.mkdir(parents=True, exist_ok=True)
            if data is not None:
                self._write_bytes(folder / "pending.docx", data)
            else:
                self._write_bytes(folder / "pending.txt", (text or "").encode("utf-8"))
            self._write(folder / "review.json", {"laid": False, "error": ""})

    def review(self) -> dict | None:
        """{"laid", "error"} for a book opened for review; None for any other."""
        path = self._laid / "review.json"
        found = self._if_there(path)
        return found if isinstance(found, dict) else None

    def review_file(self) -> tuple[bytes | None, str | None] | None:
        """The typed file waiting to be laid over: (Word bytes, None) or (None, text); None when nothing waits."""
        folder = self._laid
        try:
            return (folder / "pending.docx").read_bytes(), None
        except FileNotFoundError:
            pass
        try:
            return None, (folder / "pending.txt").read_text("utf-8")
        except FileNotFoundError:
            return None

    def keep_laying(self, pages: list[str], imported_now: bool = False) -> None:
        """The pages a typed file is still to be laid over (``laying.json``), so a book closed on the way goes on when it opens."""
        path = self.folder / "laying.json"
        if pages:
            self._write(path, {"pages": list(pages), "imported_now": imported_now}, indent=None)
        else:
            path.unlink(missing_ok=True)

    def laying(self) -> tuple[list[str], bool]:
        path = self.folder / "laying.json"
        found = self._if_there(path)
        if not isinstance(found, dict) or not isinstance(found.get("pages"), list):
            return [], False
        return [page for page in found["pages"] if isinstance(page, str)], bool(found.get("imported_now"))

    def finish_review(self, error: str = "") -> None:
        """The typed file was laid over (``error`` "") or could not be: the waiting copy goes once it is laid."""
        with self._lock:
            folder = self._laid
            found = self.review() or {}
            self._write(folder / "review.json", {**found, "laid": not error, "error": error})
            if not error:
                for name in ("pending.docx", "pending.txt"):
                    (folder / name).unlink(missing_ok=True)

    def has_typed_file(self) -> bool:
        return (self._laid / "typed.docx").is_file()

    def transcription_stamp(self) -> tuple:
        """Another one for every typed text that is laid over the book."""
        found = (self._laid / "book.txt").stat()
        return found.st_ino, found.st_mtime_ns, found.st_size

    def has_transcription(self) -> bool:
        return (self._laid / "book.txt").is_file()

    def save_pasted(self, text: str) -> Path:
        """Keep pasted text as it came."""
        with self._lock:
            folder = self.folder / "pasted"
            folder.mkdir(exist_ok=True)
            path = folder / f"{len(list(folder.glob('*.txt'))) + 1:03}.txt"
            path.write_text(text, "utf-8")
            return path
