"""Open the desktop UI in a local browser with the invented book and canned readers."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from heocr_proofreader import intake
from heocr_proofreader.parts import Notify
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api, page_html
from heocr_proofreader.workflow import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from support import SCANS, all_read, parts, wait_for

METHODS = {"library", "open_book", "new_book", "call", "scan", "updates", "key",
           "preferences", "preference", "donation_status", "send_finished", "donation_pages", "consent_seen", "import_reference", "credits", "open_credit_link", "export_word", "export_text", "delete_books", "unsent_pages", "library_folder", "reveal_export", "paste_word", "remember", "page_summaries", "search", "replace_words",
           "new_version", "open_updates", "book_download"}
BRIDGE = """
window.pywebview = {api: Object.fromEntries(METHODS.map(name => [name, async (...args) => {
  const response = await fetch("/bridge", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name, args}),
  });
  return response.json();
}]))};
"""


class PreviewSettings(Settings):
    def save(self) -> None:
        """Preferences only last for this preview process."""


class Preview(Api):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings, position_file=settings.library_folder / "positions.json")
        self._large_book: Path | None = None

    def _make_session(self, store: Store, notify: Notify) -> Session:
        # Invented counts, so Contribute shows each reason a page can wait for.
        waiting = [{"book": store.book().id, "title": store.book().title, "page": page, "number": number, "reason": reason}
                   for number, (page, reason) in enumerate(zip(store.book().pages, ("finished", "queued", "refused")), 1)]
        donation = SimpleNamespace(page_done=lambda *_: False, page_reopened=lambda *_: None,
                                   send_waiting=lambda *_: 0, forget=lambda: None, finished_pages=lambda _: [],
                                   queue_finished=lambda *_: 0, pending_pages=lambda _: waiting, unsent=lambda *_: 2, book_removed=lambda _: None,
                                   status=lambda: {"sent": 3, "waiting": 1, "last_sent": "2026-12-17T19:24:34+00:00"})
        fixture = parts(donation=donation)
        if store.folder == self._large_book:
            fixture.reading = SimpleNamespace(local_readers=lambda: [])
            fixture.services = SimpleNamespace(service_readers=lambda: [])
        return Session(store, Settings(consent="no"), notify, fixture)

    def extend_fixture(self, pages: int) -> None:
        store = self._session.store
        self._stop()
        ids = store.book().pages
        model, draft = store.page(ids[-1]), store.text(ids[-1])
        for number in range(len(ids) + 1, pages + 1):
            page_id = f"p{number:04}"
            store.save_page(replace(model, id=page_id))
            store.save_text(replace(draft, page=page_id))
            ids.append(page_id)
        store.change_book(pages=ids)
        self._large_book = store.folder

    def new_book(self, source: str = "files") -> dict:
        with self._lock:
            store = intake.create_book(SCANS, self._settings.library_folder, "ספר לדוגמה")
            store.change_book(families=["heocr", "gemini", "claude"])
            self._open(store)
            wait_for(lambda: all_read(self._session, 4))
            return self._session.book_view()

    def key(self, service: str, action: str, value: str | None = None) -> dict:
        return {"stored": False}

    def export_word(self) -> dict:
        with self._lock:
            target = self._settings.library_folder / "preview.docx"
            return {**self._session.export(target, preserve_lines=True), "path": target.name}

    def open_credit_link(self, index: int) -> None:
        """The localhost preview never opens an external browser."""

    def reveal_export(self) -> None:
        """The localhost preview never starts a file manager."""

    def new_version(self) -> dict | None:
        """The preview never asks GitHub: after a yes it shows an invented newer version."""
        return {"version": "9.9.9", "url": "https://heocr.org/proofreader.html"} if self._settings.updates == "yes" else None

    def open_updates(self, what: str) -> None:
        """The localhost preview never opens an external browser."""

    def _pick_reference(self) -> Path:
        """The invented book's own text, with one word changed, stands in for a reference edition."""
        target = self._settings.library_folder / "reference.txt"
        text = (Path(__file__).resolve().parents[1] / "tests" / "madeup" / "pasted-book.txt").read_text("utf-8")
        target.write_text(text.replace("קטנה", "גדולה", 1), "utf-8")
        return target

    def _pick_pasted_word(self) -> Path:
        target = self._settings.library_folder / "preview.docx"
        self.export_word()
        return target


def handler_for(api: Preview, html: str, origin: str):
    class Handler(BaseHTTPRequestHandler):
        def send(self, content: bytes, content_type: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self) -> None:
            if self.path != "/" or self.headers.get("Host") != origin.removeprefix("http://"):
                self.send_error(404)
                return
            self.send(html.encode(), "text/html; charset=utf-8")

        def do_POST(self) -> None:
            if (self.path != "/bridge" or self.headers.get("Origin") != origin
                    or self.headers.get("Content-Type") != "application/json"):
                self.send_error(403)
                return
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4_000_000:
                self.send_error(413)
                return
            try:
                query = json.loads(self.rfile.read(size))
                if query["name"] not in METHODS or not isinstance(query["args"], list):
                    raise ValueError
                result = getattr(api, query["name"])(*query["args"])
            except (KeyError, TypeError, ValueError):
                result = {"error": "bad_change"}
            self.send(json.dumps(result).encode(), "application/json")

        def log_message(self, *_args) -> None:
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--work-dir", type=Path, help="Parent of the temporary fixture book")
    parser.add_argument("--home", action="store_true", help="Start on the opening screen")
    parser.add_argument("--pages", type=int, default=3, help="Pages in the invented book, using already-read repeats after page 3")
    parser.add_argument("--consent", choices=("unasked", "no", "yes"), default="no",
                        help="Starting consent for the preview UI")
    args = parser.parse_args()
    if args.pages < 3:
        parser.error("--pages must be at least 3")
    origin = f"http://127.0.0.1:{args.port}"
    bridge = f"const METHODS = {json.dumps(sorted(METHODS))}; window.previewOpen = {json.dumps(not args.home)};" + BRIDGE
    with TemporaryDirectory(prefix="heocr-window-", dir=args.work_dir) as folder:
        api = Preview(PreviewSettings(library=folder, consent=args.consent))
        try:
            api.new_book()
            if args.pages > 3:
                api.extend_fixture(args.pages)
            with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(api, page_html(bridge), origin)) as server:
                print(origin, flush=True)
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with api._lock:
                api._stop()


if __name__ == "__main__":
    main()
