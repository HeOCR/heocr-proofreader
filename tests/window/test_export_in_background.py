"""Saving a long book takes a while. Nothing else in the window waits for it."""

import json
import random
import re
import shutil
import subprocess
import sys
import zipfile
from collections import deque
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from heocr_proofreader.export import _figures
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import SCANS, all_read, parts, wait_for
from window.test_library_cloud import HARNESS, UI


def opened(tmp_path, monkeypatch, target):
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, parts(services=False)))
    api = Api(Settings(library=str(tmp_path / "books")), position_file=tmp_path / "positions.json")
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: str(target) if mode == 30 else tuple(map(str, SCANS)))
    api.new_book()
    session = api._session
    session.read_all()
    wait_for(lambda: all_read(session, 2) and not session._busy)
    return api, session


@pytest.mark.parametrize("how", ["ben-yehuda", "ready", "layout", "text"])
def test_the_book_can_be_corrected_while_it_is_saved(tmp_path, monkeypatch, how):
    api, session = opened(tmp_path, monkeypatch, target := tmp_path / ("book.txt" if how == "text" else "book.docx"))
    page = session.store.book().pages[0]
    api.call("show", page)
    writing, go_on = Event(), Event()
    for name in ("export_docx", "export_text"):
        real = getattr(session.parts.export, name)

        def slow(*args, real=real, **kwargs):
            writing.set()
            assert go_on.wait(20)
            return real(*args, **kwargs)
        monkeypatch.setattr(session.parts.export, name, slow)
    results = []
    save = Thread(target=lambda: results.append(
        api.export_text() if how == "text" else api.export_word(layout=how == "layout", ben_yehuda=how == "ben-yehuda")))
    try:
        save.start()
        assert writing.wait(20)
        token = next(t for t in session.store.text(page).tokens() if t.text == "החמישי")
        before = token.text
        answers = []
        work = Thread(target=lambda: answers.extend([
            api.call("edit", page, {"do": "type", "token": token.id, "text": "אחרי"}), api.call("page_view", page), api.library()]))
        work.start()
        work.join(10)
        assert len(answers) == 3 and "error" not in answers[0], "it waited for the export"
        go_on.set()
        save.join(20)
        result, = results
        assert result["path"] == str(target) and target.is_file()
    finally:
        go_on.set()
        api._stop()
    if how == "text":  # the file has the book as it was when the export began
        written = target.read_text("utf-8")
        assert before in written and "אחרי" not in written


def test_the_window_is_told_how_far_the_file_is_and_a_cancelled_one_is_not_written(tmp_path, monkeypatch):
    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    told = []
    progress = api._export_progress

    def watched(done, cancel_at=None):
        if cancel_at is not None and done >= cancel_at:
            api.cancel_export()
        progress(done)
        told.extend(event["percent"] for event in api.updates() if event["name"] == "export_progress")
    try:
        monkeypatch.setattr(api, "_export_progress", watched)
        assert "error" not in api.export_word(ben_yehuda=True)
        assert told == sorted(told) and len(set(told)) == 2 * len(session.store.book().pages) and told[-1] == 100
        whole = target.read_bytes()
        for cancel_at in (0, .6):  # while the texts are taken, and while the pictures are looked for
            monkeypatch.setattr(api, "_export_progress", lambda done, at=cancel_at: watched(done, at))
            assert api.export_word(ben_yehuda=True) == {"error": "export_cancelled"}
        assert target.read_bytes() == whole  # the older file is as it was
        target.unlink()
        for save in (api.export_word, lambda: api.export_word(layout=True), api.export_text):
            assert save() in ({"error": "export_cancelled"}, {"error": "txt_extension"})
        assert [path.name for path in tmp_path.iterdir() if "book.docx" in path.name] == []  # not even a temporary one
        monkeypatch.setattr(api, "_export_progress", progress)
        assert "error" not in api.export_word()  # the next one is not cancelled
    finally:
        api._stop()


