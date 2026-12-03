import zipfile
import re
from xml.etree import ElementTree as ET

from heocr_proofreader import editing, export
from heocr_proofreader.model import Note, Page, PageText, TextLine, Token
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import Store
from support import PAGES, truth

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def make_book(tmp_path):
    store = Store.create(tmp_path, 'ספר מומצא')
    store.change_book(pages=PAGES)
    for page, lines in truth().items():
        store.save_page(Page(page, state='done'))
        store.save_text(PageText(page, [TextLine(str(i), [Token(f'{i}-{j}', w.text) for j, w in enumerate(line.words)], line.kind, paragraph=line.paragraph, note=line.note) for i, line in enumerate(lines)]))
    return store


def read(path, name):
    with zipfile.ZipFile(path) as z:
        return ET.fromstring(z.read('word/' + name + '.xml'))


def test_madeup_book(tmp_path):
    store = make_book(tmp_path)
    target = tmp_path / 'book.docx'
    assert export.export_docx(store, target) == {'pages': 3, 'undone': [], 'strong': 0}
    doc = read(target, 'document')
    body = ''.join(e.text or '' for e in doc.iter(W + 't'))
    foot = ''.join('*' if e.tag == W + 'footnoteRef' else e.text or ''
                   for e in read(target, 'footnotes').iter() if e.tag in (W + 'footnoteRef', W + 't'))
    for page, lines in truth().items():
        for line in lines:
            if line.kind not in ('running_head', 'page_number'):
                haystack = foot if line.kind == 'footnote' else body
                for word in line.words:
                    assert word.text in haystack
    expected = [word.text for lines in truth().values() for line in lines if line.kind not in ('running_head', 'page_number', 'footnote') for word in line.words]
    serialized = ' '.join(''.join((node.text or '') if node.tag == W + 't' else ' ' if node.tag == W + 'br' else '' for node in para.iter()) for para in doc.iter(W + 'p'))
    actual = re.sub(r'\[(?:5|6|7)\] ', '', serialized).split()
    assert actual == expected
    assert body.index('[5]') < body.index('פרק') < body.index('[6]') < body.index('בערב') < body.index('[7]') < body.index('שִׁיר')
    assert doc.find('.//' + W + 'pStyle').get(W + 'val') == 'Heading1'
    verses = [p for p in doc.iter(W + 'p') if p.find('.//' + W + 'br') is not None]
    assert len(verses) == 2 and all(len(p.findall('.//' + W + 'br')) == 3 for p in verses)
    refs = [list(r)[1:] for r in doc.iter(W + 'r') if r.find(W + 'footnoteReference') is not None]
    assert len(refs) == 1
    reference, mark = refs[0]
    assert reference.get(W + 'customMarkFollows') == '1'
    assert mark.tag == W + 't' and mark.text == '*'
    assert foot.startswith('* ')
    assert doc.find('.//' + W + 'sectPr').find(W + 'bidi') is not None
    assert 'במפות' in foot


def test_continuation_comments_and_unmatched_footnote(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1', 'p2', 'p3'])
    for p in ['p1', 'p2', 'p3']:
        store.save_page(Page(p, state='done' if p != 'p3' else 'new'))
    store.save_text(PageText('p1', [TextLine('a', [Token('a', 'מִלָּה-')], paragraph=2), TextLine('num', [Token('n', '5')], kind='page_number')], notes=[Note('note', 'הערה מומצאת', 'a')]))
    store.save_text(PageText('p2', [TextLine('b', [Token('b', 'שלמה'), Token('c', '(Latin 123)')], paragraph=0), TextLine('f', [Token('f', 'הערת שוליים')], kind='footnote', note='*'), TextLine('n', [Token('n', '6')], kind='page_number')]))
    path = tmp_path / 'out.docx'
    assert export.export_docx(store, path)['undone'] == ['p3']
    doc = read(path, 'document')
    paragraphs = list(doc.iter(W + 'p'))
    assert len(paragraphs) == 1
    body = ''.join(e.text or '' for e in paragraphs[0].iter(W + 't'))
    assert 'מִלָּה[6] שלמה' in body and '(Latin 123)*' in body
    assert paragraphs[0].find('.//' + W + 'footnoteReference') is not None
    assert 'הערת שוליים' in ''.join(e.text or '' for e in read(path, 'footnotes').iter(W + 't'))
    assert 'הערה מומצאת' in ''.join(e.text or '' for e in read(path, 'comments').iter(W + 't'))


def test_open_file_keeps_old_document(tmp_path, monkeypatch):
    store = Store.create(tmp_path, 'ספר')
    target = tmp_path / 'out.docx'
    target.write_bytes(b'old')
    def deny(*args):
        raise PermissionError()
    monkeypatch.setattr(export.os, 'replace', deny)
    try:
        export.export_docx(store, target)
        assert False
    except PartError as exc:
        assert exc.code == 'file_open'
    assert target.read_bytes() == b'old'
    assert list(tmp_path.glob('.out.docx.*')) == []


def test_page_boundaries_and_confirmed_hyphen(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1', 'p2', 'p3', 'p4'])
    lines = [
        TextLine('a', [Token('a', 'שלום-', by='user')]),
        TextLine('b', [Token('b', 'הקורא:״')]),
        TextLine('c', [Token('c', 'פסקה'), Token('d', 'נפרדת.')]),
        TextLine('d', [Token('e', 'המשך')], starts=False),
    ]
    for page, line in zip(store.book().pages, lines):
        store.save_page(Page(page))
        store.save_text(PageText(page, [line]))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    doc = read(target, 'document')
    assert [''.join(n.text or '' for n in p.iter(W + 't')) for p in doc.iter(W + 'p')] == [
        'שלום- הקורא:״', 'פסקה נפרדת. המשך',
    ]
    lines[1].starts = True
    store.save_text(PageText('p2', [lines[1]]))
    export.export_docx(store, target)
    assert len(list(read(target, 'document').iter(W + 'p'))) == 3


def test_omit_running_heads_and_keep_page_end_comments(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    page = PageText('p1', [
        TextLine('a', [Token('a', 'כותרת שסומנה')]),
        TextLine('b', [Token('b', 'כותרת שאושרה')], kind='running_head'),
        TextLine('c', [Token('c', 'כותרת עם הערה')], kind='running_head'),
        TextLine('d', [Token('d', 'מילה')]),
        TextLine('f', [Token('f', 'שוליים')], kind='footnote'),
        TextLine('n', [Token('n', '5')], kind='page_number'),
    ], [Note('c', 'הערה בכותרת', 'c'), Note('f', 'הערה בשוליים', 'f'), Note('n', 'הערה במספר', 'n')])
    page = editing.apply(page, {'do': 'confirm', 'token': 'b'})
    page = editing.apply(page, {'do': 'kind', 'line': 'a', 'kind': 'running_head'})
    store.save_text(page)
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    doc = read(target, 'document')
    paragraphs = list(doc.iter(W + 'p'))
    body = ''.join(n.text or '' for n in doc.iter(W + 't'))
    assert 'מילה' in body
    assert all(line.text not in body for line in page.lines if line.kind == 'running_head')
    assert len(list(paragraphs[-1].iter(W + 'commentReference'))) == 3
    comments = list(read(target, 'comments').iter(W + 'comment'))
    assert [''.join(n.text for n in c.iter(W + 't')) for c in comments] == [
        'הערה בכותרת', 'הערה בשוליים', 'הערה במספר',
    ]
