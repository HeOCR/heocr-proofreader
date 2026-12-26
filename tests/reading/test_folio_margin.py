import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import deciding, reading
from heocr_proofreader.model import Line, Reading, Weights, Word, reading_from_text


@pytest.mark.parametrize('crop_text', ['17', ''])
def test_dashed_folio_missed_by_page_ocr_has_a_place_for_the_cloud(crop_text):
    body = [
        Line([Word(word) for word in 'הרוח נשבה בסמטה ליד השער'.split()], box=(.19, y, .84, y + .027))
        for y in (.15, .19, .23, .27)
    ]
    with Image.new('L', (600, 800), 246) as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((242, 76, 262, 78), fill=28)
        draw.rectangle((316, 76, 337, 78), fill=28)
        draw.line((282, 65, 282, 83), fill=25, width=4)
        draw.line([(294, 65), (304, 65), (297, 83)], fill=25, width=4)

        def recognize(crops):
            assert len(crops) == 1 and crops[0].width < 95
            return [crop_text]

        lines = reading.layout(body, scan, recognize=recognize)
    assert lines[0].kind == 'page_number' and lines[0].text == crop_text
    local = Reading('heocr', 'heocr', lines=lines)
    cloud = reading_from_text('— 17 —\n' + '\n'.join(line.text for line in lines[1:]), 'gemini', 'gemini')
    out = deciding.decide('p', {local.reader: local, cloud.reader: cloud}, 'old', Weights())
    assert out.lines[0].kind == 'page_number' and '17' in out.lines[0].text
    assert out.lines[0].tokens[0].box is not None
    assert all(line.text == body[1].text for line in out.lines[1:])


def _page_with_disc(ground, digits, corner=(278, 740)):
    scan = Image.new('RGB', (600, 800), (250, 250, 246))
    draw = ImageDraw.Draw(scan)
    left, top = corner
    draw.ellipse((left, top, left + 44, top + 44), fill=ground)
    draw.line((left + 17, top + 13, left + 17, top + 31), fill=digits, width=4)
    draw.line([(left + 23, top + 14), (left + 32, top + 14), (left + 26, top + 31)], fill=digits, width=4)
    return scan


def _body():
    return [Line([Word(word) for word in 'הרוח נשבה בסמטה ליד השער'.split()], box=(.19, y, .84, y + .027)) for y in (.15, .19, .23, .27)]


@pytest.mark.parametrize('ground, digits', [((110, 120, 170), (25, 25, 30)), ((60, 70, 120), (250, 250, 250)), ((150, 160, 195), (25, 25, 30))])
@pytest.mark.parametrize('corner', [(278, 740), (30, 740), (278, 12)])
def test_a_page_number_on_a_disc(ground, digits, corner):
    def recognize(crops):
        crop, = crops
        gray = crop.convert('L')
        assert gray.getpixel((0, 0)) == 255 and gray.histogram()[0] > 0  # black on white, whatever the colours on the scan
        return ['17']

    with _page_with_disc(ground, digits, corner) as scan:
        lines = reading.layout(_body(), scan, recognize=recognize)
    number, = (line for line in lines if line.kind == 'page_number')
    assert number.text == '17' and len(lines) == 5 and (lines[0] if corner[1] < 100 else lines[-1]) is number


def test_a_disc_without_a_number_is_none():
    with _page_with_disc((110, 120, 170), (110, 120, 170)) as scan:
        assert all(line.kind != 'page_number' for line in reading.layout(_body(), scan, recognize=lambda crops: ['17'] * len(crops)))
    with _page_with_disc((110, 120, 170), (25, 25, 30)) as scan:  # a sign that is not a number
        assert all(line.kind != 'page_number' for line in reading.layout(_body(), scan, recognize=lambda crops: [''] * len(crops)))
