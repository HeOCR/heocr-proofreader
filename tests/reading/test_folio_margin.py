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
