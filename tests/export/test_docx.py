import zipfile
import re
from xml.etree import ElementTree as ET

import pytest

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
    store.save_text(PageText('p1', [
        TextLine('intro', [Token('intro', 'לפני כן')], box=(.1, .1, .9, .2), paragraph=2),
        TextLine('a', [Token('a', 'מִלָּה-')], box=(.1, .2, .9, .3), paragraph=2),
        TextLine('num', [Token('n', '5')], kind='page_number'),
    ], notes=[Note('note', 'הערה מומצאת', 'a')]))
    store.save_text(PageText('p2', [
        TextLine('b', [Token('b', 'שלמה'), Token('c', '(Latin 123)')], box=(.1, .1, .9, .2), starts=False),
        TextLine('c', [Token('word', 'מִלָּהשלמה', by='user')], box=(.1, .2, .9, .3)),
        TextLine('f', [Token('f', 'הערת שוליים')], kind='footnote', note='*'),
        TextLine('n', [Token('n', '6')], kind='page_number'),
    ]))
    path = tmp_path / 'out.docx'
    assert export.export_docx(store, path)['undone'] == ['p3']
    doc = read(path, 'document')
    paragraphs = list(doc.iter(W + 'p'))
    assert len(paragraphs) == 1
    body = ''.join(e.text or '' for e in paragraphs[0].iter(W + 't'))
    assert 'מִלָּה[6] שלמה' in body and '(Latin 123)' in body and body.endswith('מִלָּהשלמה*')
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


@pytest.mark.parametrize(('ending', 'left_edge', 'right_edge', 'kind', 'starts', 'joins'), [
    ('והנה', .10, .90, 'text', None, True),  # a full unfinished line and a flush opening
    ('והנה', .65, .90, 'text', None, False),  # #20: short closing line, flush next opening
    ('והנה', .122, .90, 'text', None, False),  # a closing line just short of the body margin
    ('והנה:', .10, .90, 'text', None, False),
    ('והנה —״', .10, .90, 'text', None, False),
    ('וה', .10, .90, 'verse', None, False),
    ('והנה', None, .90, 'text', None, False),
    ('והנה', .10, .88, 'text', None, False),
    ('והנה', .10, None, 'text', None, False),
    ('והנה.״', .10, .90, 'text', None, False),
    ('והנה.״', .65, .90, 'text', False, True),
    ('והנה', .10, .80, 'text', False, True),
    ('והנה', None, None, 'text', False, True),
    ('והנה', .10, .90, 'text', True, False),
    ('והנה', .10, .90, 'verse', False, False),
])
def test_page_boundaries(tmp_path, ending, left_edge, right_edge, kind, starts, joins):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1', 'p2'])
    store.save_page(Page('p1', state='done'))
    store.save_page(Page('p2', state='done'))
    store.save_text(PageText('p1', [
        TextLine('intro', [Token('intro', 'טקסט')], box=(.1, .1, .9, .2)),
        TextLine('a', [Token('a', ending, by='user')], box=(left_edge, .2, .9, .3) if left_edge is not None else None),
    ]))
    box = (.1, .1, right_edge, .2) if right_edge is not None else None
    store.save_text(PageText('p2', [
        TextLine('b', [Token('b', 'הקורא', by='user')], kind=kind, box=box, starts=starts),
        TextLine('c', [Token('c', 'הגיע')], kind=kind, box=(.1, .2, .90, .3)),
    ]))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    doc = read(target, 'document')
    paragraphs = list(doc.iter(W + 'p'))
    assert len(paragraphs) == (1 if joins else 2)
    assert ''.join(node.text for node in paragraphs[0].iter(W + 't')) == (
        'טקסט ' + ending + (' הקורא הגיע' if joins else '')
    )


