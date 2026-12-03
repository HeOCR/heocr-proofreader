"""Part D: the window. A FIRST VERSION by the architect, to see the parts at work: plain, no marks to choose from. Part D replaces this package.

The page is one HTML string inside the system's web view: no web server, no URL, and a content security policy that lets it load nothing.
It calls ``Api`` and gets ``proofreader.event(name, data)`` back."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from heocr_proofreader import intake
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session

UI = Path(__file__).resolve().parent / "ui"


def page_html() -> str:
    return (UI / "index.html").read_text("utf-8")


class Api:
    """What the page may call. pywebview shows it every public name, so everything else is private."""

    def __init__(self, settings: Settings) -> None:
        self._settings, self._window, self._session = settings, None, None

    def _event(self, name: str, data: dict) -> None:
        if self._window is not None:
            self._window.evaluate_js(f"proofreader.event({json.dumps(name)}, {json.dumps(data, ensure_ascii=False)})")

    def _open(self, store: Store) -> dict:
        if self._session:
            self._session.close(0)
        self._session = Session(store, self._settings, self._event)
        return self._session.book_view()

    def new_book(self) -> dict | None:
        import webview

        chosen = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True)
        if not chosen:
            return None
        try:
            return self._open(intake.create_book([Path(p) for p in chosen], self._settings.library_folder))
        except PartError as e:
            return {"error": e.code}

    def call(self, name: str, *args) -> object:
        """A method of the open Session, by name."""
        if name not in ("book_view", "page_view", "show", "edit", "done", "next_place", "line_choices", "read_all", "read_again", "set_book", "paste", "set_split"):
            return {"error": "bad_change"}
        try:
            return getattr(self._session, name)(*args)
        except PartError as e:
            return {"error": e.code}

    def scan(self, page: str) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(self._session.scan(page).read_bytes()).decode("ascii")


def run(settings: Settings) -> None:
    import webview

    api = Api(settings)
    api._window = webview.create_window("HeOCR Proofreader", html=page_html(), js_api=api, width=1280, height=860, min_size=(900, 600), text_select=True)
    webview.start(private_mode=True, http_server=False)
    if api._session:
        api._session.close()