def during(api, monkeypatch, at, act, **how):
    """Do something once the export has gone ``at`` of its way."""
    real, once = api._export_progress, []

    def step(done):
        if done >= at and not once:
            once.append(1)
            act()
        real(done)
    monkeypatch.setattr(api, "_export_progress", step)
    return api.export_word(**how)


@pytest.mark.parametrize("at", [.1, .4, .7, 1])
@pytest.mark.parametrize("what", ["removed", "cut"])
def test_an_older_file_stays_when_the_book_is_removed_or_cut_meanwhile(tmp_path, monkeypatch, at, what):
    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    target.write_bytes(b"older")
    page = session.store.page("p0002")
    try:
        saved = during(api, monkeypatch, at, lambda: api.delete_books([session.store.folder.name]) if what == "removed"
                       else session.set_split(page.source_index, .5), ben_yehuda=True)
        assert saved == {"error": "unreadable" if what == "removed" else "bad_change"}
        assert target.read_bytes() == b"older" and api._last_export is None
    finally:
        api._stop()


def test_a_choice_made_meanwhile_is_on_no_page_of_the_file(tmp_path, monkeypatch):
    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    try:
        first = next(t for t in session.store.text("p0001r").tokens() if t.text and t.mark and len(t.choices) > 1 and t.by != "user")
        text = session.store.text("p0002")
        again = next(t for line in text.lines if line.kind in ("text", "verse") for t in line.tokens if t.text and not t.mark)
        again.text, again.choices, again.mark, again.why = first.text, deepcopy(first.choices), first.mark, first.why
        other = next(t for line in text.lines if line.kind in ("text", "verse") for t in line.tokens if t.text and t.id != again.id)
        session.store.save_text(text)

        def edits():
            session.edit("p0001r", {"do": "choose", "token": first.id, "choice": 1})
            session.edit("p0002", {"do": "type", "token": other.id, "text": "אחרכך"})  # a page that was not taken yet
        assert "error" not in during(api, monkeypatch, .2, edits)
        with zipfile.ZipFile(target) as archive:
            written = re.sub("<[^>]+>", "", archive.read("word/document.xml").decode("utf-8"))
        assert first.text in written and first.choices[1].text not in written and "אחרכך" not in written
        assert not session._exports
        assert "error" not in api.export_word()
        with zipfile.ZipFile(target) as archive:
            written = re.sub("<[^>]+>", "", archive.read("word/document.xml").decode("utf-8"))
        assert first.choices[1].text in written and "אחרכך" in written
    finally:
        api._stop()


def test_a_page_cut_while_a_file_takes_its_pages_can_still_be_read_and_changed(tmp_path, monkeypatch):
    api, session = opened(tmp_path, monkeypatch, tmp_path / "book.docx")
    try:
        text, page = session.store.text("p0002"), session.store.page("p0002")

        def turned():
            assert session.set_split(page.source_index, None, 90) == ["p0002"]
            session._save_with_undo_revision(replace(text, revision=0))  # what comes for the page after it was turned
        assert during(api, monkeypatch, .3, turned) == {"error": "bad_change"}
        assert session.store.text("p0002").lines
    finally:
        api._stop()


@pytest.mark.parametrize("setting", ["typed", "ben-yehuda"])
def test_the_corrected_typed_file_is_saved_while_other_buttons_work_and_can_be_cancelled(tmp_path, monkeypatch, setting):
    from heocr_proofreader import typed_word
    from typed_fixture import typed_file

    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    typed = typed_word.read(typed_file())
    api._settings.review_file = setting
    progress, told = api._export_progress, []
    try:
        session.import_transcription(typed.text, typed=typed, typed_file=typed_file())
        page = session.store.book().pages[1]

        def watched(done):
            told.append(done)
            answer = []
            button = Thread(target=lambda: answer.append(api.call("page_view", page)))
            button.start()
            button.join(10)
            assert answer, "a button waited for the file"
            progress(done)
        monkeypatch.setattr(api, "_export_progress", watched)
        saved = api.export_typed()
        assert "error" not in saved, saved
        assert told == sorted(told) and len(told) >= len(session.store.book().pages) and told[-1] == 1
        files = {path: path.read_bytes() for path in (target, Path(saved["changes"]))}
        monkeypatch.setattr(api, "_export_progress", lambda done: (done > .6 and api.cancel_export(), progress(done)))
        assert api.export_typed() == {"error": "export_cancelled"}
        assert {path: path.read_bytes() for path in files} == files  # both older files are as they were
        assert len(list(tmp_path.glob("*book*.docx"))) == len(files)
    finally:
        api._stop()


