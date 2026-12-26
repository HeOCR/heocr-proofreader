"""The packaged app's test never opens the library or the settings of the person whose computer it runs on."""
import json
import os
import runpy
import sys
from pathlib import Path

import pytest

from heocr_proofreader.intake import create_book
from support import SCANS

ROOT = Path(__file__).resolve().parents[1]
smoke_app = runpy.run_path(str(ROOT / "scripts" / "smoke_app.py"))

# Stands in for the packaged app: its own settings and its own list of books, and a note of every file it opens there.
APP = """
import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace

theirs, seen = [os.path.normcase(p) for p in json.loads(os.environ["THEIRS"])], Path(os.environ["SEEN"])
opened = []

def note(event, args):
    if event in ("open", "os.listdir", "os.scandir", "os.mkdir", "os.rename", "os.remove") and args and isinstance(args[0], (str, os.PathLike)):
        if any(os.path.normcase(os.fspath(args[0])).startswith(folder) for folder in theirs):
            opened.append([event, os.fspath(args[0])])

sys.addaudithook(note)
sys.modules["webview"] = SimpleNamespace(FileDialog=SimpleNamespace(OPEN=1, FOLDER=2))
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api

settings = Settings.read()
api = Api(settings)
until = time.monotonic() + 20
while isinstance(found := api.library(), dict) and found.get("loading") and time.monotonic() < until:
    time.sleep(.05)
books = found["books"] if isinstance(found, dict) else found
with seen.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"opened": opened, "library": str(settings.library_folder), "books": len(books)}) + "\\n")
if folder := os.environ.get("HEOCR_PROOFREADER_SMOKE"):
    Path(folder, "smoke-report.json").write_text('{"ok": true}', "utf-8")
else:
    page = {"books": len(books), "titles": [book.get("title") for book in books]}
    Path(os.environ["HEOCR_PROOFREADER_WINDOW_CHECK"]).write_text(json.dumps({"ok": True, "page": page, "problem": ""}), "utf-8")
os._exit(0)
"""


@pytest.fixture
def computer(tmp_path, monkeypatch):
    """A person's computer, with a book in the usual folder."""
    person, work = tmp_path / "person", tmp_path / "work"
    library = person / "Documents" / "HeOCR Proofreader"
    library.mkdir(parents=True)
    work.mkdir()
    create_book(SCANS, library, "ספר פרטי")
    app = tmp_path / "app.py"
    app.write_text(APP, "utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(person))
    monkeypatch.setenv("LOCALAPPDATA", str(person / "AppData" / "Local"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("HEOCR_PROOFREADER_HOME", raising=False)
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    monkeypatch.setenv("PYTHONUTF8", "1")
    monkeypatch.setenv("THEIRS", json.dumps([str(person)]))
    monkeypatch.setenv("SEEN", str(tmp_path / "seen.jsonl"))
    return person, work, [sys.executable, str(app)], tmp_path / "seen.jsonl"


def runs(seen):
    return [json.loads(line) for line in seen.read_text("utf-8").splitlines()]


def test_neither_run_opens_anything_of_the_person(computer, capsys):
    person, work, argv, seen = computer
    before = {p: p.stat().st_mtime_ns for p in person.rglob("*")}
    assert smoke_app["check"](argv, "a/test", work) == 0, capsys.readouterr()
    assert [run["opened"] for run in runs(seen)] == [[], []]
    assert all(Path(run["library"]).is_relative_to(work) and run["books"] == 0 for run in runs(seen))
    assert {p: p.stat().st_mtime_ns for p in person.rglob("*")} == before


def test_a_window_with_books_fails_and_their_titles_are_not_printed(computer, capsys, monkeypatch):
    """Should the app ever stop heeding these settings: the stand-in app does open the person's library here."""
    _, work, argv, seen = computer
    monkeypatch.setitem(smoke_app["window_works"].__globals__, "private", lambda _work: dict(os.environ))
    assert not smoke_app["window_works"](argv, work)
    [run] = runs(seen)
    assert run["opened"] and run["books"] == 1
    out = capsys.readouterr().out
    assert "lists 1 books" in out and "ספר פרטי" not in out
