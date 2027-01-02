"""What the parts promise each other. Each part is one package; the workflow calls it only through what is written here.

    intake, reading   part A   pages from files; heocr on this computer
    deciding          part B   one text from several readings
    services          part C   Gemini and Claude, with the person's own key
    window            part D   what the proofreader sees
    export, donation  part E   Word; sending proofread pages, with consent

``Parts()`` takes the packages of the app. Tests pass others (tests/support.py has readers that answer from files).
"""

from __future__ import annotations

import errno
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Callable, Protocol, runtime_checkable

from heocr_proofreader.model import Choice, Family, PageText, Print, Reading, Weights
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store


class PartError(Exception):
    """Something the person has to know. ``code`` is one of the codes in docs/ARCHITECTURE.md; the window has the words for it."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def file_problem(error: Exception) -> str:
    """The code for a file that could not be read or saved: a full disk has its own, for there is something to do about it."""
    full = (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
    return "disk_full" if isinstance(error, OSError) and error.errno in full else "unreadable"


# -- readers (parts A and C) --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Progress:
    """How far a reader is with a page: finished work, never an estimate.

    ``stage`` is one of heocr's ("open", "layout", "ocr", "lines", "tables", "order", "finish"); others can come. ``lines`` is None in a
    stage without a count. ``round`` goes up when the page's lines are read once more, and ``line`` then starts again."""

    stage: str
    line: int = 0
    lines: int | None = None
    round: int = 1


@dataclass(frozen=True)
class PageJob:
    """One page to read."""

    page: str
    scan: Path  # scan.jpg, upright and cropped
    print: Print = "unknown"
    instructions: str = ""  # the proofreader's, for this book
    # Settle the first answer and reserve the maximum for both retry parts.
    reserve_retry: Callable[[float, float], bool] | None = field(default=None, repr=False, compare=False)
    # A reader that knows how far it is says so here, from any thread. It returns at once.
    tell: Callable[[Progress], None] | None = field(default=None, repr=False, compare=False)


@runtime_checkable
class Reader(Protocol):
    """Reads one page. The workflow calls ``read`` in a thread of its own."""

    id: str  # "heocr", "heocr-n2", "gemini", "claude"
    family: Family
    paid: bool  # it costs the person money: asked for an estimate, and stopped by the cap

    def ready(self) -> str:
        """"" when it can read now, or a code: "no_key", "no_model", "no_tesseract"."""

    def estimate(self, job: PageJob) -> float:
        """What the initial request will cost at most, in US dollars. 0.0 when not paid."""

    def read(self, job: PageJob, cancel: threading.Event) -> Reading:
        """The page as this reader sees it, letter by letter: no reader corrects spelling, punctuation or niqqud.

        Never raises for what can be expected: a refusal, no network, a bad key or a slow answer is a ``Reading`` with a status and
        a reason. Returns soon after ``cancel`` is set."""


# -- the packages -------------------------------------------------------------------------------------------------------------


class Intake(Protocol):
    def create_book(self, paths: list[Path], library: Path, title: str | None = None) -> Store:
        """A book from one PDF, one Word file, one image, several images or one folder of images.

        Copies the files, makes the pages (a spread becomes two, the right one first) and returns at once: ``scan.jpg`` is made later,
        by ``prepare_scan``. Page ids: ``p0001`` for a whole page, ``p0001r`` and ``p0001l`` for a spread's halves, numbered from
        1 by ``source_index``. Raises PartError("not_supported" | "no_pages" | "unreadable" | "encrypted")."""

    def prepare_scan(self, store: Store, page: str) -> Path:
        """Make ``scan.jpg`` (upright, cropped, about 300 dpi, longest side at most 4500 pixels) and the page's width and height,
        unless they are there."""

    def set_split(self, store: Store, source_index: int, at: float | None, rotation: int | None = None) -> list[str]:
        """The proofreader's correction: cut this source page at ``at`` (a fraction of its width), or keep it whole (None), and turn it.
        Replaces its pages in the book and returns the new ids. Their scans, readings and texts are thrown away.
        Raises PartError("page_open") when one of them was already worked on: ``Session.set_split`` shares such a page's work between
        its halves (``recut.py``)."""


class Reading_(Protocol):
    def local_readers(self) -> list[Reader]:
        """heocr's readers that this copy of the app has, the best first. Family "heocr", not paid, no network."""


@dataclass
class Pasted:
    """A pasted book, matched to its pages."""

    pages: dict[str, str] = field(default_factory=dict)  # page id -> its text
    left: list[str] = field(default_factory=list)  # pieces that fit no page, in order
    unsure: list[str] = field(default_factory=list)  # pages whose beginning or end was a guess


