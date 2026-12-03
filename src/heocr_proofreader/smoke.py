"""The packaged app's own test, without a window: the made-up book, read by the heocr inside the app, proofread and saved as Word.

scripts/smoke_app.py copies tests/madeup to a folder, starts the app with HEOCR_PROOFREADER_SMOKE set to it, and reads
smoke-report.json. It fails when a page has no text, when the text is far from what is printed, or when the Word file lacks it."""

from __future__ import annotations

import difflib
import json
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

from heocr_proofreader import intake
from heocr_proofreader.model import Line, load
from heocr_proofreader.settings import Settings
from heocr_proofreader.workflow import Session

LIKE = 0.8  # of the printed text's characters; readers are measured elsewhere, this only says that they work in the package
SECONDS = 600


def bare(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def run(folder: str) -> int:
    folder = Path(folder)
    report: dict = {"ok": False, "pages": {}, "problems": []}
    try:
        truth = {p: load(list[Line], lines) for p, lines in json.loads((folder / "truth.json").read_text("utf-8")).items()}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            store = intake.create_book(sorted((folder / "scans").iterdir()), Path(temporary) / "ספרים", "ספר לדוגמה")
            session = Session(store, Settings())
            try:
                report["readers"] = [{"id": r["id"], "ready": r["ready"]} for r in session.book_view()["readers"]]
                session.read_all()
                until = time.monotonic() + SECONDS
                while time.monotonic() < until and any(store.page(p).state in ("new", "reading") and not store.readings(p) for p in store.book().pages):
                    time.sleep(0.2)
                for page in store.book().pages:
                    text = store.text(page)
                    printed = bare(" ".join(line.text for line in truth.get(page, [])))
                    like = difflib.SequenceMatcher(None, printed, bare(text.text) if text else "", autojunk=False).ratio()
                    report["pages"][page] = {"like": round(like, 3), "places": sum(t.box is not None for t in text.tokens()) if text else 0,
                                             "readings": {n: [r.status, r.reason, r.seconds] for n, r in store.readings(page).items()}}
                    if like < LIKE:
                        report["problems"].append(f"{page}: {like:.2f} of the printed text")
                    else:
                        session.done(page)
                target = Path(temporary) / "book.docx"
                session.export(target)
                with zipfile.ZipFile(target) as z:
                    if "הספינה" not in z.read("word/document.xml").decode("utf-8"):
                        report["problems"].append("the Word file lacks the text")
            finally:
                session.close()
        report["ok"] = not report["problems"]
    except Exception:  # noqa: BLE001 - the report has to be written
        report["problems"].append(traceback.format_exc())
    (folder / "smoke-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return 0 if report["ok"] else 1
