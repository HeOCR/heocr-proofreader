"""Find private page and word notes, including on previously finished pages."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from heocr_proofreader.model import Note, Page, PageText, TextLine
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import UI, Api


def test_previews_are_on_demand_scoped_and_read_only(tmp_path):
    store = Store.create(tmp_path, "Invented")
    store.change_book(pages=["a", "b", "c"])
    for page in store.book().pages:
        store.save_page(Page(page, state="done" if page == "a" else "open"))
    text = PageText("a", [], notes=[
        Note("one", "  לבדוק\n את המילה  הזאת"),
        Note("two", "one two three four five six seven private tail", "word"),
        Note("three", "א" * 80), Note("four", "  "),
    ])
    store.save_text(text)
    store.save_text(PageText("b", [TextLine("printed", [], kind="footnote", note="*")]))
    api = Api(Settings(), position_file=tmp_path / "where.json")
    api._session = SimpleNamespace(store=store)
    api._book_id = store.book().id
    api._page_ids = tuple(store.book().pages)

    def snapshot():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    before = snapshot()
    assert api.page_summaries(["b", "c"], api._book_id) == []
    assert api.page_summaries(["a"], api._book_id) == [
        {"page": "a", "token": None, "preview": "לבדוק את המילה הזאת"},
        {"page": "a", "token": "word", "preview": "one two three four five six seven…"},
        {"page": "a", "token": None, "preview": "א" * 64 + "…"},
    ]
    assert api.page_summaries(["a"], "previous") == {"error": "bad_change"}
    for pages in (["a"] * 21, ["other"], [None], "a"):
        assert api.page_summaries(pages, api._book_id) == {"error": "bad_change"}
    assert snapshot() == before
    text.notes.clear()
    store.save_text(text)
    assert api.page_summaries(["a"], api._book_id) == []


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's note list")
def test_find_notes_in_batches_and_discard_late_previews():
    source = (UI / "proofreader.js").read_text(encoding="utf-8")
    functions = source[source.index("let pageListRequest"):source.index("async function listUnfinished(")]
    script = r"""
const assert = require("node:assert/strict");
const pages = Array.from({length: 41}, (_, i) => ({id: String(i), state: "done"}));
const state = {book: {id: "b", pages}}, trigger = {}, document = {activeElement: trigger};
const dialog = {open: true, close() { this.open = false; }};
const list = {replaceChildren(...items) { this.items = items; }};
const $ = id => ({"find-dialog": dialog, "with-notes": trigger, "page-list": list})[id];
const t = (key, data) => data?.number ?? key, el = () => ({}), bidiText = (_, text) => text;
const button = (n, click) => ({n, click, append(_, text) {this.preview = text;}, focus() {document.activeElement = this;}});
let jump, resolve, batches = [];
const gotoPage = (...args) => {jump = args;};
let request = () => new Promise(done => {resolve = done;});
(async () => {
  const previous = listNotes();
  request = async (name, batch, book) => {
    assert.equal(name, "page_summaries");
    assert.equal(book, "b");
    batches.push(batch.length);
    return batch.includes("40") ? [{page:"40", token:"word", preview:"<b>literal</b>"}] : [];
  };
  await listNotes();
  resolve([]);
  await previous;
  assert.deepEqual(batches, [20, 20, 1]);
  const [link] = list.items;
  assert.equal(link.n, 41);
  assert.equal(link.preview, "<b>literal</b>");
  assert.equal(document.activeElement, link);
  assert.equal(jump, undefined);
  link.click();
  assert.deepEqual(jump, [40, "word"]);
  assert.equal(dialog.open, false);
  dialog.open = true;
  request = async () => [];
  await listNotes();
  assert.deepEqual(list.items, ["noNotes"]);
  request = () => new Promise(done => {resolve = done;});
  const late = listNotes();
  dialog.close();
  list.replaceChildren();
  resolve([{page:"0", token:null, preview:"old"}]);
  await late;
  assert.deepEqual(list.items, []);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    subprocess.run([shutil.which("node"), "-"], input=functions + script, text=True, encoding="utf-8",
                   check=True, timeout=10)
