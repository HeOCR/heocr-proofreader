"""The page finder uses the whole book even when only a few page cards have loaded."""

import shutil
import subprocess

import pytest

from heocr_proofreader.window import UI


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's page finder")
def test_unfinished_pages():
    source = (UI / "proofreader.js").read_text(encoding="utf-8")
    functions = source[source.index("function unfinishedPages("):source.index("function showFind(")]
    script = r"""
const assert = require("node:assert/strict");
const pages = Array.from({length: 300}, (_, i) => ({id: String(i), state: "done", strong: 0, soft: 0}));
const book = {id: "b", pages};
assert.deepEqual(unfinishedPages(book), {first: undefined, most: []});
pages[2].strong = 999;
pages[12].state = "new";
for (const i of [30, 31, 32, 33, 34, 35, 298]) Object.assign(pages[i], {state: "open", strong: 1});
pages[298].soft = 3;
pages[30].counted = false;
const {first, most} = unfinishedPages(book);
assert.equal(first.id, "12");
assert.deepEqual(most.map(p => p.id), ["298", "31", "32", "33", "34"]);
assert.equal(pages[298].id, "298");
const second = {...book, second_pass: ["222", "145"]};
assert.deepEqual(unfinishedPages(second), {first: pages[145], most: []});

const state = {book}, dialog = {open: true, close() { this.open = false; }};
const list = {replaceChildren(...items) { this.items = items; }, append(...items) { this.items.push(...items); }};
const $ = id => id === "find-dialog" ? dialog : list;
const document = {activeElement: null}, t = (key, data) => [key, data], el = () => null;
const button = (label, onclick) => ({label, onclick});
let chosen, resolve;
const gotoPage = index => { chosen = index; };
const call = name => {
  assert.equal(name, "book_view");
  return new Promise(done => { resolve = done; });
};
(async () => {
  const stale = listUnfinished(), finishOld = resolve;
  const current = listUnfinished();
  resolve(book);
  await current;
  finishOld(second);
  await stale;
  assert.equal(list.items[0].label[1].number, 13);
  assert.equal(list.items[2].label[1].count, 4);
  assert.equal(chosen, undefined);
  list.items[2].onclick();
  assert.equal(chosen, 298);
  assert.equal(dialog.open, false);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([shutil.which("node"), "-"], input=functions + script, text=True, encoding="utf-8",
                   check=True, timeout=10)
