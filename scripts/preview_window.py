"""Open the desktop UI in a local browser with the invented book and canned readers."""

from __future__ import annotations

import argparse
import json
import sys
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
           "preferences", "preference", "export_word", "paste_word", "remember"}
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

    def _make_session(self, store: Store, notify: Notify) -> Session:
        donation = SimpleNamespace(page_done=lambda *_: False, send_waiting=lambda *_: 0, forget=lambda: None)
        return Session(store, Settings(consent="no"), notify, parts(donation=donation))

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
            return self._session.export(self._settings.library_folder / "preview.docx")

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
    parser.add_argument("--consent", choices=("unasked", "no", "yes"), default="no",
                        help="Starting consent for the preview UI")
    args = parser.parse_args()
    origin = f"http://127.0.0.1:{args.port}"
    bridge = f"const METHODS = {json.dumps(sorted(METHODS))}; window.previewOpen = {json.dumps(not args.home)};" + BRIDGE
    with TemporaryDirectory(prefix="heocr-window-", dir=args.work_dir) as folder:
        api = Preview(PreviewSettings(library=folder, consent=args.consent))
        try:
            api.new_book()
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
