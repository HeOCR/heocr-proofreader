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


def _row(text, y, left=.19, right=.84, kind='text'):
    return Line([Word(word) for word in text.split()], kind, (left, y, right, y + .022))


def _foot(last, number, left, right):
    """A page whose text ends in the middle of the scan, with a number right under the last row."""
    rows = [_row('הרוח נשבה בסמטה ליד השער', .40 + .025 * i) for i in range(6)]
    return [*rows, _row(last, .55), _row(number, .575, left, right)]


@pytest.mark.parametrize('last, number, left, right, found', [
    ('הסירה חזרה אל המזח ובלתי-', '8', .81, .84, True),  # the word goes on overleaf, not in a number
    ('הסירה חזרה אל המזח ובלתי־', '18', .80, .84, True),
    ('הסירה חזרה אל המזח לפני', '8', .19, .22, True),  # no paragraph ends at the left
    ('הסירה חזרה אל המזח ב-', '8', .81, .84, False),  # "ב-8"
    ('הסירה חזרה אל המזח בשנת', '1948', .78, .84, False),
    ('הסירה חזרה אל המזח בשעה', '8', .81, .84, False),
])
def test_a_number_right_under_the_last_row(last, number, left, right, found):
    with Image.new('L', (900, 1300), 246) as scan:
        lines = reading.layout(_foot(last, number, left, right), scan)
    assert (lines[-1].kind == 'page_number') is found
    assert [line.text for line in lines] == [line.text for line in _foot(last, number, left, right)]


def _decided(first, second, expected=None):
    return deciding.decide('p', {name: Reading(name, 'heocr', lines=lines) for name, lines in (('heocr', first), ('heocr-n2', second))},
                           'modern', Weights(), expected_folio=expected).lines


@pytest.mark.parametrize('misread', ['ל', '5', "ל'"])
def test_a_number_that_one_reader_knows_high_on_the_page_is_no_text(misread):
    last = 'הסירה חזרה אל המזח לפני'
    known, other = _foot(last, '5', .19, .22), _foot('הסירה חזרה אל המזה לפני', misread, .19, .22)  # they differ in the row above it too
    for line in known + other:
        line.words = reading.spread_words(line.text, line.box)
    known[-1].kind = 'page_number'
    out = _decided(other, known)
    assert [line.kind for line in out] == ['text'] * 7 + ['page_number'] and len(out[-2].tokens) == len(known[-2].words)


def test_the_pages_beside_it_tell_a_page_number_from_the_last_word():
    rows = lambda: _foot('הסירה חזרה אל המזח בשעה', '8', .81, .84)
    assert _decided(rows(), rows(), 8)[-1].kind == 'page_number'
    for expected in (None, 9):
        assert all(line.kind == 'text' for line in _decided(rows(), rows(), expected))
