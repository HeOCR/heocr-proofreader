"""Invented prints with a straight black frame on light paper."""
from io import BytesIO

import numpy as np
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.export import _deskew, _figures


def print_on_paper(angle, margin=10):
    image = Image.new('RGB', (640, 320), '#8ad5dc')
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 639, 319), outline='black', width=4)
    draw.line((20, 30, 580, 270), fill='black', width=2)
    tilted = image.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor='white')
    paper = Image.new('RGB', (tilted.width + 2 * margin, tilted.height + 2 * margin), 'white')
    paper.paste(tilted, (margin, margin))
    return paper


@pytest.mark.parametrize('angle', [-4.8, -.6, 1.8, 3.4])
def test_level_frame_and_complete_corners(tmp_path, angle):
    scan = tmp_path / 'scan.png'
    print_on_paper(angle).save(scan)
    original = scan.read_bytes()
    box = (0, 0, 1, 1)
    raw, size = _figures.crop(scan, box)
    jpeg, (w, h) = _figures.crop(scan, box, straighten=True)
    assert scan.read_bytes() == original and jpeg != raw and size != (w, h)
    assert 642 <= w <= 648 and 322 <= h <= 328
    with Image.open(BytesIO(jpeg)) as image:
        ink = np.asarray(image.convert('L')) < 80
    for side in (ink, ink[::-1], ink.T, ink.T[::-1]):
        # A sharp, continuous rule from corner to corner, with only real paper outside it.
        assert side[3:5, 5:-5].all() and not side[0].any()
        edge = side[:, 5:-5].argmax(axis=0)
        assert np.ptp([strip.mean() for strip in np.array_split(edge, 8)]) < 1


@pytest.mark.parametrize('angle', [0, .12, -5.8, 9])
def test_unchanged_jpeg_outside_the_range(tmp_path, angle):
    scan = tmp_path / 'scan.png'
    print_on_paper(angle).save(scan)
    box = (0, 0, 1, 1)
    assert _figures.crop(scan, box, straighten=True) == _figures.crop(scan, box)


def test_insufficient_or_conflicting_evidence():
    assert _deskew.straighten(print_on_paper(2, margin=0)) is None
    assert _deskew.straighten(Image.effect_noise((640, 320), 70)) is None
    interrupted = print_on_paper(2)
    ImageDraw.Draw(interrupted).rectangle((200, 0, 420, 50), fill='white')
    assert _deskew.straighten(interrupted) is None
    outside = print_on_paper(2)
    ImageDraw.Draw(outside).rectangle((4, 4, 10, 10), fill='black')
    assert _deskew.straighten(outside) is None


def test_only_the_embedded_copy_is_straightened(tmp_path):
    from zipfile import ZipFile

    from heocr_proofreader.export import export_docx
    from heocr_proofreader.model import Page, PageText, Picture
    from heocr_proofreader.store import Store

    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    box = (0, 0, 1, 1)
    store.save_text(PageText('p1', pictures=[Picture('pic', box)]))
    scan = store.scan('p1')
    print_on_paper(-2).save(scan, quality=95)
    original = scan.read_bytes()
    for name, options in [('on', {}), ('off', {'straighten_pictures': False})]:
        target = tmp_path / (name + '.docx')
        export_docx(store, target, preset='ben-yehuda', pictures='picture', **options)
        with ZipFile(target) as archive:
            jpeg = archive.read('word/media/image1.jpg')
        assert (jpeg == _figures.crop(scan, box)[0]) == (name == 'off')
        assert scan.read_bytes() == original


