"""Pages of the scan that the typist left out are seen: before the export, in the corrected file and in the list. Invented text only."""

import io
import re
import shutil
import subprocess
import zipfile
from xml.etree import ElementTree as ET

import pytest

from heocr_proofreader import typed_word
from heocr_proofreader.export import untyped_block
from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.window import UI
from support import all_read, open_madeup, wait_for
from typed_fixture import NS, XML, para, parts_of, run, typed_file

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
BODY = {1: slice(0, 4), 2: slice(4, 7)}  # the typed paragraphs of the first two pages


def without(*pages) -> bytes:
    """The typed file of a typist who left these pages out."""
    data, out = typed_file(), io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        for name, content in parts_of(data).items():
            if name == 'word/document.xml':
                xml = content.decode('utf-8')
                typed = re.findall(r'<w:p .*?</w:p>', xml, re.S)
                for paragraph in [one for page in pages for one in typed[BODY[page]]]:
                    xml = xml.replace(paragraph, '', 1)
                content = xml.encode('utf-8')
            archive.writestr(name, content)
    return out.getvalue()


@pytest.fixture
def opened(tmp_path):
    session = open_madeup(tmp_path, services=False)
    session.read_all()
    wait_for(lambda: all_read(session, 2))

    def lay(data):
        typed = typed_word.read(data)
        session.import_transcription(typed.text, typed=typed, typed_file=data)
        return session
    yield lay
    session.close()


def saved(session, tmp_path, **more):
    target, changes = tmp_path / 'out.docx', tmp_path / 'list.txt'
    result = session.export_typed(target, changes, 'text', **more)
    root = ET.fromstring(parts_of(target.read_bytes())['word/document.xml'])
    paragraphs = [''.join(t.text or '' for t in p.iter(W + 't')) for p in root.iter(W + 'p')]
    return result, [p for p in paragraphs if p], [line.split('\t') for line in changes.read_text(encoding='utf-8').splitlines()[1:]]


def test_a_page_nobody_typed_or_checked_has_a_line_in_its_place(opened, tmp_path):
    data = without(2)
    session = opened(data)
    assert [page['untyped'] for page in session.book_view()['pages']] == [False, True, False]
    assert [page['untyped'] for page in session.book_view()['pages']] == [False, True, False]  # counted once, and kept
    result, paragraphs, rows = saved(session, tmp_path)
    assert result['untyped'] == '2'
    at = paragraphs.index('[עמוד 2 בסריקה לא היה בקובץ המוקלד, והטקסט שלו לא נוסף כאן.]')
    assert paragraphs[at - 1].startswith('רק הנערה') and paragraphs[at + 1] == 'שִׁיר הַמַּלָּח'
    assert ['2', '', 'העמוד לא היה בקובץ', 'הטקסט שלו לא נוסף; שורה בקובץ מסמנת את מקומו', ''] in rows
    old, new = (parts_of(one)['word/document.xml'].decode('utf-8') for one in (data, (tmp_path / 'out.docx').read_bytes()))
    assert re.sub(r'<w:p><w:pPr><w:shd .*?</w:p>', '', new) == old  # nothing else changed


def test_a_page_the_proofreader_worked_on_is_in_the_file_as_they_left_it(opened, tmp_path):
    session = opened(without(1))
    page = session.store.book().pages[0]
    session.show(page)
    token = next(token for token in session.store.text(page).tokens() if token.text == 'הנמל')
    session.edit(page, {'do': 'type', 'token': token.id, 'text': 'המעגן2'})
    session.edit(page, {'do': 'superscript', 'token': token.id, 'start': 5, 'end': 6})
    result, paragraphs, rows = saved(session, tmp_path)
    assert result['untyped'] == '1'
    assert paragraphs[0] == '[עמוד 1 בסריקה לא היה בקובץ המוקלד. ההגהה שלו לא הסתיימה. זה הטקסט שלו:]'
    end = paragraphs.index('[סוף עמוד 1 בסריקה]')
    assert paragraphs[1] == 'פרק ראשון: הספינה' and 'המעגן2' in ' '.join(paragraphs[2:end])
    assert 'סיפורי הנמל' not in paragraphs[:end]  # the running head stays out, as it does from the typed text
    assert paragraphs[end + 1].startswith('בערב התאספו')
    assert b'superscript' in parts_of((tmp_path / 'out.docx').read_bytes())['word/document.xml']
    assert ['1', '', 'העמוד לא היה בקובץ', 'הטקסט שלו נוסף לקובץ', ''] in rows


def test_pages_in_a_row_are_told_once(opened, tmp_path):
    result, paragraphs, rows = saved(opened(without(1, 2)), tmp_path)
    assert result['untyped'] == '1–2' and [row[0] for row in rows if 'לא היה' in row[2]] == ['1–2']
    assert paragraphs[:2] == ['[עמודים 1–2 בסריקה לא היו בקובץ המוקלד, והטקסט שלהם לא נוסף כאן.]', 'שִׁיר הַמַּלָּח']


