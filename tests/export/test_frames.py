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


def test_picture_or_table_takes_precedence(tmp_path):
    from types import SimpleNamespace

    path = tmp_path / 'page.png'
    scan(path)
    lines = [row(1, .35, .65)]
    picture = SimpleNamespace(x=(.1, .45), y=.1, end=.3)
    grid = SimpleNamespace(box=(.1, .1, .45, .3))
    assert _frames.find(path, lines, [picture], []) == []
    assert _frames.find(path, lines, [], [grid]) == []
