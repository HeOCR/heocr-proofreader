"""Part E: proofread pages of public-domain books, with consent. A FIRST VERSION by the architect: pages wait in a folder, nothing is sent.
Part E replaces this package."""

from __future__ import annotations

import json
import shutil
import threading

from heocr_proofreader.model import dump
from heocr_proofreader.settings import Settings, app_folder
from heocr_proofreader.store import Store


def _folder():
    return app_folder() / "donation"


def page_done(store: Store, page: str, settings: Settings) -> bool:
    book = store.book()
    if settings.consent != "yes" or book.public_domain != "yes":
        return False
    folder = _folder() / f"{book.id}-{page}"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(store.scan(page), folder / "scan.jpg")
    readings = {name: dump(r) for name, r in store.readings(page).items() if r.status == "ok"}
    (folder / "page.json").write_text(json.dumps({"title": book.title, "scan_from": book.scan_from, "page": page, "text": dump(store.text(page)),
                                                  "readings": readings}, ensure_ascii=False), "utf-8")
    return True


def send_waiting(settings: Settings, cancel: threading.Event) -> int:
    if settings.consent != "yes" and _folder().is_dir():
        shutil.rmtree(_folder())
    return 0


def forget() -> None:
    shutil.rmtree(_folder(), ignore_errors=True)


def waiting() -> int:
    return len(list(_folder().glob("*/page.json")))