class Deciding(Protocol):
    def decide(self, page: str, readings: dict[str, Reading], print: Print, weights: Weights,
               current: PageText | None = None, *, expected_folio: int | None = None) -> PageText:
        """The page's text from its readings (those with status "ok"; the others are ignored).

        With ``current``: make it again after another reader answered. Tokens with ``by == "user"``, all notes, the kind of lines with
        ``by == "user"`` and every ``starts`` stay, with their ids; call ``model.renumber`` after copying ``starts``. Everything else comes
        from the readings, so the result is the same in whatever order they arrived. The adjacent pages may supply an expected
        printed folio. It supports a reader's choice for a folio located on the scan."""

    def line_choices(self, text: PageText, line: str, readings: dict[str, Reading]) -> list[Choice]:
        """This whole line as each reader has it, equal ones together, the likeliest first."""

    def replace_line(self, text: PageText, line: str, new: str) -> PageText:
        """The same page with this line's text replaced. Words that stay keep their token; new ones get a place estimated between
        their neighbours. Everything in the line is then ``by="user"``."""

    def split_pasted(self, text: str, pages: list[tuple[str, Reading]]) -> Pasted:
        """Cut a whole pasted book into pages, by comparing it with heocr's readings of them, given in reading order."""

    def reference_diff(self, text: PageText, reference: str) -> dict:
        """The page's lines that differ from its part of the reference text, word by word. For comparison only."""

    def learn(self, weights: Weights, print: Print, readings: dict[str, Reading], final: PageText) -> Weights:
        """Count who was right on a finished page. Returns new weights; the same page is never given twice."""

    def refresh_weights(self, draft: PageText, current: PageText) -> PageText:
        """Update only untouched votes, keeping the current slots and layout."""

    def check_weights(self, final: PageText, prior: PageText, learned: PageText) -> list[int] | None:
        """Errors in differing predictions, measured against the words that were checked."""


class KeyStore(Protocol):
    """The person's keys, in the system's keychain. Nothing else in the app ever holds one."""

    def has(self, service: str) -> bool: ...
    def set(self, service: str, key: str) -> None: ...
    def forget(self, service: str) -> None: ...


class Services(Protocol):
    def keys(self) -> KeyStore: ...

    def service_readers(self) -> list[Reader]:
        """Gemini and Claude, also without a key (``ready()`` then says "no_key")."""

    def check_key(self, service: str) -> str:
        """Ask the service, with a call that costs nothing, if the stored key works: "" or "bad_key", "no_network", "no_quota"."""


class Export(Protocol):
    def export_docx(self, store: Store, target: Path, *, preserve_lines: bool = False, preset: str = "layout") -> dict:
        """The whole book as Word. Returns {"pages": n, "undone": [page ids not marked done], "strong": number of places still marked}."""

    def export_changes(self, rows: list[dict], target: Path, list_format: str = "word", *, title: str = "",
                       labels: dict | None = None) -> dict:
        """What review changed in a typed file, one row a place ({"page", "line", "typed", "text", "by"}), as "word", "csv" or
        "text". Returns {"rows": n}."""

    def untyped_block(self, first: int, last: int, text: PageText | None = None, *, done: bool = True, before: str = "") -> str:
        """Word paragraphs for scan pages that the typed file does not have: a line that says so, and the ``text`` if there is one."""

    def write_file(self, target: Path, data: bytes) -> None:
        """``data`` at ``target``, whole or not at all; PartError("file_open") while a word processor has it open."""


class Donation(Protocol):
    def page_done(self, store: Store, page: str, settings: Settings) -> bool:
        """Put a finished page in the line to be sent, if ``settings.consent == "yes"`` and the book's ``public_domain == "yes"``.
        Returns whether it did. Does not wait for the network."""

    def page_reopened(self, store: Store, page: str) -> None:
        """Remove an undone page from the queue. A request already started can finish."""

    def send_waiting(self, settings: Settings, cancel: threading.Event) -> int:
        """Send what waits; called in the background. What can't be sent stays for the next time. Checks the consent again for
        each page: with "no", everything that waits is thrown away."""

    def waiting(self) -> int: ...

    def finished_pages(self, stores: Iterable[Store]) -> list[tuple[Store, str]]:
        """Done pages in public-domain books never queued or sent, e.g. finished before the yes."""

    def pending_pages(self, stores: Iterable[Store]) -> list[dict]:
        """Done pages in public-domain books not yet donated, each with why it waits: queued, finished or refused."""

    def queue_finished(self, stores: Iterable[Store], settings: Settings) -> int:
        """Queue what ``finished_pages`` lists, only with the current yes. Returns how many."""

    def status(self) -> dict:
        """{"sent", "waiting", "last_sent"} for this computer."""

    def forget(self) -> None:
        """Delete everything that waits, now. Called when the person takes the consent back, also with no book open. A request that is
        already on its way can't be called back; none starts after this returns."""


@dataclass
class Parts:
    """The packages the workflow uses."""

    intake: ModuleType | Intake | None = None
    reading: ModuleType | Reading_ | None = None
    deciding: ModuleType | Deciding | None = None
    services: ModuleType | Services | None = None
    export: ModuleType | Export | None = None
    donation: ModuleType | Donation | None = None

    def __post_init__(self) -> None:
        from importlib import import_module

        for name in ("intake", "reading", "deciding", "services", "export", "donation"):
            if getattr(self, name) is None:
                setattr(self, name, import_module(f"heocr_proofreader.{name}"))


Notify = Callable[[str, dict], None]
"""The workflow tells the window: (event, data). The events are in docs/ARCHITECTURE.md."""
