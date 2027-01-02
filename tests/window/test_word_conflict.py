"""A stale word edit must not silently overwrite the current page."""
import json
import shutil
import subprocess

import pytest

from heocr_proofreader.window import UI


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the editor script")
def test_stale_save_reloads_the_new_word_but_keeps_the_typing():
    code = (UI / "proofreader.js").read_text(encoding="utf-8")
    save = code[code.index("async function saveEditor("):].split("\n}", 1)[0] + "\n}"
    script = r"""
const assert = require("assert").strict;
const field = {value: "נחל", focus() {}}, $ = () => field;
const state = {page: "p1", editor: {mode: "word", id: "t1", text: "חוף"}};
let word = {id: "t1", text: "חוף"}, latest = {id: "t1", text: "גשר"}, saves = 0, message;
const tokenById = () => word, currentToken = () => word;
const call = async name => {assert.equal(name, "page_view"); return latest;};
const changeText = async () => {saves++; throw new Error("stale_choice");};
const drawPage = view => {word = view;}, drawChoices = () => {}, updateEditorInput = () => {};
const status = (key, args) => {message = [key, args];};
""" + save + r"""
(async () => {
  await saveEditor(field.value);
  assert.equal(saves, 1);
  assert.equal(field.value, "נחל");
  assert.equal(state.editor.text, "גשר");
  assert.equal(message[0], "word_changed");
  assert.ok(message[1].word.includes("גשר"));
  latest = null;
  await saveEditor(field.value);
  await saveEditor(field.value);
  assert.equal(saves, 2);
  assert.equal(message[0], "word_gone");
  assert.equal(field.value, "נחל");
})().catch(error => {console.error(error); process.exit(1);});
"""
    subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", check=True)
    for labels in json.loads((UI / "strings.json").read_text(encoding="utf-8")).values():
        assert "{word}" in labels["word_changed"]