@pytest.mark.parametrize("rebuilt", [True, False])
def test_the_new_file_and_its_list_say_the_same_when_a_word_changes_while_they_are_saved(tmp_path, monkeypatch, rebuilt):
    from heocr_proofreader import typed_word
    from typed_fixture import typed_file

    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    typed = typed_word.read(typed_file())
    try:
        session.import_transcription(typed.text, typed=typed, typed_file=typed_file())
        page = session.store.book().pages[0]
        session.show(page)
        token = next(t for t in session.store.text(page).tokens() if t.text == "ירוק")
        compared = session.review_changes

        def edited_first(*args):
            session.edit(page, {"do": "type", "token": token.id, "text": "אדום"})
            return compared(*args)
        monkeypatch.setattr(session, "review_changes", edited_first)
        session.export_typed(target, changes := tmp_path / "list.txt", "text", rebuilt=rebuilt)
        assert "אדום" not in typed_word.read(target.read_bytes()).text and "אדום" not in changes.read_text("utf-8")
    finally:
        api._stop()


@pytest.mark.parametrize("at", [.3, 1])
@pytest.mark.parametrize("setting", ["typed", "ben-yehuda"])
def test_another_typed_text_laid_while_the_file_is_saved_ends_it(tmp_path, monkeypatch, at, setting):
    from heocr_proofreader import typed_word
    from typed_fixture import typed_file

    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    typed = typed_word.read(typed_file())
    api._settings.review_file = setting
    session.import_transcription(typed.text, typed=typed, typed_file=typed_file())
    monkeypatch.setattr(api, "export_word", api.export_typed)
    try:
        saved = during(api, monkeypatch, at, lambda: session.import_transcription(typed.text.replace("ירוק", "אדום")))
        if setting == "ben-yehuda" and at == 1:  # only the pictures were left: file and list were compared with the first text
            assert saved["rows"] == 0
        else:
            assert saved == {"error": "bad_change"} and not target.exists() and not list(tmp_path.glob("book*.docx"))
    finally:
        api._stop()


@pytest.mark.parametrize("at", [.3, 1])
@pytest.mark.parametrize("what", ["removed", "cut"])
@pytest.mark.parametrize("setting", ["typed", "ben-yehuda"])
def test_the_older_typed_file_and_list_stay_when_the_book_is_removed_or_cut_meanwhile(tmp_path, monkeypatch, at, what, setting):
    from heocr_proofreader import typed_word
    from typed_fixture import typed_file

    api, session = opened(tmp_path, monkeypatch, target := tmp_path / "book.docx")
    typed = typed_word.read(typed_file())
    api._settings.review_file = setting
    session.import_transcription(typed.text, typed=typed, typed_file=typed_file())
    changes = Path(api.export_typed()["changes"])
    before = target.read_bytes(), changes.read_bytes()
    source = session.store.page("p0002").source_index
    if what == "cut":  # only a page that nobody worked on can be cut
        text = session.store.text("p0002")
        for token in text.tokens():
            token.by = "draft"
        text.shaped = False
        session.store.save_text(text)
    monkeypatch.setattr(api, "export_word", api.export_typed)
    try:
        saved = during(api, monkeypatch, at, lambda: api.delete_books([session.store.folder.name]) if what == "removed"
                       else session.set_split(source, .5))
        assert "error" in saved, saved
        assert (target.read_bytes(), changes.read_bytes()) == before
    finally:
        api._stop()