def framed_page(kind, angle=2):
    frame = Image.new('L', (700, 560), 255)
    draw = ImageDraw.Draw(frame)
    draw.rectangle((0, 0, 699, 559), outline=0, width=6)
    if kind in ('boat', 'gap', 'map'):
        draw.polygon([(83, 391), (622, 391), (553, 475), (139, 475)], outline=0, width=8)
        draw.line((340, 62, 340, 390), fill=0, width=8)
        draw.polygon([(357, 78), (357, 356), (595, 356)], outline=0, width=8)
        draw.polygon([(319, 125), (319, 354), (116, 354)], outline=0, width=8)
    if kind in ('table', 'form', 'map'):
        draw.line((0, 352, 699, 352), fill=0, width=6)
        draw.line((341, 0, 341, 352 if kind == 'form' else 559), fill=0, width=6)
    if kind == 'form':
        draw.line((100, 420, 599, 420), fill=0, width=3)
    if kind == 'gap':
        draw.rectangle((310, 0, 369, 12), fill=255)
    tilted = frame.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=255)
    page = Image.new('L', (1120, 1480), 255)
    page.paste(tilted, ((page.width - tilted.width) // 2, 329))
    return page


@pytest.mark.parametrize('kind', ['boat', 'gap', 'table', 'form', 'map', 'border'])
def test_framed_drawing_needs_more_than_empty_cells(tmp_path, kind):
    from heocr_proofreader import tables
    from heocr_proofreader.export import _benyehuda
    from heocr_proofreader.model import PageText, TextLine, Token

    page = framed_page(kind)
    scan = tmp_path / 'scan.png'
    page.save(scan)
    original = scan.read_bytes()
    ruled = tables.find(page)
    figures = _benyehuda._page_figures(scan, PageText('p'), ruled, straighten=True)
    if kind == 'border':
        assert not figures
        return
    assert len(ruled) == len(figures) == 1
    figure, = figures
    if kind in ('table', 'form', 'map'):
        assert figure.table
        assert figure.image == _benyehuda._page_figures(scan, PageText('p'), ruled)[0].image
        return
    assert not figure.table and 702 <= figure.size[0] <= 706 and 562 <= figure.size[1] <= 566
    assert scan.read_bytes() == original
    mark, = _benyehuda._page_figures(scan, PageText('p'), ruled, cut=False)
    assert not mark.table and not mark.image
    line = TextLine('a', [Token('b', 'מקום')], box=(.25, .3, .35, .35))
    assert not _figures._framed_drawings(scan, [line], ruled)


@pytest.mark.parametrize('angle', [-2, 2])
def test_gap_with_ink_behind_it_and_a_conflicting_side(angle):
    def frame(conflict):
        piece = Image.new('L', (760, 620), 255)
        draw = ImageDraw.Draw(piece)
        draw.line([(30, 30), (30, 589), (729, 589), (729, 42 if conflict else 30)], fill=0, width=6)
        draw.line((30, 30, 729, 42 if conflict else 30), fill=0, width=6)
        draw.rectangle((350, 18, 409, 52), fill=255)
        for x in range(70, 580, 17):
            draw.line((x, 72, x + 96, 550), fill=0, width=4)
        return piece.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=255)

    corrected = _deskew.straighten(frame(False))
    assert corrected is not None
    assert 705 <= corrected.width <= 714 and 562 <= corrected.height <= 574
    assert _deskew.straighten(frame(True)) is None


@pytest.mark.parametrize('angle', [-2, 2])
@pytest.mark.parametrize('gap', [145, 499])
def test_gap_over_an_end_sample_uses_the_other_sides_only_as_a_hint(angle, gap):
    def drawing(conflict=False, solid=False):
        frame = Image.new('L', (700, 560), 255)
        draw = ImageDraw.Draw(frame)
        draw.line([(0, 0), (0, 559), (699, 559), (699, 0)], fill=0, width=6)
        draw.line((0, 0, 699, 13 if conflict else 0), fill=0, width=6)
        if solid:
            draw.rectangle((0, 0, 699, 559), fill=0)
        draw.rectangle((gap, 0, gap + 59, 17), fill=255)
        for x in range(53, 527, 18):
            draw.line((x, 61, x + 110, 495), fill=0, width=4)
        tilted = frame.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=255)
        paper = Image.new('L', (tilted.width + 12, tilted.height + 14), 255)
        paper.paste(tilted, (6, 7))
        return paper

    fixed = _deskew.straighten(drawing())
    assert fixed is not None and 702 <= fixed.width <= 707 and 562 <= fixed.height <= 567
    assert _deskew.straighten(drawing(conflict=True)) is None
    assert _deskew.straighten(drawing(solid=True)) is None
