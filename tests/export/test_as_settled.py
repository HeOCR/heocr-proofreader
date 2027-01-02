"""What the proofreader settled goes out as it is: foreign letters, bold over a page, raised letters, and their notes are counted.
Invented text only."""

import io
import re
import shutil
import subprocess
import zipfile
from xml.etree import ElementTree as ET

import pytest

from heocr_proofreader import typed_word
from heocr_proofreader.export import export_docx, export_text
from heocr_proofreader.model import Choice, Page, PageText, TextLine, Token
from heocr_proofreader.store import Store
from heocr_proofreader.window import UI
from heocr_proofreader.workflow import _for_export
from support import all_read, open_madeup, wait_for
from typed_fixture import NS, XML, parts_of, typed_file

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def line(ident, text, kind='text', paragraph=1):
    return TextLine(ident, [Token(f'{ident}-{i}', word) for i, word in enumerate(text.split())], kind=kind, paragraph=paragraph)


def book(tmp_path, *pages):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    return store


@pytest.mark.parametrize('token, out', [
    (Token('1', 'ויטמיןB'), 'ויטמיןב'),  # one reader, nobody looked: a look-alike
    (Token('1', 'ויטמיןB', [Choice('ויטמיןB', ['a']), Choice('ויטמין8', ['b'])]), 'ויטמיןב'),
    (Token('1', 'ויטמיןB', [Choice('ויטמיןB', ['a', 'b'])]), 'ויטמיןB'),
    (Token('1', 'ויטמיןB', [Choice('ויטמיןB', ['a']), Choice('ויטמיןB,', ['b'])]), 'ויטמיןB'),  # they differ in a comma
    (Token('1', 'ויטמיןB', by='user'), 'ויטמיןB'),
    (Token('1', 'ויטמיןB', review_source='p9'), 'ויטמיןB'),
    (Token('1', 'שלوם', by='user'), 'שלوם')], ids=['one', 'disagree', 'agree', 'comma', 'user', 'repeated', 'arabic'])
def test_a_settled_word_keeps_its_foreign_letters_in_the_ben_yehuda_form(tmp_path, token, out):
    row = TextLine('a', [Token('0', 'לקחו'), token, Token('2', 'בבוקר')], paragraph=1)
    text = _for_export(PageText('p1', [row]))  # as the window's export has it
    store = book(tmp_path / 'book', text.lines)
    export_text(store, tmp_path / 'o.txt', preset='ben-yehuda')
    assert (tmp_path / 'o.txt').read_text(encoding='utf-8') == f'לקחו {out} בבוקר\n'
    export_docx(store, tmp_path / 'o.docx', preset='ben-yehuda')
    assert f'לקחו {out} בבוקר' == ''.join(t.text or '' for t in ET.fromstring(
        parts_of((tmp_path / 'o.docx').read_bytes())['word/document.xml']).iter(W + 't')).replace('\u200f', '')


def bold(tmp_path, preset, *pages):
    store = book(tmp_path / 'book', *pages)
    export_docx(store, tmp_path / 'o.docx', preset=preset)
    root = ET.fromstring(parts_of((tmp_path / 'o.docx').read_bytes())['word/document.xml'])
    runs = [(''.join(t.text or '' for t in r.iter(W + 't')), r.find(f'{W}rPr/{W}b') is not None) for r in root.iter(W + 'r')]
    export_text(store, tmp_path / 'o.txt', preset=preset, keep_marks=False)
    return ''.join(text for text, _ in runs), ''.join(text for text, on in runs if on).replace(' ', ''), (tmp_path / 'o.txt').read_text(encoding='utf-8')


@pytest.mark.parametrize('preset', ['proofreading-ready', 'layout'])
def test_bold_goes_on_over_the_page(tmp_path, preset):
    whole, strong, plain = bold(tmp_path, preset,
                                [line('a', 'לפני **שורה ראשונה'), line('n', '* הערה כאן', 'footnote', 8), line('f', '17', 'page_number', 9)],
                                [line('h', 'ראש הדף', 'running_head', 0), line('b', 'שורה שנייה** כאן', paragraph=2)])
    assert strong == 'שורהראשונהשורהשנייה' and '**' not in whole + plain


