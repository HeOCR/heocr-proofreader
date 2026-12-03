"""The desktop window and its narrow bridge to an open book."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from threading import Event, Lock

from heocr_proofreader import intake
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session

UI = Path(__file__).resolve().parent / "ui"
SESSION_CALLS = {"book_view", "page_view", "show", "edit", "done", "next_place", "line_choices", "set_book", "set_split"}
BOOK_FIELDS = {"public_domain", "scan_from", "instructions", "print"}


def page_html(bridge: str = "") -> str:
    """Assemble the offline page. The localhost preview supplies its own bridge."""
    def read(name: str) -> str:
        return (UI / name).read_text(encoding="utf-8")

    strings = json.dumps(json.loads(read("strings.json")), ensure_ascii=True).replace("<", "\\u003c")
    script = f"{bridge}\nconst STRINGS = {strings};\n{read('proofreader.js')}"
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode("ascii")
    style = read("style.css")
    for family in ("noto-sans-hebrew", "noto-serif-hebrew"):
        path = UI / "fonts" / f"{family}.woff2"
        if path.is_file():
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            style = f"@font-face{{font-family:{family};font-weight:100 900;src:url(data:font/woff2;base64,{encoded})}}\n" + style
    # pywebview's native DOM drop registration uses evaluate_js (which wraps eval).
    return (read("index.html").replace("SCRIPT_HASH", digest)
            .replace("DOM_EVAL", "" if bridge else " 'unsafe-eval'")
            .replace("PREVIEW_CONNECT", "connect-src 'self';" if bridge else "")
            .replace("INLINE_STYLE", style).replace("INLINE_SCRIPT", script))


class Api:
    """Only public methods are callable from the page."""

    def __init__(self, settings: Settings) -> None:
        self._settings, self._window, self._session = settings, None, None
        self._lock = Lock()
        self._event_lock = Lock()
        self._drop_setup = Lock()
        self._closing = Event()
        self._dropped: list[Path] = []
        self._generation = 0
        self._pending: dict[tuple, dict] = {}

    def _event(self, generation: int, name: str, data: dict) -> None:
        # Session can call this while holding its own lock. Never call back from here.
        with self._event_lock:
            if generation == self._generation:
                self._pending[name, data.get("page"), data.get("reader")] = {"name": name, **data}

    def _stop(self) -> None:
        with self._event_lock:
            self._generation += 1
            self._pending.clear()
        if self._session:
            self._session.close()
            self._session = None

    def _open(self, store: Store) -> dict:
        self._stop()
        generation = self._generation
        self._session = Session(store, self._settings, lambda name, data: self._event(generation, name, data))
        return self._session.book_view()

    def updates(self) -> list[dict]:
        """Drain coalesced updates without making calls into a closing web view."""
        with self._event_lock:
            events = list(self._pending.values())
            self._pending.clear()
            return events

    def _register_drop(self) -> None:
        from webview.dom import DOMEventHandler

        with self._drop_setup:
            if not self._closing.is_set():
                target = self._window.dom.get_element("#welcome")
                if target is not None:
                    target.events.drop += DOMEventHandler(self._receive_drop, prevent_default=True)

    def _begin_close(self) -> bool:
        # A close request on the GUI thread must never block native DOM setup.
        if not self._drop_setup.acquire(blocking=False):
            return False
        try:
            self._closing.set()
            return True
        finally:
            self._drop_setup.release()

    def _receive_drop(self, event: dict) -> None:
        files = event.get("dataTransfer", {}).get("files", [])
        with self._event_lock:
            if not self._closing.is_set():
                self._dropped = [Path(file["pywebviewFullPath"]) for file in files if file.get("pywebviewFullPath")]
                self._pending["drop", None, None] = {"name": "drop"}

    def library(self) -> list[dict] | dict:
        try:
            return [{"id": path.name, "title": path.stem} for path in Store.books(self._settings.library_folder)]
        except OSError:
            return {"error": "unreadable"}

    def open_book(self, name: str) -> dict:
        with self._lock:
            try:
                for path in Store.books(self._settings.library_folder):
                    if path.name == name:
                        return self._open(Store(path))
                return {"error": "unreadable"}
            except (OSError, ValueError):
                return {"error": "unreadable"}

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
            with self._lock:
                if self._closing.is_set():
                    return None
                try:
                    return self._open(intake.create_book([Path(p) for p in chosen], self._settings.library_folder))
                except PartError as error:
                    return {"error": error.code}
                except (OSError, ValueError):
                    return {"error": "unreadable"}
        return None

    def call(self, name: str, *args) -> object:
        """The page-facing subset of Session's commands."""
        with self._lock:
            if self._session is None or name not in SESSION_CALLS:
                return {"error": "bad_change"}
            try:
                if name == "set_book":
                    changes, = args
                    if not isinstance(changes, dict) or not changes.keys() <= BOOK_FIELDS:
                        return {"error": "bad_change"}
                    if any(not isinstance(value, str) for value in changes.values()):
                        return {"error": "bad_change"}
                    if changes.get("public_domain", "unknown") not in {"yes", "no", "unknown"}:
                        return {"error": "bad_change"}
                    if changes.get("print", "unknown") not in {"unknown", "modern", "old", "pointed"}:
                        return {"error": "bad_change"}
                    return self._session.set_book(**changes)
                return getattr(self._session, name)(*args)
            except PartError as error:
                return {"error": error.code}
            except (KeyError, IndexError, TypeError, ValueError):
                return {"error": "bad_change"}
            except OSError:
                return {"error": "unreadable"}

    def scan(self, page: str) -> str | dict:
        with self._lock:
            if self._session is None:
                return {"error": "bad_change"}
            try:
                scan = self._session.scan(page).read_bytes()
            except PartError as error:
                return {"error": error.code}
            except (OSError, ValueError):
                return {"error": "unreadable"}
            return "data:image/jpeg;base64," + base64.b64encode(scan).decode("ascii")


def run(settings: Settings) -> None:
    import webview

    api = Api(settings)
    api._window = webview.create_window("HeOCR Proofreader", html=page_html(), js_api=api, width=1280,
                                        height=860, min_size=(900, 600), text_select=True)
    api._window.events.loaded += api._register_drop
    api._window.events.closing += api._begin_close
    try:
        webview.start(private_mode=True, http_server=False)
    finally:
        with api._lock:
            api._stop()