@pytest.mark.parametrize(('subtitle', 'subtitle_kind', 'subtitle_box'), [
    ('[פתיחה]', 'heading', None),
    ('פתיחה', 'text', (.46, .18, .54, .196)),
])
def test_verse_rows_stanzas_title_and_footnote(tmp_path, subtitle, subtitle_kind, subtitle_box):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    store.save_text(PageText('p1', [
        TextLine('section', [Token('section', 'פרק')], kind='heading'),
        TextLine('title', [Token('title', 'שירי הגן')], kind='heading', box=(.28, .14, .72, .17)),
        TextLine('subtitle', [Token('subtitle', subtitle)], kind=subtitle_kind, box=subtitle_box),
        TextLine('a', [Token('a', 'א׳')], kind='heading', box=(.49, .20, .51, .22)),
        TextLine('left', [Token('left', 'עַל הַגָּדֵר')], kind='verse', box=(.12, .24, .40, .26), paragraph=1),
        TextLine('right', [Token('right', 'יָשַׁב צִפּוֹר*')], kind='verse', box=(.62, .241, .90, .261), paragraph=1),
        TextLine('whole', [
            Token('b', 'וּבַגַּן', box=(.80, .28, .90, .30)),
            Token('c', 'פֶּרַח-', box=(.68, .28, .78, .30)),
            Token('d', 'צָהֹב', box=(.28, .28, .40, .30)),
        ], kind='verse', box=(.28, .28, .90, .30), paragraph=1),
        TextLine('short', [
            Token('short', 'טוֹב', box=(.76, .32, .90, .34)),
            Token('dot', '.', box=(.52, .32, .53, .34)),
        ], kind='verse', box=(.52, .32, .90, .34), paragraph=1),
        TextLine('wide_type', [
            Token('wide_a', 'גָּדוֹל', box=(.66, .36, .90, .41)),
            Token('wide_b', 'וְקָרוֹב', box=(.42, .36, .61, .41)),
        ], kind='verse', box=(.42, .36, .90, .41), paragraph=1),
        TextLine('two', [Token('two', '2')], kind='verse', paragraph=2),
        TextLine('last', [Token('last', 'וְגַם פְּרִי2')], kind='verse', paragraph=2, starts=True),
        TextLine('three', [Token('three', 'יג.')], kind='verse', box=(.91, .44, .95, .46), paragraph=3),
        TextLine('right3', [Token('right3', 'רֵיחַ')], kind='verse', box=(.64, .44, .90, .46), paragraph=3),
        TextLine('left3', [Token('left3', 'פְּרָחִים')], kind='verse', box=(.22, .44, .42, .46), paragraph=3),
        TextLine('foot', [Token('foot', '* נוֹצָה')], kind='footnote', note='*', paragraph=3),
        TextLine('foot2', [Token('foot2', '2 פֵּרוּשׁ')], kind='footnote', note='2', paragraph=4),
    ], notes=[Note('note', 'הערת הגהה', 'left')]))
    target = tmp_path / 'verse.docx'
    export.export_docx(store, target)
    section, title, subtitle, stanza, second, third = read(target, 'document').iter(W + 'p')
    assert section.find('.//' + W + 'pStyle').get(W + 'val') == 'Heading1'
    assert title.find('.//' + W + 'pStyle').get(W + 'val') == 'Heading2'
    assert subtitle.find('.//' + W + 'pStyle') is None
    styles = read(target, 'styles')
    assert styles.find(f'.//{W}style[@{W}styleId="Heading2"]//{W}outlineLvl').get(W + 'val') == '1'

    def verse_text(para):
        return ''.join(node.text or '' if node.tag == W + 't' else '\n' if node.tag == W + 'br'
                       else '\t' if node.tag == W + 'tab' and W + 'pos' not in node.attrib else '' for node in para.iter())

    assert verse_text(stanza) == '\tא׳\nיָשַׁב צִפּוֹר*\tעַל הַגָּדֵר\nוּבַגַּן פֶּרַח-\tצָהֹב\nטוֹב .\nגָּדוֹל וְקָרוֹב'
    assert verse_text(second) == '2\nוְגַם פְּרִי2'
    assert verse_text(third) == 'יג. רֵיחַ\tפְּרָחִים'
    for p in (stanza, second):
        assert p.find(f'./{W}pPr/{W}tabs/{W}tab').get(W + 'pos') == '4500'
        assert int(p.find(f'./{W}pPr/{W}spacing').get(W + 'after')) > 0
        assert p.find(f'./{W}pPr/{W}pStyle') is None
        assert len(list(p.iter(W + 'footnoteReference'))) == 1
    assert len(list(stanza.iter(W + 'commentReference'))) == 1
    assert len(list(read(target, 'footnotes').iter(W + 'footnote'))) == 2


