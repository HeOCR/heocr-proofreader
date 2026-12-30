"""Text typed in the editor and not saved yet is never dropped in silence: the window's own script, on a stand-in page."""

import json
import shutil
import subprocess

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from window.test_library_cloud import HARNESS, UI

TEST = r"""
    async ({state, poll}) => {
  await tick(50);
  const input = element("#editor-input"), said = () => element("#status").children.at(-1)?.textContent;
  // A control as the guard sees it: its id, and whether it stands in the editor.
  const control = (id, inside = false) => {
    const listed = list => list.split(", ").includes("#" + id);
    return {id, inside, matches: selector => selector.startsWith(":not(") ? !listed(selector.slice(5, -1)) : listed(selector)};
  };
  element("#editor").contains = node => Boolean(node.inside);
  const click = where => {
    let stopped = false;
    const event = {target: {closest: () => where}, preventDefault() {}, stopPropagation() { stopped = true; }};
    for (const listener of listeners.click) listener(event);
    return stopped;
  };
  const start = typed => {
    state.editor = {mode: "word", id: "t1", text: "הים"};
    input.value = typed;
    element("#status").replaceChildren();
  };
  for (const [id, inside] of [["next-page"], ["library"], ["export"], ["settings"], ["a-word"], ["undo"], ["edit-line", true],
                              ["word-note", true], ["split-line", true], ["editor-next", true]]) {
    start("הימה");
    assert.equal(click(control(id, inside)), true, `${id} was let through and the typed text would be lost`);
    assert.equal(said(), STRINGS.he.unsavedEdit);
    assert.equal(input.value, "הימה");
    start("הים");  // nothing typed: every button works
    assert.equal(click(control(id, inside)), false, `${id} was held with nothing typed`);
  }
  for (const [id, inside] of [["zoom-in"], ["text-larger"], ["done"], ["editor-save", true], ["close-editor", true], ["remove-word", true]]) {
    start("הימה");
    assert.equal(click(control(id, inside)), false, `${id} was held`);
  }
  // Closing the window: the app is told while text is not saved, and says so when it refused to close.
  const told = [];
  let refused = false;
  answers.unsaved = on => { told.push(on); return null; };
  answers.updates = () => refused ? [{name: "close_refused"}] : [];
  const round = async () => { await poll(); await tick(5); };
  start("הים"); await round();
  told.length = 0;
  start("הימה"); await round(); await round();
  assert.deepEqual(told, [true]);
  refused = true; await round();
  assert.equal(said(), STRINGS.he.closeUnsaved);
  assert.equal(input.value, "הימה");
  refused = false;
  start("הים"); await round();
  assert.deepEqual(told, [true, false]);
  refused = true; await round();  // closed while the text was being saved: the window says it can be closed now
  assert.equal(said(), STRINGS.he.closeNow);
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_no_button_leaves_the_editor_while_typed_text_is_not_saved():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("reader-notice.js", "band.js", "pictures.js", "differences.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    stub = "  addEventListener() {}, removeEventListener() {},\n"
    assert page.count(stub) == 1
    page = page.replace(stub, "  addEventListener: (name, listener) => (listeners[name] ??= []).push(listener), removeEventListener() {},\n")
    assert page.count("test({state})") == 1
    page = page.replace("test({state})", "test({state, poll})")
    harness = ("const listeners = {click: []};\n" + page + TEST).replace(
        "STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_closing_the_window_is_refused_once_while_typed_text_is_not_saved(tmp_path):
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    api.unsaved(True)
    assert api._begin_close() is False and not api._closing.is_set()
    assert api.updates() == [{"name": "close_refused"}]
    api.unsaved(False)  # saved, or cancelled
    api.unsaved(True)  # and another word typed: told of again
    assert api._begin_close() is False
    assert api._begin_close() is True and api._closing.is_set()  # asked twice: a page that hangs can't hold the window


def test_the_window_closes_at_once_when_nothing_is_typed(tmp_path):
    api = Api(Settings(library=str(tmp_path)), position_file=tmp_path / "positions.json")
    api.unsaved(True)
    api.unsaved(False)
    assert api._begin_close() is True and api.updates() == []
