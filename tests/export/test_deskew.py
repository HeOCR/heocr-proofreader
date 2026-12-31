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
