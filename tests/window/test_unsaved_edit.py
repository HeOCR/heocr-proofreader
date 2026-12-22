"""Text typed in the editor and not saved yet is never dropped in silence: the window's own script, on a stand-in page."""

import json
import shutil
import subprocess

import pytest

from window.test_library_cloud import HARNESS, UI

TEST = r"""
    async ({state}) => {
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
}).then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_no_button_leaves_the_editor_while_typed_text_is_not_saved():
    script = "\n".join((UI / name).read_text(encoding="utf-8") for name in ("reader-notice.js", "band.js", "proofreader.js", "credits.js"))
    page = HARNESS[:HARNESS.index("    async ({state}) => {")]
    stub = "  addEventListener() {}, removeEventListener() {},\n"
    assert page.count(stub) == 1
    page = page.replace(stub, "  addEventListener: (name, listener) => (listeners[name] ??= []).push(listener), removeEventListener() {},\n")
    harness = ("const listeners = {click: []};\n" + page + TEST).replace(
        "STRINGS_JSON", (UI / "strings.json").read_text(encoding="utf-8")).replace("SCRIPT", json.dumps(script))
    result = subprocess.run([shutil.which("node"), "-"], input=harness, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
