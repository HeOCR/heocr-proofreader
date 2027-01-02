"""One decision at a page break: the window's box, the Ben-Yehuda form and the printed layout agree. Invented text only."""

import itertools
import re
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from heocr_proofreader.export import export_docx, export_text
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
ROW = 'השמש זרחה מעל ההרים והאור מילא את העמק'


def row(ident, text, at, *, kind='text', paragraph=1, left=.1, right=.9, starts=None, sup=()):
    tokens = [Token(f'{ident}{i}', word) for i, word in enumerate(text.split())]
    for span in sup:
        tokens[-1].sup.append(list(span))
    return TextLine(ident, tokens, kind=kind, paragraph=paragraph, starts=starts, box=(left, .1 + .04 * at, right, .128 + .04 * at))


def rows(ident, count, at=0):
    return [row(f'{ident}{i}', ROW, at + i) for i in range(count)]


def book(folder, *pages):
    store = Store.create(folder, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    return store


def box(store, page='p2'):
    """What the window's box shows."""
    return Session._continuation(SimpleNamespace(store=store, _reviewed=store.text), page, store.text(page))


def word(store, target, preset):
    """The paragraphs of the Word file, with the space after each."""
    export_docx(store, target, preset=preset)
    with ZipFile(target) as doc:
        root = ET.fromstring(doc.read('word/document.xml'))
    out = []
    for p in root.iter(W + 'p'):
        space = p.find(f'{W}pPr/{W}spacing')
        out.append((re.sub('[\u200b\u200f]', '', ''.join(t.text or ' ' for t in p.iter() if t.tag in (W + 't', W + 'br'))),
                    space.get(W + 'after') if space is not None else None))
    return out


ENDS = ['.', '?', ',', '', ':', ';', ' –', '."', '.¹', ' המדי-']


@pytest.mark.parametrize('end, short, indent', list(itertools.product(ENDS, (False, True), (False, True))))
def test_the_word_files_do_what_the_box_shows(tmp_path, end, short, indent):
    store = book(tmp_path / 'b', [*rows('a', 5), row('z', ROW + end, 5, left=.5 if short else .1)],
                 [row('f', 'נה ' + ROW, 0, right=.86 if indent else .9), *rows('b', 4, 1)])
    joins = box(store)['joins']
    assert joins == (end == ' המדי-' or end in (',', '', ';') and not short and not indent)
    for preset in ('ben-yehuda', 'layout'):
        assert len(word(store, tmp_path / 'o.docx', preset)) == (1 if joins else 2)


@pytest.mark.parametrize('said', [True, False])
@pytest.mark.parametrize('end, first', [(',', ROW), ('.', ROW), (' המדי-', 'נה ' + ROW), (',', '3. ' + ROW)])
def test_what_the_person_set_goes_first(tmp_path, said, end, first):
    store = book(tmp_path / 'b', [*rows('a', 5), row('z', ROW + end, 5)], [row('f', first, 0, starts=not said), *rows('b', 4, 1)])
    assert box(store)['joins'] is said
    for preset in ('ben-yehuda', 'layout'):
        assert len(word(store, tmp_path / 'o.docx', preset)) == (1 if said else 2)


@pytest.mark.parametrize('opening', ['3. דבש', '(3) דבש', 'ג. דבש', 'ג) דבש', '• דבש', '**3. דבש**'])
@pytest.mark.parametrize('measured', [True, False])
def test_an_item_of_a_list_never_joins_the_one_before(tmp_path, opening, measured):
    prose = rows('x', 4) if measured else []
    store = book(tmp_path / 'b', [*prose, row('a', 'יין ושמן', 5, paragraph=2)], [row('f', opening, 0), row('g', 'וחלב.', 1, paragraph=2)])
    assert not box(store)['joins']
    texts = [text for text, _ in word(store, tmp_path / 'o.docx', 'ben-yehuda')]
    assert 'יין ושמן' in texts and opening.strip('*') in texts


@pytest.mark.parametrize('starts, after', [(False, '0'), (None, '240'), (True, '240')], ids=['ticked', 'not touched', 'unticked'])
def test_a_stanza_goes_on_over_the_page_only_when_the_person_says_so(tmp_path, starts, after):
    store = book(tmp_path / 'b', [row('a', 'רוח בלילה', 0, kind='verse', left=.5), row('b', 'אור ביום', 1, kind='verse', left=.5)],
                 [row('c', 'ים וחול', 0, kind='verse', left=.5, starts=starts), row('d', 'עץ ואבן', 1, kind='verse', left=.5)])
    assert box(store)['joins'] is (starts is False)
    assert word(store, tmp_path / 'o.docx', 'ben-yehuda') == [('רוח בלילה', '0'), ('אור ביום', after), ('ים וחול', '0'), ('עץ ואבן', '240')]
    export_text(store, tmp_path / 'o.txt', preset='ben-yehuda')
    assert (tmp_path / 'o.txt').read_text(encoding='utf-8').strip().count('\n\n') == (0 if starts is False else 1)


@pytest.mark.parametrize('between', ['empty page', 'caption', 'caption first'])
def test_an_empty_page_or_a_caption_does_not_part_a_sentence(tmp_path, between):
    caption = row('k', 'הנמל בבוקר', 9, kind='caption', paragraph=7)
    first, second = [*rows('a', 5), row('z', ROW + ',', 5)], rows('b', 5, 1)
    pages = {'empty page': (first, [], second), 'caption': ([*first, caption], second), 'caption first': (first, [caption, *second])}[between]
    store = book(tmp_path / 'b', *pages)
    assert box(store, f'p{len(pages)}') == {'line': 'b0', 'joins': True, 'enabled': True}
    assert len([text for text, _ in word(store, tmp_path / 'o.docx', 'ben-yehuda') if ROW in text]) == 1


def test_the_mark_of_a_note_is_not_the_end_of_the_sentence(tmp_path):
    store = book(tmp_path / 'b', [*rows('a', 5), row('z', ROW + '.4', 5, sup=[(5, 6)])], rows('b', 5))
    store_open = book(tmp_path / 'c', [*rows('a', 5), row('z', ROW + '4', 5, sup=[(4, 5)])], rows('b', 5))
    assert not box(store)['joins'] and box(store_open)['joins']
