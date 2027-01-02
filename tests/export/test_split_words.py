"""The words cut by the end of a line that nobody can tell about: the list of them is what the Ben-Yehuda form does. Invented text only."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from heocr_proofreader.export import export_text
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store
from heocr_proofreader.window import SESSION_CALLS, UI
from heocr_proofreader.workflow import Session


def line(ident, text, kind='text', paragraph=1, by='draft'):
    return TextLine(ident, [Token(f'{ident}{i}', word, by=by) for i, word in enumerate(text.split())], kind=kind, paragraph=paragraph)


def book(folder, *pages):
    store = Store.create(folder, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    return store


def listed(store):
    return Session.split_words(SimpleNamespace(store=store, _reviewed=store.text))


def written(store, target):
    export_text(store, target, preset='ben-yehuda')
    return target.read_text(encoding='utf-8')


@pytest.mark.parametrize('left, right, out, doubt', [
    ('המדי', 'נה', 'המדי־נה', True),  # a word, but the halves could be two
    ('זלמ', 'נוביץ', 'זלמ־נוביץ', True),  # a name that no dictionary has
    ('המד', 'ינה', 'המדינה', False),
    ('תל', 'אביב', 'תל־אביב', False),
    ('בית', 'ספר', 'בית־ספר', False),
    ('שם', 'טוב', 'שם־טוב', False),
    ('1914', '1918', '1914–1918', False)])
@pytest.mark.parametrize('over', ['a line', 'a page'])
def test_the_list_has_the_words_that_the_file_leaves_in_doubt(tmp_path, left, right, out, doubt, over):
    first, second = line('a', f'הם ראו את {left}-'), line('b', f'{right} מרחוק.')
    store = book(tmp_path / 'b', *([[first, second]] if over == 'a line' else [[first], [second]]))
    assert listed(store) == ([{'page': 'p1', 'token': 'a3', 'text': f'{left}־{right}'}] if doubt else []) and 'split_words' in SESSION_CALLS
    assert out in written(store, tmp_path / 'o.txt')


@pytest.mark.parametrize('elsewhere, doubt', [('זלמנוביץ בא.', ['זלמנוביץ']), ('זלמ־נוביץ בא.', [])])
def test_a_word_joined_by_the_book_alone_is_listed(tmp_path, elsewhere, doubt):
    store = book(tmp_path / 'b', [line('a', 'הם ראו את זלמ-'), line('b', 'נוביץ מרחוק.'), line('c', elsewhere, paragraph=2)])
    assert [word['text'] for word in listed(store)] == doubt and written(store, tmp_path / 'o.txt').count(elsewhere.split()[0]) == 2


def test_what_the_person_typed_and_what_is_not_joined_are_not_in_the_list(tmp_path):
    store = book(tmp_path / 'b', [line('a', 'הם ראו את זלמ-', by='user'), line('b', 'נוביץ מרחוק.'), line('v', 'רוח זלמ-', 'verse', 2),
                                  line('w', 'נוביץ בלילה', 'verse', 2), line('c', 'וראו את זלמ-', paragraph=3), line('d', 'נוביץ שוב.', paragraph=4)])
    assert listed(store) == []


@pytest.mark.skipif(not shutil.which('node'), reason="Node runs the window's script")
def test_the_window_lists_the_words_of_the_chosen_pages():
    script = (UI / 'proofreader.js').read_text(encoding='utf-8')
    start, links = script.index('function drawSplitWords'), script.index('function placeLinks')
    check = """
const assert = require("node:assert/strict");
const box = {parts: [], replaceChildren(...x) { this.parts = x; }, append(...x) { this.parts.push(...x); }};
const nodes = {"export-kind": {value: "by"}, "export-first": {valueAsNumber: 2}, "export-last": {valueAsNumber: 3}, "export-splits": box,
  "export-dialog": {closed: 0, close() { this.closed++; }}};
const $ = id => nodes[id], t = (key, values) => [key, values.word, values.n].filter(Boolean).join(":");
const button = (text, press) => ({text, press}), shown = [], act = work => work(), showPage = (...args) => shown.push(args);
const state = {book: {pages: [{id: "a"}, {id: "b"}, {id: "c"}]}, reviewFile: "typed",
  splitWords: [{page: "a", token: "x", text: "one"}, {page: "c", token: "y", text: "two"}]};
const links = () => box.parts.flatMap(part => part.links ?? []);
const el = () => ({links: [], append(x) { this.links.push(x); }});
drawSplitWords();
assert.deepEqual([box.hidden, box.parts[0], links().map(link => link.text)], [false, "exportSplits:1", ["exportSplitWord:two:3"]]);
links()[0].press();
assert.deepEqual([shown, nodes["export-dialog"].closed], [[["c", "y", false]], 1]);
for (const [kind, file, count] of [["ready", "typed", 0], ["text", "typed", 0], ["textby", "typed", 1], ["typed", "typed", 0], ["typed", "ben-yehuda", 2]]) {
  nodes["export-kind"].value = kind;
  state.reviewFile = file;
  drawSplitWords();
  assert.deepEqual([links().length, box.hidden], [count, !count], `${kind} ${file}`);
}
state.splitWords = null;
drawSplitWords();
assert.equal(box.hidden, true);
"""
    subprocess.run([shutil.which('node'), '-'], input=script[start:script.index('\n}\n', start) + 3] + script[links:script.index('\n}\n', links) + 3] + check, text=True, encoding='utf-8', check=True)