def one_by_one(marked):
    """The areas found pixel by pixel, as the export did at first."""
    height, width = marked.shape
    seen, found = set(), []
    for y in range(height):
        for x in range(width):
            if not marked[y, x] or (y, x) in seen:
                continue
            seen.add((y, x))
            queue, left, top, right, bottom = deque([(y, x)]), x, y, x, y
            while queue:
                cy, cx = queue.popleft()
                left, right, top, bottom = min(left, cx), max(right, cx), min(top, cy), max(bottom, cy)
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < height and 0 <= nx < width and marked[ny, nx] and (ny, nx) not in seen:
                        seen.add((ny, nx))
                        queue.append((ny, nx))
            found.append((left, top, right, bottom))
    return found


def test_the_picture_search_finds_the_same_areas_as_pixel_by_pixel():
    import numpy as np

    chance = random.Random(3)
    assert _figures._areas(np.zeros((5, 7), dtype=bool)) == []
    assert _figures._areas(np.ones((5, 7), dtype=bool)) == [(0, 0, 6, 4)]
    for _ in range(300):
        shape = chance.randint(1, 24), chance.randint(1, 24)
        marked = np.random.default_rng(chance.randrange(10 ** 6)).random(shape) < chance.choice([.2, .4, .5, .6, .7, .9])
        assert _figures._areas(marked) == one_by_one(marked)


def test_the_ink_grows_as_with_the_filter_it_replaced():
    import numpy as np
    from PIL import Image, ImageFilter

    chance = np.random.default_rng(5)
    for height, width in [(1, 1), (2, 9), (9, 2), (12, 30), (40, 40), (60, 25)] * 5:
        ink = chance.random((height, width)) < .02
        ink[0, 0] = ink[-1, -1] = True
        with Image.fromarray((ink * 255).astype("uint8")).filter(ImageFilter.MaxFilter(9)) as grown:
            assert np.array_equal(_figures._grown(ink), np.asarray(grown) > 0)