@pytest.mark.parametrize('end, start, kind, joined', [
    ('ראשונה.', 'שורה', 'text', False), ('ראשונה', 'שורה', 'text', True), ('הלכ-', 'נו', 'text', True), ('ראשונה', 'שורה', 'verse', False),
    ('ראשונה', '{5} שורה', 'verse', False)], ids=['new paragraph', 'same paragraph', 'broken word', 'verse', 'numbered verse'])
def test_bold_goes_on_over_the_page_in_the_ben_yehuda_form(tmp_path, end, start, kind, joined):
    pages = ([line('z', 'פסקה עם **הדגשה** משלה.', paragraph=0), line('a', f'לפני **שורה {end}', kind), line('n', '* הערה כאן', 'footnote', 8)],
             [line('b', f'{start} שנייה** כאן.', kind, 2), line('c', 'עוד פסקה.', paragraph=3)])
    whole, strong, plain = bold(tmp_path, 'ben-yehuda', *pages)
    assert strong == ('הדגשהשורה' + (end + start).replace('{5} ', '') + 'שנייה').replace('כ-נ', 'כנ') and '**' not in whole + plain
    export_text(book(tmp_path / 'again', *pages), tmp_path / 'marks.txt', preset='ben-yehuda')
    kept = (tmp_path / 'marks.txt').read_text(encoding='utf-8')
    assert kept.count('**') == (4 if joined else 6) and '****' not in kept and '** **' not in kept


@pytest.mark.parametrize('preset', ['proofreading-ready', 'layout', 'ben-yehuda'])
def test_lone_stars_on_two_pages_are_not_bold(tmp_path, preset):
    whole, strong, plain = bold(tmp_path, preset, [line('a', 'הערה ** כאן')], [line('b', 'וגם **כאן בסוף')], [line('c', 'סוף')])
    assert strong == '' and whole.count('**') == plain.count('**') == 2


def test_raised_letters_are_raised_in_the_corrected_typed_file(tmp_path):
    session, data = open_madeup(tmp_path, services=False), typed_file()
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        typed = typed_word.read(data)
        session.import_transcription(typed.text, typed=typed, typed_file=data)
        page = session.store.book().pages[0]
        session.show(page)
        for word, new in (('קטנה,', None), ('ספינח', 'ספינה7')):  # as typed; corrected, and typed across two runs
            token = next(token for token in session.store.text(page).tokens() if token.text == word)
            if new:
                session.edit(page, {'do': 'type', 'token': token.id, 'text': new})
            session.edit(page, {'do': 'superscript', 'token': token.id, 'start': len(new or word) - (1 if new else 2), 'end': len(new or word) - (not new)})
        result = session.export_typed(tmp_path / 'o.docx', tmp_path / 'o.txt', 'text')
    finally:
        session.close()
    out = (tmp_path / 'o.docx').read_bytes()
    assert typed_word.read(out).text == typed.text.replace('ספינח', 'ספינה7')
    xml = parts_of(out)['word/document.xml'].decode('utf-8')
    high = re.findall(r'<w:r><w:rPr>((?:(?!</w:rPr>).)*)<w:vertAlign w:val="superscript"/><w:rtl/></w:rPr><w:t xml:space="preserve">([^<]*)</w:t></w:r>', xml)
    assert high == [('<w:b/><w:bCs/>', '7'), ('', 'ה')]  # what the run had, it keeps
    assert result['rows'] == 2 and 'קטנ^{ה},' in (tmp_path / 'o.txt').read_text(encoding='utf-8')
    rest = re.sub(r'<w:r>(?:(?!</w:r>).)*</w:r>', '', xml)
    assert rest == re.sub(r'<w:r>(?:(?!</w:r>).)*</w:r>', '', parts_of(data)['word/document.xml'].decode('utf-8'))


