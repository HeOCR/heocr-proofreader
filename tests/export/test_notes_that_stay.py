"""Marks of notes in headings and captions, † and א), and the count of the notes that stay in the text. Invented text only."""

import shutil
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest

from heocr_proofreader.export import export_docx
from heocr_proofreader.export._notes import linked, staying
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store
from heocr_proofreader.window import SESSION_CALLS, UI
from heocr_proofreader.workflow import Session

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def line(ident, text, kind='text', paragraph=1, sup=None):
    tokens = [Token(f'{ident}{i}', word) for i, word in enumerate(text.split())]
    if sup:
        tokens[sup[0]].sup.append(list(sup[1:]))
    return TextLine(ident, tokens, kind=kind, paragraph=paragraph)


def note(text, ident='n', paragraph=9):
    return line(ident, text, 'footnote', paragraph)


def found(*pages):
    """The marks that lead to a note, and how many notes stay on each page."""
    notes = linked(pages)
    return [note.refs[0].shown for note in notes], [len(own) for own in staying(pages, notes)]


@pytest.mark.parametrize('kind', ['text', 'verse', 'heading', 'caption'])
@pytest.mark.parametrize('word, mark', [('המלך1', '1'), ('המלך¹', '¹'), ('המלך 1)', '1)'), ('המלך*', '*'), ('המלך**', '**'), ('המלך†', '†'),
                                        ('המלך†,', '†'), ('המלך ‡', '‡'), ('המלך א)', 'א)'), ('המלךא)', 'א)'), ('המלךא),', 'א)')])
def test_a_mark_in_any_kind_of_line_leads_to_its_note(kind, word, mark):
    assert found([line('a', f'{word} יצא לדרך', kind), line('b', 'והלך.', paragraph=2), note(f'{mark} הערה.')]) == ([mark], [0])


@pytest.mark.parametrize('mark', ['א', 'א)', '†'])
def test_a_sign_or_letter_that_the_person_raised_leads_to_its_note(mark):
    head = mark if mark == '†' else mark[0] + ')'
    assert found([line('a', f'המלך{mark} יצא', sup=(0, 4, 4 + len(mark))), note(f'{head} הערה.')]) == ([mark], [0])


@pytest.mark.parametrize('text, head', [
    ('המלך (הוא בא) יצא', 'א)'),  # the letter is the word's own
    ('המלך† יצא† לדרך', '†'), ('המלך יצא לדרך', '†'), ('המלך יצא לדרך', '1'), ('המלך1 יצא1 לדרך', '1')])
def test_nothing_is_guessed_and_the_note_is_counted(text, head):
    assert found([line('a', text), note(f'{head} הערה.')]) == ([], [1])


def test_a_mark_in_the_text_goes_before_the_same_one_in_a_heading():
    page = [line('h', 'פרק המלך1', 'heading'), line('a', 'הנסיך1 יצא.', paragraph=2), note('1 הערה.')]
    assert found(page) == (['1'], [0]) and linked([page])[0].refs[0].row == 1


def test_a_caption_out_of_its_turn_does_not_unlink_the_notes_of_the_text():
    page = [line('a', 'המלך2 יצא.'), line('k', 'הנמל1 בבוקר', 'caption', 2), note('1 על הנמל.'), note('2 על המלך.', 'm', 10)]
    assert found(page) == (['2'], [1])


def test_a_note_is_counted_once_with_all_its_rows():
    pages = [[line('a', 'המלך יצא.'), note('1 הערה אחת'), note('ועוד שורה שלה.', 'm'), note('2 הערה שנייה.', 'o', 10)], [],
             [line('b', 'הנסיך1 יצא.'), note('1 הערה.')], [line('c', 'והלך.'), note('סוף של הערה.')]]
    assert found(*pages) == (['1'], [2, 0, 0, 1])


def book(folder, *pages):
    store = Store.create(folder, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    return store


@pytest.mark.parametrize('preset', ['ben-yehuda', 'proofreading-ready', 'layout'])
def test_the_count_is_what_the_word_file_has(tmp_path, preset):
    store = book(tmp_path / 'b', [line('h', 'פרק המלך*', 'heading'), line('a', 'הנסיך† יצא.', paragraph=2), note('* על הפרק.'), note('† על הנסיך.', 'm', 10)],
                 [line('b', 'והלך לו.'), note('3 בלי סימן.')])
    session = SimpleNamespace(store=store, _reviewed=store.text)
    assert Session.notes_in_text(session) == {'p2': {'count': 1, 'token': 'n0'}} and 'notes_in_text' in SESSION_CALLS
    export_docx(store, tmp_path / 'o.docx', preset=preset)
    with ZipFile(tmp_path / 'o.docx') as doc:
        body, notes = (ET.fromstring(doc.read(f'word/{name}.xml')) for name in ('document', 'footnotes'))
    assert len(list(body.iter(W + 'footnoteReference'))) == 2
    words = [''.join(t.text or '' for t in tree.iter(W + 't')) for tree in (body, notes)]
    assert 'בלי סימן' in words[0] and 'על הפרק' in words[1] and 'על הנסיך' in words[1]


@pytest.mark.skipif(not shutil.which('node'), reason="Node runs the window's script")
def test_the_window_has_one_message_and_its_page_numbers_open_the_pages():
    script = (UI / 'proofreader.js').read_text(encoding='utf-8')
    start, end = script.index('function drawExportNotes'), script.index('function notesLeftOut')
    left = script[end:script.index('\n}\n', end) + 3]
    check = """
const assert = require("node:assert/strict");
const nodes = {"export-kind": {value: "by"}, "export-first": {valueAsNumber: 1}, "export-last": {valueAsNumber: 4}, "export-layout": {checked: false},
  "export-dialog": {closed: 0, close() { this.closed++; }},
  "export-notes": {set textContent(x) { throw x; }, parts: [], get lastChild() { return this.parts.at(-1); },
                   replaceChildren(...x) { this.parts = x; }, append(...x) { this.parts.push(...x); }}};
const $ = id => nodes[id];
const t = (key, values) => `${key}:${values.n}`;
const button = (text, press) => ({text, press, setAttribute() {}});
const el = () => ({links: [], append(x) { this.links.push(x); }});
const shown = [], act = work => work(), showPage = (...args) => shown.push(args);
const state = {book: {pages: [{id: "a", notes: 2}, {id: "b"}, {id: "c", notes: 1}, {id: "d"}]},
  notesInText: {b: {count: 1, token: "x"}, d: {count: 3, token: "y"}}};
const box = nodes["export-notes"], links = () => box.parts.flatMap(part => part.links ?? []);
drawExportNotes();
assert.equal(box.parts[0], "exportNotesOut:3 exportNotesStay:4");
assert.deepEqual(links().map(link => link.text), ["2", "4"]);
links()[1].press();
assert.deepEqual([shown, nodes["export-dialog"].closed], [[["d", "y", false]], 1]);
nodes["export-first"].valueAsNumber = 3;
drawExportNotes();
assert.deepEqual([box.parts[0], links().length], ["exportNotesOut:1 exportNotesStay:3", 1]);
nodes["export-kind"].value = "text";  // there the printed notes always stay where they were read
drawExportNotes();
assert.deepEqual([box.parts, box.hidden], [["exportNotesOut:1"], false]);
state.notesInText = null;  // not counted yet
state.book.pages = [{id: "a"}];
drawExportNotes();
assert.equal(box.hidden, true);
"""
    subprocess.run([shutil.which('node'), '-'], input=script[start:end] + left + check, text=True, encoding='utf-8', check=True)
