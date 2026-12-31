"""Conservative recognition of ordinary text inside a single closed rule."""
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.export import _frames, export_docx
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def row(i, left, right):
    y = .23 + .035 * i
    return TextLine(str(i), [Token(str(i), 'מילים בשורה')], box=(left, y, right, y + .02), paragraph=1)


def scan(path, kind='closed'):
    image = Image.new('L', (800, 1000), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((120, 200, 680, 350), outline=0, width=3)
    if kind == 'open':
        draw.line((120, 220, 120, 325), fill=255, width=7)
    if kind == 'grid':
        draw.line((120, 280, 680, 280), fill=0, width=3)
    image.save(path)


@pytest.mark.parametrize('kind', ['open', 'grid', 'outside', 'ambiguous', 'two columns', 'heading', 'missing'])
def test_doubt_leaves_the_text_alone(tmp_path, kind):
    path = tmp_path / 'page.png'
    if kind != 'missing':
        scan(path, kind)
    lines = [row(1, .35, .65)]
    if kind == 'outside':
        lines.append(row(2, .1, .7))
    if kind == 'ambiguous':
        lines = [row(1, .2, .8)]
    if kind == 'two columns':
        lines.append(row(1, .18, .3))
    if kind == 'heading':
        lines[0].kind = 'heading'
    assert _frames.find(path, lines, [], []) == []


@pytest.mark.parametrize('alignment,edges', [
    ('center', [(.35, .65)]), ('start', [(.5, .8), (.35, .8)]), ('both', [(.2, .8), (.2, .8), (.4, .8)])])
def test_word_frame_contains_editable_text_in_its_own_paragraph(tmp_path, alignment, edges):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [row(i, *edge) for i, edge in enumerate(edges)]
    before, after = row(-5, .1, .9), row(6, .1, .9)
    store.save_text(PageText('p1', [before, *lines, after]))
    scan(store.scan('p1'))
    for name, options in [('on', {}), ('off', {'frame_text': False})]:
        target = tmp_path / (name + '.docx')
        export_docx(store, target, preset='ben-yehuda', **options)
        with ZipFile(target) as archive:
            doc = ET.fromstring(archive.read('word/document.xml'))
        assert ''.join(doc.itertext()).count('מילים בשורה') == len(lines) + 2
        cells = list(doc.iter(W + 'tc'))
        if name == 'on':
            assert len(cells) == 1 and ''.join(cells[0].itertext()).count('מילים בשורה') == len(lines)
            assert cells[0].find('.//' + W + 'jc').get(W + 'val') == alignment
            rules = doc.find('.//' + W + 'tblBorders')
            assert all(rules.find(W + side) is not None for side in ('top', 'bottom', 'left', 'right'))
        else:
            assert not cells


def misread(i, top, by='draft'):
    """A rule of the frame, read as letters."""
    return TextLine(str(i), [Token(str(i), 'ווהוו', by=by)], box=(.15, top - .004, .85, top + .006), paragraph=i)


@pytest.mark.parametrize('edges', [(.2,), (.35,), (.2, .35)])
def test_a_rule_read_as_letters_is_no_text(tmp_path, edges):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [misread(90, .2)] if .2 in edges else []
    lines += [row(1, .35, .65), row(2, .4, .6)] + ([misread(91, .35)] if .35 in edges else [])
    store.save_text(PageText('p1', [row(-5, .1, .9), *lines, row(6, .1, .9)]))
    scan(store.scan('p1'))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'out.docx') as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    text = ''.join(doc.itertext())
    assert 'ווהוו' not in text and text.count('מילים בשורה') == 4
    cell, = doc.iter(W + 'tc')
    assert ''.join(cell.itertext()).count('מילים בשורה') == 2


@pytest.mark.parametrize('kind', ['crossing', 'touching', 'outside', 'user'])
def test_letters_at_the_edge_are_never_taken_for_the_rule(tmp_path, kind):
    path = tmp_path / 'page.png'
    scan(path)
    with Image.open(path) as image:
        image.load()
    draw, top = ImageDraw.Draw(image), {'crossing': 190, 'touching': 201, 'outside': 188}.get(kind)
    for x in range(300, 480, 20) if top else ():
        draw.line((x, top, x, top + 10), fill=60, width=3)
    image.save(path)
    line = misread(90, .2, 'user' if kind == 'user' else 'draft')
    assert _frames.find(path, [line, row(1, .35, .65)], [], []) == []


def test_a_row_of_text_close_to_the_rule_stays(tmp_path):
    path = tmp_path / 'page.png'
    scan(path)
    with Image.open(path) as image:
        image.load()
    draw = ImageDraw.Draw(image)
    for x in range(300, 500, 20):
        draw.line((x, 209, x, 225), fill=0, width=3)
    image.save(path)
    near = TextLine('near', [Token('near', 'קרוב לקו')], box=(.37, .207, .62, .227), paragraph=1)
    assert _frames.find(path, [near, row(1, .35, .65)], [], []) == [([0, 1], 'center', [])]
    assert _frames.find(path, [misread(90, .2), near, row(1, .35, .65)], [], []) == [([1, 2], 'center', [0])]


