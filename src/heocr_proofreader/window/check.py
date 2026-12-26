"""Load the window without showing it, see that the page works, and quit. For tests of the packaged app on a computer where
somebody works: nothing comes to the front, and nothing takes the keyboard.

``HEOCR_PROOFREADER_WINDOW_CHECK=<file>`` runs it (``app.py``), and the file gets ``{"ok", "page", "problem"}``."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

SECONDS = 90
PAGE = """JSON.stringify({title: document.title, language: document.documentElement.lang,
  open: document.getElementById("welcome-open")?.textContent ?? "", books: document.getElementById("books")?.children.length ?? -1,
  titles: [...document.querySelectorAll("#books .library-title")].map(title => title.textContent),
  folder: document.getElementById("no-books-folder")?.textContent ?? "", library: libraryMessage})"""


class _Quiet:
    """The Mac's application object, but it never comes to the front: pywebview calls for that even with a hidden window."""

    def __init__(self, app) -> None:
        self._app = app

    def __getattr__(self, name):
        return getattr(self._app, name)

    def activateIgnoringOtherApps_(self, _flag) -> None:  # noqa: N802 - Cocoa's name
        pass


def stay_behind() -> None:
    if sys.platform != "darwin":
        return
    from webview.platforms import cocoa

    cocoa.BrowserView.app.setActivationPolicy_(2)  # "prohibited": no place in the Dock, and it can't become the active app
    cocoa.BrowserView.app = _Quiet(cocoa.BrowserView.app)


def watch(window, target: Path) -> None:
    """In a thread of its own: wait for the page, write down what it shows, and end the app."""
    if folder := os.environ.get("HEOCR_PROOFREADER_INSTALL_TEST"):
        from . import check_install

        check_install.watch(window, target, Path(folder))
        return

    def look() -> None:
        found, problem, until = {}, "the page did not load", time.monotonic() + SECONDS
        while time.monotonic() < until:
            try:
                if window.events.loaded.wait(1):
                    found = json.loads(window.evaluate_js(PAGE) or "{}")
                    problem = ("the page has no words yet" if not found.get("open") else
                               "the library is still loading" if found.get("library") in ("libraryLoading", "libraryCloud", "librarySlow")
                               else "")
                    if not problem:
                        break
            except Exception as error:  # noqa: BLE001 - reported
                problem = f"{type(error).__name__}: {error}"
            time.sleep(.25)
        target.write_text(json.dumps({"ok": not problem, "page": found, "problem": problem}, ensure_ascii=False, indent=2), "utf-8")
        os._exit(0 if not problem else 1)

    threading.Thread(target=look, daemon=True).start()
