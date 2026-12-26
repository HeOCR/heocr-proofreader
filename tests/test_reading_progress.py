"""How far each reader is with a page: from heocr, through the workflow, to the bar in the window."""

import json
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from heocr_proofreader import intake, reading
from heocr_proofreader.parts import PageJob, Progress
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import UI
from heocr_proofreader.workflow import Session
from tests.support import SCANS, Canned, canned, parts, wait_for


def step(stage, line=0, lines=None):
    return SimpleNamespace(stage=stage, page=0, pages=1, line=line, lines=lines, step=0)


@pytest.fixture
def heocr_that_tells(monkeypatch):
    """heocr with a page read twice line by line; it stops when told to, as the real one does."""
    import heocr

    class Cancelled(BaseException):
        pass

    asked = []

    def extract(source, *, progress=None, **options):
        asked.append(options)
        for now in (step("open"), step("layout"), step("lines", 0, 40), step("lines", 16, 40), step("lines", 40, 40),
                    step("lines", 0, 40), step("lines", 40, 40), step("finish")):
            if progress is not None and progress(now) is False:
                raise Cancelled
        return SimpleNamespace(pages=[], blocks=[], flags=[], unread=[], options={}, text="")

    monkeypatch.setattr(heocr, "extract", extract)
    monkeypatch.setattr(heocr, "Cancelled", Cancelled, raising=False)
    monkeypatch.setattr(reading.Heocr, "_finish", lambda self, job, doc, model, fallback, cancel: canned("heocr", "p0001l"))
    return asked


def test_a_reader_says_how_far_it_is(tmp_path, heocr_that_tells):
    heard = []
    result = reading.Heocr().read(PageJob("p0001l", tmp_path / "scan.jpg", tell=heard.append), threading.Event())
    assert result.status == "ok"
    assert heard == [Progress("open"), Progress("layout"), Progress("lines", 0, 40), Progress("lines", 16, 40),
                     Progress("lines", 40, 40), Progress("lines", 0, 40, 2), Progress("lines", 40, 40, 2),
                     Progress("finish", round=2), Progress("finish")]


def test_a_cancelled_reading_stops_heocr_at_the_next_step(tmp_path, heocr_that_tells, monkeypatch):
    cancel, stopped, crashed = threading.Event(), threading.Event(), []
    monkeypatch.setattr(threading, "excepthook", crashed.append)

    def tell(now):
        assert not cancel.is_set()  # nothing is told after the cancel
        cancel.set()

    teller = reading._Teller(PageJob("p0001l", tmp_path, tell=tell), cancel)
    assert teller(step("open")) is True
    assert teller(step("layout")) is False
    cancel.clear()
    monkeypatch.setattr(reading.Heocr, "_finish", lambda *args: stopped.set())
    result = reading.Heocr().read(PageJob("p0001l", tmp_path / "scan.jpg", tell=lambda now: cancel.set()), cancel)
    assert (result.status, result.reason) == ("failed", "cancelled")
    assert not stopped.wait(.3) and not crashed


def test_a_heocr_that_does_not_tell_is_asked_as_before(tmp_path, monkeypatch):
    import heocr

    def extract(source, *, tesseract=None, convert=True, repairs=True, ocr_model=None):
        return SimpleNamespace(pages=[], blocks=[], flags=[], unread=[], options={}, text="")

    monkeypatch.setattr(heocr, "extract", extract)
    monkeypatch.delattr(heocr, "Cancelled", raising=False)
    monkeypatch.setattr(reading.Heocr, "_finish", lambda self, job, doc, model, fallback, cancel: canned("heocr", "p0001l"))
    heard = []
    assert reading.Heocr().read(PageJob("p0001l", tmp_path / "scan.jpg", tell=heard.append), threading.Event()).status == "ok"
    assert heard == [Progress("finish")]


class Telling(Canned):
    """Reads a page in steps: the test lets it go on."""

    def __init__(self, *args):
        super().__init__(*args)
        self.told, self.go_on = threading.Event(), threading.Event()

    def read(self, job, cancel):
        job.tell(Progress("lines", 12, 40))
        self.told.set()
        self.go_on.wait(10)
        result = super().read(job, cancel)
        self.job = job
        return result


def test_the_page_shows_each_reader_at_work_and_forgets_it_after(tmp_path):
    events, readers = [], [Telling("heocr-n2", "heocr"), Telling("heocr", "heocr")]
    store = intake.create_book(SCANS, tmp_path / "books", "ספר לדוגמה")
    session = Session(store, Settings(), lambda name, data: events.append((name, data)),
                      parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: readers)))
    try:
        page = store.book().pages[0]
        session.show(page)
        for reader in readers:
            assert reader.told.wait(10)
        now = {"stage": "lines", "line": 12, "lines": 40, "round": 1}
        view = session.page_view(page)
        assert view["progress"] == {"heocr-n2": now, "heocr": now}
        json.dumps(view["progress"])
        assert ("progress", {"page": page, "reader": "heocr", **now}) in events
        readers[0].go_on.set()
        wait_for(lambda: "heocr-n2" not in session.page_view(page)["busy"])
        assert list(session.page_view(page)["progress"]) == ["heocr"]
        readers[0].job.tell(Progress("lines", 39, 40))  # too late: the reader has answered
        assert list(session.page_view(page)["progress"]) == ["heocr"]
    finally:
        for reader in readers:
            reader.go_on.set()
        session.close()


@pytest.mark.skipif(not shutil.which("node"), reason="Node is needed to run the browser’s status selector")
def test_the_bar_counts_only_lines_that_were_read():
    script = """
const assert = require("node:assert/strict");
assert.deepEqual(readerStage({stage: "lines", line: 12, lines: 40, round: 1}), {key: "stageLines", values: {line: 12, lines: 40}, full: .3});
assert.deepEqual(readerStage({stage: "lines", line: 0, lines: 40, round: 2}), {key: "stageLinesAgain", values: {line: 1, lines: 40}, full: 0});
assert.equal(readerStage({stage: "lines", line: 40, lines: 40}).full, 1);
for (const stage of ["open", "layout", "ocr", "tables", "order", "finish"]) {
  assert.equal(readerStage({stage, line: 0, lines: null}).full, null);
  assert.ok(readerStage({stage}).key in words, stage);
}
for (const unknown of [undefined, null, {stage: "something-new"}, {stage: "lines", lines: null}, {stage: "lines", lines: 0}]) {
  assert.deepEqual(readerStage(unknown), {key: "readerBusy", values: {}, full: null});
}
"""
    strings = json.loads((UI / "strings.json").read_text(encoding="utf-8"))["he"]
    subprocess.run([shutil.which("node"), "-"], text=True, encoding="utf-8", check=True, input="\n".join(
        [(UI / "reader-notice.js").read_text(encoding="utf-8"), f"const words = {json.dumps(strings)};", script]))