def test_a_blank_page_is_not_missing(opened, tmp_path):
    session = opened(without(2))
    page = session.store.book().pages[1]
    text = session.store.text(page)
    text.lines = [line for line in text.lines if line.kind in ('running_head', 'page_number')]
    session.store.save_text(text)
    assert not session.book_view()['pages'][1]['untyped']
    assert saved(session, tmp_path)[0]['untyped'] == ''


def test_a_new_ben_yehuda_file_has_the_page_and_the_list_says_it_was_not_checked(opened, tmp_path):
    result, paragraphs, rows = saved(opened(without(2)), tmp_path, rebuilt=True)
    assert result['untyped'] == '2' and any('בערב התאספו' in one for one in paragraphs)
    assert ['2', '', 'העמוד לא היה בקובץ', 'הטקסט שבקובץ נקרא מהסריקה ולא נבדק', ''] in rows


def test_a_typed_paragraph_or_table_is_not_cut():
    def told(data, after, before):
        seen = []
        new = typed_word.with_blocks(data, [(after, before, lambda inside: seen.append(inside) or '<w:p><w:r><w:t>חדש</w:t></w:r></w:p>')])
        return seen[0], [p for p in typed_word.read(new).text.split('\n\n') if p]

    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        table = f'<w:tbl><w:tr><w:tc>{para(3, run("תא"))}</w:tc><w:tc>{para(4, run("שכן"))}</w:tc></w:tr></w:tbl>'
        archive.writestr('word/document.xml', f'{XML}<w:document {NS}><w:body>{para(1, run("ראש"), run("המשך"))}<w:p/>{table}'
                                              f'{para(5, run("סוף"))}<w:sectPr/></w:body></w:document>')
    data = out.getvalue()
    assert told(data, None, 0) == (False, ['חדש', 'ראשהמשך', 'תא', 'שכן', 'סוף'])
    assert told(data, 0, 1) == (True, ['ראשהמשך', 'חדש', 'תא', 'שכן', 'סוף'])
    assert told(data, 2, 3) == (True, ['ראשהמשך', 'תא', 'שכן', 'חדש', 'סוף'])
    assert told(data, 3, 4) == (False, ['ראשהמשך', 'תא', 'שכן', 'חדש', 'סוף'])
    assert told(data, 4, None) == (False, ['ראשהמשך', 'תא', 'שכן', 'סוף', 'חדש'])


def test_the_line_says_where_inside_a_paragraph_the_page_belongs():
    words = lambda xml: ''.join(re.findall('<w:t[^>]*>([^<]*)', xml))
    assert words(untyped_block(3, 3, before='ועל עצים')) == (
        '[עמוד 3 בסריקה לא היה בקובץ המוקלד, והטקסט שלו לא נוסף כאן. מקומו לפני המילים &quot;ועל עצים&quot;.]'.replace('&quot;', '"'))
    text = PageText('p', [TextLine('a', [Token('1', 'הלכ-')], paragraph=1), TextLine('b', [Token('2', 'נו'), Token('3', '**מהר**')], paragraph=1)])
    xml = untyped_block(3, 3, text)
    assert 'הלכנו' in words(xml) and '**' not in xml and xml.count('<w:b/>') == 1


@pytest.mark.skipif(not shutil.which('node'), reason="Node runs the window's script")
def test_the_window_names_the_pages_before_saving():
    script = (UI / 'proofreader.js').read_text(encoding='utf-8')
    start = script.index('function comparisonCounts')
    parts = (UI / 'reader-notice.js').read_text(encoding='utf-8') + script[start:script.index('async function showExport()')]
    check = """
const assert = require("node:assert/strict");
const shown = [], summary = {replaceChildren: () => shown.length = 0, append: (...nodes) => shown.push(...nodes)};
const $ = () => summary, t = (key, values = {}) => [key, values.pages ?? values.n].join(" "), el = (tag, text) => text, state = {reviewFile: "typed"};
const page = (untyped, compared) => ({state: "ready", untyped, compared, strong: 1, soft: 0});
showCopySummary({pages: [page(false, true), page(true, false), page(true, false), page(false, false)], typed_match: {left: 0}});
assert.deepEqual(shown.slice(0, 4), ["untypedPages \\u20682–3\\u2069", "untypedCopy ", "notCompared 1", "bookDiffLeft 1"]);
state.reviewFile = "ben-yehuda";
showCopySummary({pages: [page(false, true), page(true, false)]});
assert.deepEqual(shown.slice(0, 2), ["untypedPages \\u20682\\u2069", "bookDiffLeft 1"]);
showCopySummary({pages: [page(false, true)]});
assert.equal(shown[0], "bookDiffLeft 1");
"""
    subprocess.run([shutil.which('node'), '-'], input=parts + check, text=True, encoding='utf-8', check=True)