@pytest.mark.parametrize('runs, places, expected', [
    ('<w:r><w:t>מטר2 רבוע</w:t></w:r>', [[3, 4]],
     '<w:r><w:t xml:space="preserve">מטר</w:t></w:r><w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t xml:space="preserve">2</w:t></w:r>'
     '<w:r><w:t xml:space="preserve"> רבוע</w:t></w:r>'),
    ('<w:r w:rsidR="1"><w:tab/><w:t>2מ</w:t><w:br/></w:r>', [[0, 1]],
     '<w:r w:rsidR="1"><w:tab/></w:r><w:r w:rsidR="1"><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t xml:space="preserve">2</w:t></w:r>'
     '<w:r w:rsidR="1"><w:t xml:space="preserve">מ</w:t><w:br/></w:r>'),
    ('<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>2</w:t></w:r>', [[0, 1]],
     '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>2</w:t></w:r>')], ids=['middle', 'beside a tab', 'raised already'])
def test_a_run_is_cut_at_its_raised_letters(runs, places, expected):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('word/document.xml', f'{XML}<w:document {NS}><w:body><w:p>{runs}</w:p></w:body></w:document>')
    typed = typed_word.read(data.getvalue())
    at = next(i for i, letter in enumerate(typed.text) if not letter.isspace())
    new = typed_word.patched(data.getvalue(), typed_word.raise_word(typed.places[at:], places))
    assert f'<w:p>{expected}</w:p>' in parts_of(new)['word/document.xml'].decode('utf-8')


@pytest.mark.skipif(not shutil.which('node'), reason="Node runs the window's script")
def test_the_window_counts_the_notes_that_a_file_leaves_out():
    script = (UI / 'proofreader.js').read_text(encoding='utf-8')
    start = script.index('function notesLeftOut')
    check = """
const assert = require("node:assert/strict");
const pages = [{notes: 2}, {}, {notes: 1}];
assert.equal(notesLeftOut(pages, "by", false, 1, 3), 3);
assert.equal(notesLeftOut(pages, "ready", false, 2, 3), 1);
assert.equal(notesLeftOut(pages, "text", true, 1, 3), 3);
assert.equal(notesLeftOut(pages, "typed", false, 2, 2), 3);  // always the whole file
assert.equal(notesLeftOut(pages, "ready", true, 1, 3), 0);  // there they are comments
"""
    subprocess.run([shutil.which('node'), '-'], input=script[start:script.index('\n}\n', start) + 3] + check, text=True, encoding='utf-8', check=True)


@pytest.mark.parametrize('start,stop', [(2, 3), (1, 3), (3, 5)])
def test_changed_word_raised_across_runs_keeps_the_fonts_and_sizes(start, stop):
    def run(value, font, size):
        return f'<w:r><w:rPr><w:rFonts w:ascii="{font}"/><w:sz w:val="{size}"/></w:rPr><w:t>{value}</w:t></w:r>'

    runs = run('בד', 'Arial', 24) + run('רך', 'David', 34)
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('word/document.xml', f'{XML}<w:document {NS}><w:body><w:p>{runs}</w:p></w:body></w:document>')
    typed = typed_word.read(data.getvalue())
    word = 'בדרך!'
    edits = typed_word.word_edits(typed.places, typed.text, word, [[start, stop]])
    result = typed_word.patched(data.getvalue(), edits)
    letters = []
    for r in ET.fromstring(parts_of(result)['word/document.xml']).iter(W + 'r'):
        props = r.find(W + 'rPr')
        font = props.find(W + 'rFonts').get(W + 'ascii')
        size = props.find(W + 'sz').get(W + 'val')
        high = props.find(W + 'vertAlign') is not None
        letters.extend((c, font, size, high) for c in r.findtext(W + 't'))
    assert letters == [(c, 'Arial' if i < 2 else 'David', '24' if i < 2 else '34', start <= i < stop) for i, c in enumerate(word)]
