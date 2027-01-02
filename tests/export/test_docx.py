import zipfile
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
    body = ''.join(e.text or '' for e in doc.iter(W + 't') if e.text != '\u200b')
    foot = ''.join('*' if e.tag == W + 'footnoteRef' else e.text or ''
                   for e in read(target, 'footnotes').iter() if e.tag in (W + 'footnoteRef', W + 't'))
    for page, lines in truth().items():
        for line in lines:
            if line.kind not in ('running_head', 'page_number'):
                haystack = foot if line.kind == 'footnote' else body
                for word in line.words:
                    assert word.text in haystack
    shown = [word.text for lines in truth().values() for line in lines if line.kind != 'footnote' for word in line.words]
    serialized = ' '.join(''.join((node.text or '') if node.tag == W + 't' and node.text != '\u200b'
                                 else ' ' if node.tag == W + 'br' else ''
                                 for node in para.iter()) for para in doc.iter(W + 'p'))
    assert serialized.split() == shown
    assert doc.find('.//' + W + 'pStyle').get(W + 'val') == 'Heading1'
    verses = [p for p in doc.iter(W + 'p') if p.find('.//' + W + 'br') is not None]
    assert len(verses) == 2 and all(len(p.findall('.//' + W + 'br')) == 3 for p in verses)
    refs = [list(r)[1:] for r in doc.iter(W + 'r') if r.find(W + 'footnoteReference') is not None]
    assert len(refs) == 1
    reference, mark = refs[0]
    assert reference.get(W + 'customMarkFollows') == '1'
    assert mark.tag == W + 't' and mark.text == '\u200b'
    assert [node.text for link in doc.iter(W + 'hyperlink') for node in link.iter(W + 't')] == ['*']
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
    assert len(paragraphs) == 3
    first, unmatched, folio = [''.join(node.text or '' for node in p.iter(W + 't')) for p in paragraphs]
    assert first == 'לפני כן מִלָּה-5שלמה (Latin 123) מִלָּהשלמה'
    assert len(list(paragraphs[0].iter(W + 'br'))) == 2
    assert unmatched == 'הערת שוליים' and folio == '6'
    assert doc.find('.//' + W + 'footnoteReference') is None
    assert list(read(path, 'footnotes')) == []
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
    ('והנה', None, .90, 'text', None, True),  # no measure: a sentence that has not ended goes on
    ('והנה.', None, .90, 'text', None, False),
    ('והנה', .10, .88, 'text', None, False),
    ('והנה', .10, None, 'text', None, True),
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
        TextLine('right', [Token('right', 'יָשַׁב צִפּוֹר*')], kind='verse', box=(.62, .241, .90, .261), paragraph=1),
        TextLine('left', [Token('left', 'עַל הַגָּדֵר')], kind='verse', box=(.12, .24, .40, .26), paragraph=1),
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
        return ''.join(node.text or '' if node.tag == W + 't' and node.text != '\u200b' else '\n' if node.tag == W + 'br'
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
    assert len(list(doc.iter(W + 'p'))) == (1 if starts is False else 3)
    assert len(list(doc.iter(W + 'br'))) == (3 if starts is False else 1)
    assert ''.join(n.text for n in doc.iter(W + 't')) == 'עץ-6הרוחוהגשם'


def test_hyphens_and_verse_line_breaks_are_kept(tmp_path):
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
        'שלום- הקורא', 'מח- ברת.', 'מחברת', 'מח-ברת', 'מח- ברת.',
    ]
    assert len(list(paragraphs[3].iter(W + 'br'))) == 1


def test_keep_running_heads_and_their_anchored_comments(tmp_path):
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
    assert all(line.text in body for line in page.lines if line.kind == 'running_head')
    assert len(list(doc.iter(W + 'commentReference'))) == 3
    comments = list(read(target, 'comments').iter(W + 'comment'))
    assert [''.join(n.text for n in c.iter(W + 't')) for c in comments] == [
        'הערה בכותרת', 'הערה בשוליים', 'הערה במספר',
    ]