@pytest.mark.parametrize('starts', [None, False, True])
def test_verse_stanza_across_pages(tmp_path, starts):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1', 'p2'])
    for p in ('p1', 'p2'):
        store.save_page(Page(p))
    store.save_text(PageText('p1', [TextLine('a', [Token('a', 'עץ-')], kind='verse', box=(.1, .7, .9, .72))]))
    store.save_text(PageText('p2', [
        TextLine('folio', [Token('n', '6')], kind='page_number'),
        TextLine('b', [Token('b', 'הרוח')], kind='verse', box=(.1, .1, .9, .12), starts=starts),
        TextLine('c', [Token('c', 'והגשם')], kind='verse', box=(.1, .13, .9, .15)),
    ]))
    target = tmp_path / 'verse.docx'
    export.export_docx(store, target)
    doc = read(target, 'document')
    assert len(list(doc.iter(W + 'p'))) == (1 if starts is False else 2)
    assert len(list(doc.iter(W + 'br'))) == (2 if starts is False else 1)
    assert ''.join(n.text for n in doc.iter(W + 't')) == 'עץ-[6] הרוחוהגשם'


def test_hyphen_needs_an_intact_word_and_verse_keeps_its_lines(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    store.save_text(PageText('p1', [
        TextLine('a', [Token('a', 'שלום-')]),
        TextLine('blank-spacing', [Token('blank-1', '', by='user')]),
        TextLine('b', [Token('b', 'הקורא')]),
        TextLine('c', [Token('c', 'מח-')], paragraph=1),
        TextLine('blank-split-word', [Token('blank-2', '', by='user')], paragraph=1),
        TextLine('d', [Token('d', 'ברת.')], paragraph=1),
        TextLine('blank-paragraph', [Token('blank-3', '', by='user')], paragraph=5),
        TextLine('e', [Token('e', 'מחברת')], paragraph=2),
        TextLine('f', [Token('f', 'מח-')], kind='verse', paragraph=3),
        TextLine('blank-verse', [], kind='verse', paragraph=3),
        TextLine('g', [Token('g', 'ברת')], kind='verse', paragraph=3),
        TextLine('h', [Token('h', 'מח-', by='user')], paragraph=4),
        TextLine('i', [Token('i', 'ברת.')], paragraph=4),
    ]))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    doc = read(target, 'document')
    paragraphs = list(doc.iter(W + 'p'))
    assert [''.join(t.text for t in p.iter(W + 't')) for p in paragraphs] == [
        'שלום- הקורא', 'מחברת.', 'מחברת', 'מח-ברת', 'מח- ברת.',
    ]
    assert len(list(paragraphs[3].iter(W + 'br'))) == 1
    highlighted = [r.find(W + 't').text for r in doc.iter(W + 'r') if r.find('.//' + W + 'highlight') is not None]
    assert highlighted == ['שלום-']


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


@pytest.mark.parametrize(('word', 'note', 'anchored', 'left'), [
    ('שם*,', '* במפות הישנות', True, 'במפות הישנות'),
    ('אמר.1', '1) ראו להלן', True, 'ראו להלן'),
    ('1492', '1 ראו להלן', False, '1 ראו להלן'),
    ('שם**', '* במפות', False, '* במפות'),
])
def test_a_line_marked_as_a_footnote_by_hand_finds_its_word(tmp_path, word, note, anchored, left):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    page = PageText('p1', [TextLine('a', [Token('w', word), Token('x', 'והלך')]), TextLine('f', [Token('f', note)])])
    store.save_text(editing.apply(page, {'do': 'kind', 'line': 'f', 'kind': 'footnote'}))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    runs = list(read(target, 'document').iter(W + 'r'))
    place = next(i for i, run in enumerate(runs) if run.find(W + 'footnoteReference') is not None)
    after = ''.join(node.text or '' for run in runs[place + 1:] for node in run.iter(W + 't'))
    assert ('והלך' in after) is anchored
    assert ''.join(node.text or '' for node in read(target, 'footnotes').iter(W + 't')).strip() == left



@pytest.mark.parametrize('owner', ['.~lock.chapter.docx#', '~$apter.docx', '~$chapter.docx'])
def test_export_preserves_document_with_editor_lock(tmp_path, owner):
    store = Store.create(tmp_path, 'Invented book')
    target = tmp_path / 'chapter.docx'
    target.write_bytes(b'Existing document')
    lock = tmp_path / owner
    lock.touch()

    with pytest.raises(PartError, match='file_open'):
        export.export_docx(store, target)

    assert target.read_bytes() == b'Existing document'
    assert lock.is_file()
    alternate = tmp_path / 'chapter-corrected.docx'
    export.export_docx(store, alternate)
    assert zipfile.is_zipfile(alternate)
    lock.unlink()
    export.export_docx(store, target)
    assert zipfile.is_zipfile(target)