def test_full_rows_in_a_frame_are_one_paragraph(tmp_path):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [row(0, .2, .8), row(1, .2, .8), row(2, .4, .8)]
    for number, line in enumerate(lines):
        line.paragraph = number
    store.save_text(PageText('p1', lines))
    scan(store.scan('p1'))
    export_docx(store, tmp_path / 'out.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'out.docx') as archive:
        cell, = ET.fromstring(archive.read('word/document.xml')).iter(W + 'tc')
    assert len(list(cell.iter(W + 'p'))) == 1 and ''.join(cell.itertext()).count('מילים בשורה') == 3


def test_picture_or_table_takes_precedence(tmp_path):
    from types import SimpleNamespace

    path = tmp_path / 'page.png'
    scan(path)
    lines = [row(1, .35, .65)]
    picture = SimpleNamespace(x=(.1, .45), y=.1, end=.3)
    grid = SimpleNamespace(box=(.1, .1, .45, .3))
    assert _frames.find(path, lines, [picture], []) == []
    assert _frames.find(path, lines, [], [grid]) == []


@pytest.mark.parametrize('kind', ['text', 'verse'])
def test_a_centred_frame_keeps_each_printed_row_even_in_one_paragraph(tmp_path, kind):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [row(0, .35, .65), row(1, .4, .6), row(2, .38, .62)]
    for i, line in enumerate(lines):
        line.kind = kind
        line.tokens[0].text = f'שורה {i}'
    store.save_text(PageText('p1', [row(-5, .1, .9), *lines, row(6, .1, .9)]))
    scan(store.scan('p1'))
    export_docx(store, tmp_path / 'book.docx', preset='ben-yehuda')
    with ZipFile(tmp_path / 'book.docx') as archive:
        root = ET.fromstring(archive.read('word/document.xml'))
    cell, = root.iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert [''.join(p.itertext()) for p in paragraphs] == [line.text for line in lines]
    assert all(p.find('.//' + W + 'jc').get(W + 'val') == 'center' for p in paragraphs)


def test_marked_passage_is_one_editable_cell_even_without_a_measurable_rule(tmp_path, monkeypatch):
    from heocr_proofreader import editing
    from heocr_proofreader.export import _emphasis

    store = Store.create(tmp_path, 'מחברת הגן')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    lines = [TextLine(str(i), [Token(str(i), s)]) for i, s in enumerate(
        ('לפני המסגרת.', 'בגינה', 'נפתח **שער', 'חדש** מחר', 'שלכת', 'אחרי המסגרת.'))]
    text = editing.apply(PageText('p1', lines), {'do': 'frame', 'lines': ['4', '3', '1', '2'], 'align': 'start'})
    text = editing.apply(text, {'do': 'frame', 'lines': ['1'], 'align': 'center'})
    store.save_text(text)
    monkeypatch.setattr(_emphasis, 'styles', lambda scan, lines: {'4': (False, True)})
    target = tmp_path / 'marked.docx'
    export_docx(store, target, preset='ben-yehuda')
    with ZipFile(target) as archive:
        doc = ET.fromstring(archive.read('word/document.xml'))
    cell, = doc.iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert [''.join(p.itertext()) for p in paragraphs] == ['בגינה', 'נפתח שער', 'חדש מחר', 'שלכת']
    assert [p.find(f'{W}pPr/{W}jc').get(W + 'val') for p in paragraphs] == ['center', 'start', 'start', 'start']
    assert all(p.find(f'{W}pPr/{W}bidi') is not None for p in paragraphs)
    assert [''.join(r.itertext()).strip() for r in cell.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['שער', 'חדש']
    assert paragraphs[-1].find('.//' + W + 'i') is not None
    assert len(list(doc.iter(W + 'tblBorders'))) == 1 and not list(doc.iter(W + 'drawing'))
    assert ''.join(doc.itertext()).count('המסגרת') == 2


@pytest.mark.parametrize('kind', ['text', 'verse'])
def test_frame_alone_on_a_page_keeps_bold_across_centred_rows(tmp_path, kind):
    store = Store.create(tmp_path, 'כרזה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    scan(store.scan('p1'))
    lines = [row(0, .35, .65), row(1, .4, .6), row(2, .38, .62)]
    for line, value in zip(lines, ('מחר **בחצר', 'נפתח** שער', 'כולם מוזמנים')):
        line.kind = kind
        line.tokens[0].text = value
    store.save_text(PageText('p1', lines))
    target = tmp_path / 'notice.docx'
    export_docx(store, target, preset='ben-yehuda')
    with ZipFile(target) as archive:
        cell, = ET.fromstring(archive.read('word/document.xml')).iter(W + 'tc')
    paragraphs = cell.findall(W + 'p')
    assert [''.join(p.itertext()) for p in paragraphs] == ['מחר בחצר', 'נפתח שער', 'כולם מוזמנים']
    assert all(p.find('.//' + W + 'jc').get(W + 'val') == 'center' for p in paragraphs)
    assert [''.join(r.itertext()) for r in cell.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['בחצר', 'נפתח']