TEST = r"""
    async ({state, poll}) => {
  await tick(50);
  state.book = {id: "b1", pages: [{}, {}], reading_all: true};
  element("#export-kind").value = "by";
  element("#export-first").valueAsNumber = 1; element("#export-last").valueAsNumber = 2;
  element("#export-dialog").open = true;
  let finish;
  answers.export_word = () => new Promise(done => { finish = done; });
  const said = id => element(id).children.at(-1)?.textContent;
  element("#save-export").onclick(); await tick(5);
  assert.equal(state.busy, false, "every button waits for the file");
  assert.equal(element("#save-export").disabled, true);
  assert.equal(said("#export-result"), STRINGS.he.exportSaving);
  const asked = calls.filter(name => name === "export_word").length;
  element("#save-export").onclick(); await tick(5);
  assert.equal(calls.filter(name => name === "export_word").length, asked, "one file at a time");
  assert.equal(element("#export-running").hidden, false);
  answers.updates = () => [{name: "export_progress", percent: 43}];
  await poll(); await tick(5);
  assert.equal(element("#export-progress").value, 43);
  element("#cancel-export").onclick(); await tick(5);
  assert.ok(calls.includes("cancel_export"));
  assert.equal(element("#cancel-export").disabled, true);
  element("#export-dialog").open = false;  // closed meanwhile
  finish({undone: [], strong: 0, path: "/x/book.docx"}); await tick(5);
  assert.ok(said("#status").includes("/x/book.docx"));
  assert.equal(element("#save-export").disabled, false);
  assert.equal(element("#export-running").hidden, true);
  // No place chosen: nothing is said to be saved.
  element("#export-dialog").open = true;
  element("#save-export").onclick(); await tick(5);
  finish(null); await tick(5);
  assert.equal(element("#export-result").textContent, "");
  assert.equal(element("#save-export").disabled, false);
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_the_page_goes_on_working_while_a_file_is_saved():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    assert page.count("test({state})") == 1
    page = page.replace("test({state})", "test({state, poll})")
    harness = (page + TEST).replace("STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("how", ["word", "typed"])
def test_what_stands_at_the_place_of_a_picture_is_as_chosen(tmp_path, monkeypatch, how):
    from heocr_proofreader import typed_word
    from typed_fixture import typed_file

    api, session = opened(tmp_path, monkeypatch, tmp_path / "book.docx")
    asked, real = [], session.parts.export.export_docx

    def noted(*args, **options):
        asked.append(options["pictures"])
        return real(*args, **options)

    monkeypatch.setattr(session.parts.export, "export_docx", noted)
    if how == "typed":
        typed = typed_word.read(typed_file())
        api._settings.review_file = "ben-yehuda"
        session.import_transcription(typed.text, typed=typed, typed_file=typed_file())
    save = api.export_typed if how == "typed" else lambda: api.export_word(ben_yehuda=True)
    try:
        assert "error" not in save()
        for choice in ("picture", "none"):
            assert api.preference("by_pictures", choice)["by_pictures"] == choice
            assert "error" not in save()
        assert api.preference("by_pictures", "both") == {"error": "bad_change"}
        assert asked == ["mark", "picture", "none"]
    finally:
        api._stop()


def test_a_part_of_the_book_knows_the_page_numbers_beside_it(tmp_path, monkeypatch):
    """The mark at a picture has the page of the book, which can follow from the numbers before and after it."""
    from heocr_proofreader.workflow import _ReviewExport

    api, session = opened(tmp_path, monkeypatch, tmp_path / "book.docx")
    try:
        pages = session.store.book().pages
        part = _ReviewExport(session, (2, 2), pictures=True)
        assert part.book().pages == pages[1:2] and part.all_pages == pages
        assert part.any_text(pages[0]).lines
    finally:
        api._stop()


@pytest.fixture
def held(tmp_path, monkeypatch):
    """A window whose typed text is being marked anew, and stops at the first page until it is let go."""
    from heocr_proofreader import typed_word
    from typed_fixture import typed_file

    api, session = opened(tmp_path, monkeypatch, tmp_path / "book.docx")
    typed = typed_word.read(typed_file())
    session.import_transcription(typed.text, typed=typed, typed_file=typed_file())
    go, notify = Event(), session._notify
    monkeypatch.setattr(session, "_notify", lambda name, data: (name == "laying" and go.wait(20), notify(name, data)))
    session.remark_soon()
    wait_for(lambda: session._to_lay)
    answers = []
    saving = Thread(target=lambda: answers.append(api.export_typed()))
    saving.start()
    wait_for(api._exporting.locked)
    try:
        yield SimpleNamespace(api=api, session=session, go=go, saving=saving, answers=answers, target=tmp_path / "book.docx")
    finally:
        go.set()
        saving.join(20)
        api._stop()


def test_a_file_asked_for_while_the_typed_text_is_marked_anew_is_saved_after_it(held):
    held.saving.join(.3)
    assert held.saving.is_alive() and not held.target.exists()
    held.go.set()
    held.saving.join(20)
    assert held.answers[0]["path"] == str(held.target) and held.target.exists() and not held.session._to_lay


def test_such_a_file_can_be_cancelled_before_it_is_begun(held):
    held.saving.join(.3)
    held.api.cancel_export()
    held.saving.join(20)
    assert held.answers == [{"error": "export_cancelled"}] and not held.target.exists()


def test_nobody_waits_for_pages_that_are_not_being_laid(tmp_path, monkeypatch):
    api, session = opened(tmp_path, monkeypatch, tmp_path / "book.docx")
    try:
        session._to_lay = {session.store.book().pages[0]: False}
        assert api.export_text() == {"error": "txt_extension"}
        assert api.export_word() == {"error": "laying"} and not (tmp_path / "book.docx").exists()
    finally:
        session._to_lay = {}
        api._stop()
