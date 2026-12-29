"""The page number is found on the scan, whatever the ordinary reading made of it. All pages here are invented."""
from PIL import Image, ImageDraw, ImageFont
import pytest

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word

W, H = 1000, 1500
FONT = ImageFont.load_default(26)


def row(text, y, left=.10, right=.90, height=.028):
    return Line([Word(word) for word in text.split()], box=(left, y, right, y + height))


def page(first=.12, rows=24, left=.10, right=.90):
    """A scan with letter-like blocks in every row, and the rows a reader would give."""
    scan = Image.new('L', (W, H), 236)
    draw = ImageDraw.Draw(scan)
    lines = []
    for i in range(rows):
        y = first + i * .032
        lines.append(row('השומר הדליק את הפנס וירד אל החוף', y, left, right))
        for word in range(7):
            for letter in range(4):
                x = left * W + (right - left) * W * word / 7 + 24 * letter + 6
                draw.rectangle((x, y * H + 10, x + 15, y * H + 32), outline=25, width=4)
    return scan, draw, lines


def number(draw, text, x, y):
    draw.text((x * W, y * H), text, font=FONT, fill=20, anchor='mt', stroke_width=1)


def reader(text, title=''):
    asked = []

    def recognize(crops):
        asked.append(len(crops))
        return [text, title][:len(crops)]
    recognize.asked = asked
    return recognize


def found(lines):
    return [(line.text, line.kind) for line in lines if line.kind in ('page_number', 'running_head')]


def test_a_number_between_dashes_is_read_again_from_its_own_digits():
    scan, draw, lines = page(first=.075)
    number(draw, '47', .5, .035)
    for x in (430, 540):
        draw.rectangle((x, 61, x + 30, 64), fill=20)
    # The gap to the text is an ordinary one, and the reader took the row for a word.
    out = reading.layout([row('שם ב', .032, .42, .58), *lines], scan, recognize=reader('47'))
    assert found(out) == [('47', 'page_number')] and out[0].kind == 'page_number'
    assert len(out) == len(lines) + 1 and all(line.kind == 'text' for line in out[1:])


@pytest.mark.parametrize('ink, stays', ((198, False), (20, True)))
def test_two_specks_of_one_size_stay_only_when_they_are_dark(ink, stays):
    scan, draw, lines = page(first=.08, rows=25)
    for x, y in ((118, 1426), (110, 1434)):
        draw.rectangle((x, y, x + 3, y + 3), fill=ink)
    speck = row('4', 1420 / H, .105, .127, 22 / H)
    out = reading.layout([*lines, speck], scan)
    assert any(line is speck for line in out) == stays


@pytest.mark.parametrize('ink, want', ((205, '8'), (20, '4')))
def test_a_pale_stain_below_the_text_is_no_page_number(ink, want):
    """The printed number stands right under a row that breaks off in a word. Lower down at the left a stain was read as a 4."""
    scan, draw, lines = page(first=.08, rows=25)
    lines[-1].words[-1] = Word('ובלתי-')
    number(draw, '8', .885, .888)
    draw.text((.12 * W, .945 * H), '4', font=FONT, fill=ink, anchor='mt')
    out = reading.layout([*lines, row('8', .885, .87, .90, .024), row('4', .943, .108, .132, .018)], scan)
    assert found(out) == [(want, 'page_number')]
    assert ('4' in [line.text for line in out]) == (want == '4')


def test_a_number_between_two_ornaments():
    scan, draw, lines = page(first=.10)
    number(draw, '29', .5, .035)
    for x in (425, 553):
        draw.polygon([(x, 61), (x + 12, 54), (x + 22, 61), (x + 12, 68)], fill=20)
    out = reading.layout([row('"553', .033, .42, .58), *lines], scan, recognize=reader('29'))
    assert found(out) == [('29', 'page_number')]


def test_a_number_above_a_short_line_and_the_number_of_a_stanza():
    scan, draw, lines = page(first=.12)
    number(draw, '14', .5, .035)
    draw.rectangle((460, 82, 540, 85), fill=20)
    number(draw, '3', .5, .080)
    out = reading.layout([row('14', .030, .47, .53), row('3', .075, .48, .52), *lines], scan, recognize=reader('14'))
    assert found(out) == [('14', 'page_number')]
    assert [line.text for line in out[:2]] == ['14', '3'] and out[1].kind != 'page_number'


@pytest.mark.parametrize('ocr, seen, want', [
    ('12 דרך הים', '12', '12'), ('דרך הים', '12', '12'), ('12דרך הים', '', '12'), (". דרך הים", '', '')])
def test_a_number_and_a_running_title_in_one_row_with_dirt_between_them(ocr, seen, want):
    scan, draw, lines = page(first=.12)
    number(draw, '12', .87, .04)
    for letter in range(6):
        draw.rectangle((440 + 22 * letter, 60, 455 + 22 * letter, 82), outline=25, width=4)
    for x in range(600, 840, 24):
        draw.rectangle((x, 66, x + 3, 69), fill=60)
    out = reading.layout([row(ocr, .036, .43, .89), *lines], scan, recognize=reader(seen, 'דרך הים'))
    assert sorted(found(out)) == sorted([(want, 'page_number'), ('דרך הים', 'running_head')])


def test_a_short_first_word_of_the_title_is_not_taken_for_the_number():
    scan, draw, lines = page(first=.12)
    number(draw, '12', .87, .04)
    for letter in range(6):
        draw.rectangle((440 + 22 * letter, 60, 455 + 22 * letter, 82), outline=25, width=4)
    out = reading.layout([row('ש. כהן', .036, .43, .89), *lines], scan, recognize=reader('12', 'ש. כהן'))
    assert sorted(found(out)) == sorted([('12', 'page_number'), ('ש. כהן', 'running_head')])


def test_the_mark_of_a_printed_sheet_is_no_page_number():
    scan, draw, lines = page(first=.08, rows=25)
    number(draw, '2', .22, .93)
    out = reading.layout([*lines, row('2', .925, .21, .23)], scan, recognize=reader('2'))
    assert not [line for line in out if line.kind == 'page_number' and line.text != '2']
    centred, draw, lines = page(first=.12)
    out = reading.layout(lines, centred, recognize=reader('7'))
    assert not found(out)


def test_a_centred_word_at_the_top_stays_text():
    scan, draw, lines = page(first=.12)
    for letter in range(3):
        draw.rectangle((470 + 22 * letter, 60, 485 + 22 * letter, 82), outline=25, width=4)
    out = reading.layout([row('סוף', .036, .46, .54), *lines], scan, recognize=reader('סוף'))
    assert ('סוף', 'page_number') not in found(out)