@pytest.mark.parametrize(('word', 'note', 'anchored'), [
    ('שם*,', '* במפות הישנות', True),
    ('אמר.1', '1) ראו להלן', True),
    ('1492', '1 ראו להלן', False),
    ('שם**', '* במפות', False),
])
def test_a_line_marked_as_a_footnote_by_hand_needs_its_word(tmp_path, word, note, anchored):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    page = PageText('p1', [TextLine('a', [Token('w', word), Token('x', 'והלך')]), TextLine('f', [Token('f', note)])])
    store.save_text(editing.apply(page, {'do': 'kind', 'line': 'f', 'kind': 'footnote'}))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    runs = list(read(target, 'document').iter(W + 'r'))
    refs = [i for i, run in enumerate(runs) if run.find(W + 'footnoteReference') is not None]
    assert len(refs) == int(anchored)
    if anchored:
        assert 'והלך' in ''.join(node.text or '' for run in runs[refs[0] + 1:] for node in run.iter(W + 't'))
        assert ''.join(node.text or '' for node in read(target, 'footnotes').iter(W + 't')) == note
    else:
        assert not list(read(target, 'footnotes'))
        assert note in ''.join(node.text or '' for run in runs for node in run.iter(W + 't'))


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


def test_a_year_at_the_start_of_a_continuation_is_not_a_note(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p'])
    store.save_page(Page('p'))
    store.save_text(PageText('p', [
        TextLine('body', [Token('w', 'הלך בשנת 1820¹) ושב אל ביתו.')]),
        TextLine('foot', [Token('f', '1) הנה הסיפור כולו')], kind='footnote', paragraph=1),
        TextLine('year', [Token('y', '1796, ואז חזר.')], kind='footnote', paragraph=1, note='7'),
        TextLine('folio', [Token('n', '12')], kind='page_number'),
    ]))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    doc, feet = (read(target, name) for name in ('document', 'footnotes'))
    assert len(list(doc.iter(W + 'footnoteReference'))) == len(feet) == 1
    assert [n.text for n in feet.iter(W + 't')] == ['1) הנה הסיפור כולו', '1796, ואז חזר.']
    runs = [n.text for n in doc.iter(W + 't')]
    assert runs == ['הלך בשנת 1820', '\u200b', '¹', ') ושב אל ביתו.', '12']


def test_unmatched_rows_do_not_leave_their_place(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p'])
    store.save_page(Page('p'))
    store.save_text(PageText('p', [
        TextLine('body', [Token('w', 'כבר אמרתי 4) בתחילה')]),
        TextLine('middle', [Token('m', '4) אל תלך הלילה')], kind='footnote', note='4)'),
        TextLine('after', [Token('a', 'ענה ואמר שיעמוד כאן')]),
        TextLine('last', [Token('l', '1796, מעולם לא נודע הדבר')], kind='footnote', note='1'),
    ]))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    assert not list(read(target, 'footnotes'))
    doc = read(target, 'document')
    assert [n.text for n in doc.iter(W + 't')] == [
        'כבר אמרתי 4) בתחילה', '4) אל תלך הלילה', 'ענה ואמר שיעמוד כאן', '1796, מעולם לא נודע הדבר',
    ]


def test_standalone_and_inline_speaker_cues(tmp_path):
    store = Store.create(tmp_path, 'מחזה')
    store.change_book(pages=['p'])
    store.save_page(Page('p'))
    store.save_text(PageText('p', [
        TextLine('cue1', [Token('one', 'שומר'), Token('two', 'א'), Token('stage', '(בשקט)')],
                 box=(.35, .20, .65, .22)),
        TextLine('say1', [Token('say1', 'שמעתי קול מעבר לדלת ולא מצאתי דבר')], box=(.10, .23, .90, .25)),
        TextLine('cue2', [Token('cue2', 'השכנה')], box=(.42, .28, .58, .30)),
        TextLine('say2', [Token('say2', 'הקול נשמע לא רחוק מפתח הבית')], box=(.10, .31, .90, .33)),
        TextLine('inline', [Token('inline', 'שומר ב: מחר נחזור לכאן')], paragraph=1),
    ]))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    first, second, inline = list(read(target, 'document').iter(W + 'p'))
    assert [n.text for n in first.iter(W + 't')] == ['שומר א', ' (בשקט)', 'שמעתי קול מעבר לדלת ולא מצאתי דבר']
    assert [n.text for n in second.iter(W + 't')] == ['השכנה', 'הקול נשמע לא רחוק מפתח הבית']
    assert all(len(list(para.iter(W + 'br'))) == 1 for para in (first, second))
    assert [n.text for n in inline.iter(W + 't')] == ['שומר ב:', ' מחר נחזור לכאן']
    assert list(inline.iter(W + 'br')) == []


def test_numbered_verse_keeps_printed_rows_from_a_prose_draft(tmp_path):
    store = Store.create(tmp_path, 'שירים')
    store.change_book(pages=['p'])
    store.save_page(Page('p'))
    folio = TextLine('folio', [Token('folio', '12')], box=(.47, .04, .53, .057))
    lines = [folio]
    expected = []
    for i in range(3):
        top = .105 + .21 * i
        label = str(i + 3)
        lines.append(TextLine(label, [Token(label, label)], box=(.48, top, .51, top + .022)))
        words = ('הַסִּירָה חָזְרָה לַחוֹף', 'וְהָרוּחַ עָבְרָה בַּגַּן', 'הַיָּרֵחַ עָלָה מֵעַל הַיָּם')
        for j, text in enumerate(words):
            y = top + .035 * (j + 1)
            uid = f'{i}-{j}'
            lines.append(TextLine(uid, [Token(uid, text)], box=(.2 + .05 * j, y, .89 - .04 * (j % 2), y + .025)))
        expected.append([label, *words])
    store.save_text(PageText('p', lines))
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    folio, *stanzas = list(read(target, 'document').iter(W + 'p'))
    assert [n.text for n in folio.iter(W + 't')] == ['12']
    assert len(stanzas) == 3
    for paragraph, words in zip(stanzas, expected):
        assert [n.text for n in paragraph.iter(W + 't')] == words
        assert len(list(paragraph.iter(W + 'br'))) == 3


def test_notes_without_a_place_stay_out_of_a_paragraph_that_goes_on_overleaf(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1', 'p2'])
    for page in ('p1', 'p2'):
        store.save_page(Page(page, state='done'))
    store.save_text(PageText('p1', [
        TextLine('a', [Token('a', 'הסירה יצאה')], box=(.1, .1, .9, .2), paragraph=1),
        TextLine('b', [Token('b', 'אל לב')], box=(.1, .2, .9, .3), paragraph=1),
        TextLine('n1', [Token('n1', 'שם האי')], kind='footnote', paragraph=2),
        TextLine('n2', [Token('n2', 'בלשון הדייגים')], kind='footnote', paragraph=2),
        TextLine('n3', [Token('n3', 'כתב יד')], kind='footnote', paragraph=3),
        TextLine('f', [Token('f', '8')], kind='page_number', paragraph=4),
    ]))
    store.save_text(PageText('p2', [
        TextLine('h', [Token('h', 'דרך הים')], kind='running_head', paragraph=0),
        TextLine('c', [Token('c', 'הים')], box=(.1, .1, .9, .2), starts=False, paragraph=1),
        TextLine('d', [Token('d', 'ושבה')], box=(.1, .2, .9, .3), paragraph=1),
        TextLine('e', [Token('e', 'מחר')], box=(.1, .3, .9, .4), paragraph=2),
    ]))
    export.export_docx(store, tmp_path / 'book.docx')
    paragraphs = [' '.join(node.text.strip() for node in p.iter(W + 't') if node.text.strip())
                  for p in read(tmp_path / 'book.docx', 'document').iter(W + 'p')]
    assert paragraphs == ['הסירה יצאה אל לב 8 דרך הים הים ושבה', 'שם האי בלשון הדייגים', 'כתב יד', 'מחר']


def test_raised_numbers_link_the_text_to_its_notes_even_two_in_one_row(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    store.save_text(PageText('p1', [
        TextLine('a', [Token('a', 'הסירה'), Token('m1', '¹)!"'), Token('b', 'יצאה'), Token('m2', '²).')], paragraph=1),
        TextLine('n', [Token('n1', '¹)'), Token('c', 'שם.'), Token('n2', '²)'), Token('d', 'כתב')], kind='footnote', paragraph=2),
        TextLine('o', [Token('e', 'יד')], kind='footnote', paragraph=2),
    ]))
    export.export_docx(store, tmp_path / 'book.docx')
    notes = [''.join(node.text or '' if node.tag == W + 't' else ' ' for node in note.iter() if node.tag in (W + 't', W + 'br')).replace('​', '')
             for note in read(tmp_path / 'book.docx', 'footnotes').iter(W + 'footnote')]
    assert [' '.join(note.split()) for note in notes] == ['¹) שם.', '²) כתב יד']
    assert len(list(read(tmp_path / 'book.docx', 'document').iter(W + 'footnoteReference'))) == 2
