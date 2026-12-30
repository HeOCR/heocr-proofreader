"""Work over the whole book leaves the window's other buttons free: replacing in the book, and a text for comparison."""

import json
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from support import SCANS, all_read, wait_for
from support import parts as fake_parts
from window.test_library_cloud import HARNESS, UI


@pytest.fixture
def api(tmp_path, monkeypatch):
    from heocr_proofreader.workflow import Session

    monkeypatch.setitem(__import__("sys").modules, "webview",
                        SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    monkeypatch.setattr("heocr_proofreader.window.Session",
                        lambda store, settings, notify: Session(store, settings, notify, fake_parts(services=False)))
    api = Api(Settings(library=str(tmp_path / "books")), position_file=tmp_path / "positions.json")
    api._window = SimpleNamespace(create_file_dialog=lambda *_args, **_kwargs: tuple(map(str, SCANS)))
    api.new_book()
    api._session.read_all()
    wait_for(lambda: all_read(api._session, 2) and not api._session._busy)
    yield api
    api._stop()


def held_at(monkeypatch, owner, name, api, work):
    """Stop ``work`` inside ``owner.name`` and press another button; returns what the work gave and what the button gave."""
    inside, go_on, real, given = threading.Event(), threading.Event(), getattr(owner, name), {}

    def slow(*args, **kwargs):
        inside.set()
        assert go_on.wait(20)
        return real(*args, **kwargs)
    monkeypatch.setattr(owner, name, slow)
    worker = threading.Thread(target=lambda: given.update(work=work()))
    worker.start()
    assert inside.wait(20)
    button = threading.Thread(target=lambda: given.update(button=api.call("page_view", api._session.store.book().pages[1])))
    button.start()
    button.join(5)
    answered = "button" in given
    go_on.set()
    worker.join(20)
    button.join(20)
    assert answered, "another button waited for the whole work"
    return given["work"]


def test_a_button_answers_while_a_comparison_text_is_matched(api, monkeypatch, tmp_path):
    file = tmp_path / "reference.txt"
    pages = api._session.store.book().pages
    file.write_text("\n\n".join(api._session.store.text(page).text for page in pages), encoding="utf-8")
    api._window = SimpleNamespace(create_file_dialog=lambda *_args, **_kwargs: (str(file),))
    report = held_at(monkeypatch, api._session.parts.deciding, "split_pasted", api, api.import_reference)
    assert report["pages"] == pages and api._session.store.reference(pages[0])


def test_a_button_answers_between_the_pages_of_a_replacement_and_each_page_can_be_undone(api, monkeypatch):
    pages = api._session.store.book().pages
    count = lambda page, word: sum(word in token.text for token in api._session.store.text(page).tokens())
    before = {page: count(page, "הנמל") for page in pages}
    assert sum(map(bool, before.values())) > 1
    result = held_at(monkeypatch, api._closing, "wait", api, lambda: api.call("replace_words", "הנמל", "החוף", None))
    assert result["pages"] == [page for page in pages if before[page]] and result["count"] == sum(before.values())
    assert not any(count(page, "הנמל") for page in pages)
    for page in result["pages"]:
        api.call("edit", page, {"do": "undo"})
        assert count(page, "הנמל") == before[page]


def test_a_line_left_open_during_a_replacement_does_not_put_the_old_word_back(api):
    page = next(p for p in api._session.store.book().pages if "הנמל" in api._session.store.text(p).text)
    line = next(line for line in api.call("page_view", page)["text"]["lines"] if any("הנמל" in t["text"] for t in line["tokens"]))
    shown = lambda: " ".join(t["text"] for row in api.call("page_view", page)["text"]["lines"] if row["id"] == line["id"]
                             for t in row["tokens"] if t["text"])
    was = shown()
    api.call("replace_words", "הנמל", "החוף", None)
    now, typed = shown(), was + " מאד"
    assert now != was
    assert api.call("edit", page, {"do": "line", "line": line["id"], "text": typed, "was": was}) == {"error": "line_changed"}
    assert shown() == now
    api.call("edit", page, {"do": "line", "line": line["id"], "text": now + " מאד", "was": now})  # compared, and saved again
    assert shown() == now + " מאד"
    log = (api._session.store.page_folder(page) / "log.jsonl").read_text("utf-8")
    assert '"was"' not in log


def test_a_replacement_waits_for_a_typed_text_that_is_being_laid(api):
    api._session._to_lay = {api._session.store.book().pages[0]: True}
    assert api.call("replace_words", "הנמל", "החוף", None) == {"error": "laying"}
    api._session._to_lay = {}


TEST = r"""
    async ({state, act}) => {
  await tick(50);
  let finish = {};
  answers.call = name => name === "replace_words" ? new Promise(done => finish.replace = () => done({pages: ["p1"], count: 3})) : null;
  answers.import_reference = () => new Promise(done => finish.compare = () => done(null));
  state.book = {id: "b", pages: [{id: "p1"}]};
  state.page = "p1";
  state.view = null;
  let pressed = 0;
  const other = () => act(async () => { pressed += 1; });
  element("#find-text").value = "הנמל";
  element("#find-replacement").value = "החוף";
  const replaced = element("#replace-all").onclick();
  await tick(5);
  assert.equal(element("#replace-all").disabled, true);
  await other();
  assert.equal(pressed, 1, "another button was held while words were replaced");
  element("#find-text").value = "";
  finish.replace();
  await replaced;
  assert.equal(state.refresh, true);
  assert.match(element("#find-report").textContent, /3/);
  const compared = element("#reference-file").onclick();
  await tick(5);
  assert.equal(element("#reference-file").disabled, true);
  await other();
  assert.equal(pressed, 2, "another button was held while the text was compared");
  finish.compare();
  await compared;
  assert.equal(element("#reference-file").disabled, false);
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_the_page_lets_other_buttons_work_meanwhile():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    assert page.count("test({state})") == 1
    harness = (page.replace("test({state})", "test({state, act})") + TEST).replace(
        "STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
