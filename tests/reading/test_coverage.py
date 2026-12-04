from threading import Event

from PIL import Image, ImageDraw
import pytest

from heocr_proofreader import deciding
from heocr_proofreader.model import Line, Reading, Weights, Word
from heocr_proofreader.reading._bands import scan_bands
from heocr_proofreader.reading._coverage import recover


def _letters(draw, a, y):
    for x in range(a, a + 84, 12):
        draw.rectangle((x, y, x+4, y+11), fill=25)
        draw.rectangle((x+4, y+2, x+7, y+4), fill=25)


def test_uncovered_rows_and_halves_are_read_as_crops():
    with Image.new('L', (500, 640), 243) as scan:
        draw = ImageDraw.Draw(scan)
        _letters(draw, 330, 100)
        _letters(draw, 80, 100)
        _letters(draw, 330, 132)
        _letters(draw, 330, 164)
        draw.line((270, 184, 435, 184), fill=0)
        draw.ellipse((145, 290, 185, 325), fill=50)
        lines = [Line([Word('סירה')], box=(330/500, 100/640, 414/500, 112/640))]

        def recognize(crops):
            assert len(crops) == 3
            assert all(crop.width > crop.height for crop in crops)
            return ['חוף', 'אור', None]

        recover(scan, lines, recognize, Event())

    assert [line.text for line in lines] == ['סירה', 'חוף', 'אור', '']
    assert lines[-1].kind == 'text' and lines[-1].box[1] > .25
    draft = deciding.decide('p1', {'heocr': Reading('heocr', 'heocr', lines=lines)}, 'old', Weights())
    mark = draft.lines[-1].tokens[0]
    assert (mark.text, mark.mark, mark.why, mark.box) == ('', 'strong', 'unread_line', lines[-1].box)


def test_ink_beside_a_line_can_extend_the_existing_line():
    with Image.new('L', (500, 640), 243) as scan:
        draw = ImageDraw.Draw(scan)
        _letters(draw, 300, 112)
        _letters(draw, 216, 112)
        lines = [Line([Word('סירה')], box=(.60, .175, .77, .195))]
        recover(scan, lines, lambda crops: ['סירה קטנה'] * len(crops), Event())
    assert len(lines) == 1
    assert lines[0].text == 'סירה קטנה' and lines[0].box[0] < .45


def test_a_page_where_nothing_can_be_read_still_has_a_review_mark():
    with Image.new('L', (500, 640), 243) as scan:
        _letters(ImageDraw.Draw(scan), 120, 144)
        lines = []

        def failed(crops):
            raise RuntimeError('OCR unavailable for the crop')

        recover(scan, lines, failed, Event())
    assert len(lines) == 1 and not lines[0].words
    page = deciding.decide('p1', {'heocr': Reading('heocr', 'heocr', lines=lines)}, 'old', Weights())
    assert page.lines[0].tokens[0].why == 'unread_line'


def test_fragmented_single_column_is_read_once_per_physical_row():
    with Image.new('L', (600, 750), 240) as scan:
        draw = ImageDraw.Draw(scan)
        lines = []
        for i in range(12):
            y = 85 + 32 * i
            for x in range(58 + i % 9, 548, 11):
                draw.rectangle((x, y, x + 7, y + 13), fill=40)
                draw.point((x + 2, y + 16), fill=50)  # a detached vowel point
            if i == 6:
                continue
            box = (60/600, y/750, 550/600, (y+15)/750)
            if i < 6:
                lines.append(Line([Word('אוֹר')], box=(.51, box[1], box[2], box[3])))
                lines.append(Line([Word('שָׁקֵט')], box=(box[0], box[1], .56, box[3])))
            else:
                lines.append(Line([Word('אוֹר'), Word('שָׁקֵט')], box=box))

        def recognize(crops):
            assert len(crops) == 7
            assert all(crop.width > 7 * crop.height for crop in crops)
            return ['אוֹר שָׁקֵט'] * 6 + ['']

        recover(scan, lines, recognize, Event(), pointed=True)
    assert len(lines) == 12
    assert [i for i, line in enumerate(lines) if not line.words] == [6]
    page = deciding.decide('p1', {'heocr': Reading('heocr', 'heocr', lines=lines)}, 'pointed', Weights())
    assert len(page.lines) == 12
    assert [i for i, line in enumerate(page.lines) if any(t.why == 'unread_line' for t in line.tokens)] == [6]


def test_the_rule_under_a_title_does_not_hide_its_printed_row():
    with Image.new('L', (600, 750), 240) as scan:
        draw = ImageDraw.Draw(scan)
        for i in range(12):
            y = 104 + i*32
            for x in range(60 + i % 9, 550, 11):
                draw.rectangle((x, y, x+7, y+12), fill=45)
        for x in (259, 272, 285, 301, 317, 332, 535):
            draw.rectangle((x, 49, x+7, 61), fill=45)
        draw.line((60, 65, 550, 65), fill=35, width=3)
        bands = scan_bands(scan)
    assert len(bands) == 13
    assert bands[0][1] <= 50/750 < bands[0][3] < 64/750


@pytest.mark.parametrize('columns', [((85, 354), (419, 688)), ((58, 237), (291, 469), (525, 707))])
def test_a_lost_newspaper_column_leaves_a_place_even_when_the_ink_touches(columns):
    with Image.new('L', (780, 1000), 245) as scan:
        draw = ImageDraw.Draw(scan)
        lines = []
        for i in range(24):
            y = 140 + 24*i
            for left, right in columns:
                for x in range(left + i % 9, right, 11):
                    draw.rectangle((x, y, x + 7, y + 9), fill=40)
                if left == columns[0][0] and 4 <= i < 10:
                    # Blotches connect the small type. No separate letters in
                    # this row are available to the component-based fallback.
                    draw.line((left, y + 4, right + 4, y + 4), fill=45)
                else:
                    lines.append(Line([Word('רוח')], box=(left/780, y/1000, (right+6)/780, (y+10)/1000)))
        recover(scan, lines, lambda crops: [''] * len(crops), Event())
    page = deciding.decide('p1', {'heocr': Reading('heocr', 'heocr', lines=lines)}, 'old', Weights())
    for i in range(4, 10):
        y = (145 + 24*i)/1000
        assert any(box and box[0] < .18 and box[2] < columns[1][0]/780 and box[1] <= y <= box[3]
                   for box in (t.box for t in page.tokens() if t.why == 'unread_line'))


@pytest.mark.parametrize('missing', [(6,), tuple(range(6, 16))])
def test_unread_rows_in_a_narrow_poem_remain_visible(missing):
    with Image.new('L', (650, 750), 242) as scan:
        draw = ImageDraw.Draw(scan)
        lines = []
        for i in range(16):
            y = 102 + 30*i
            left = 190 + i % 9
            for x in range(left, 478, 11):
                draw.rectangle((x, y, x + 7, y + 11), fill=65)
            if i in missing:
                draw.line((left, y + 5, 480, y + 5), fill=70)
            else:
                lines.append(Line([Word('שִׁיר קָטָן')], box=(left/650, y/750, 487/650, (y+12)/750)))
        recover(scan, lines, lambda crops: [''] * len(crops), Event(), pointed=True)
    page = deciding.decide('p1', {'heocr': Reading('heocr', 'heocr', lines=lines)}, 'pointed', Weights())
    marks = [t.box for t in page.tokens() if t.why == 'unread_line']
    assert all(any(box[1] < (107+30*i)/750 < box[3] for box in marks) for i in missing)


def test_n2_passes_line_images_to_the_loaded_crnn():
    from types import SimpleNamespace
    from heocr_proofreader.reading import HeocrN2

    with Image.new('L', (120, 40), 255) as crop:
        def read(images):
            assert images == [crop]
            return ['סִירָה']

        doc = SimpleNamespace(_crnn=SimpleNamespace(recognize_many=read))
        with HeocrN2()._line_reader(doc, Event()) as recognize:
            assert recognize([crop]) == ['סִירָה']


def test_unlocated_second_reading_cannot_clear_an_unread_scan_region():
    from heocr_proofreader.model import reading_from_text

    lines = [Line(box=(.1, .2, .8, .24))]
    readings = {'heocr': Reading('heocr', 'heocr', lines=lines),
                'gemini': reading_from_text('טקסט אחר', 'gemini', 'gemini')}
    draft = deciding.decide('p1', readings, 'old', Weights())
    assert any(t.why == 'unread_line' and t.mark == 'strong' for t in draft.tokens())
    assert 'טקסט אחר' in draft.text


def test_pointed_crop_retries_with_room_for_detached_vowel_ink():
    with Image.new('L', (900, 2400), 243) as scan:
        draw = ImageDraw.Draw(scan)
        for x in range(310, 555, 29):
            draw.rectangle((x, 630, x + 10, 681), fill=25)
            draw.rectangle((x, 637, x + 16, 643), fill=25)
        draw.line((336, 696, 340, 696), fill=6)
        calls = []

        def recognize(crops):
            vowel = [crop.getextrema()[0] == 6 for crop in crops]
            calls.extend(vowel)
            return ['סִירָה' if present else None for present in vowel]

        lines = []
        recover(scan, lines, recognize, Event(), pointed=True)
    assert calls == [False, False, True]
    assert [line.text for line in lines] == ['סִירָה']


def _meter_and_verse(scan):
    draw = ImageDraw.Draw(scan)
    for x in range(247, 335, 12):
        draw.rectangle((x, 195, x + 6, 197), fill=0)
    for x in range(245, 329, 12):
        draw.rectangle((x, 200, x + 7, 211), fill=120)


def test_metre_is_neither_a_crop_nor_a_second_local_ocr_line():
    with Image.new('L', (500, 640), 243) as scan:
        _meter_and_verse(scan)
        draw = ImageDraw.Draw(scan)
        for x in range(247, 335, 12):
            draw.rectangle((x, 187, x + 6, 189), fill=0)
        upper = Line([Word('----')], box=(.49, 186/640, .68, 191/640))
        strip = Line([Word('33')], box=(.49, 194/640, .68, 198/640))
        verse = Line([Word('˘–'), Word('שִׁיר'), Word('קָטָן')],
                     box=(.49, 194/640, .68, 213/640))
        lines = [upper, strip, verse]
        crops = []
        recover(scan, lines, lambda batch: crops.extend(batch) or [], Event())
    assert not crops
    assert lines == [verse] and verse.text == 'שִׁיר קָטָן'
    assert 197/640 <= verse.box[1] < 200/640 and verse.box[3] == 213/640


def test_metre_above_a_missing_verse_leaves_only_one_clean_crop():
    with Image.new('L', (500, 640), 243) as scan:
        _meter_and_verse(scan)
        calls = []

        def recognize(crops):
            calls.extend(crop.getextrema()[0] for crop in crops)
            return ['אוֹר קָטָן'] * len(crops)

        lines = []
        recover(scan, lines, recognize, Event())
    assert len(calls) == 1 and calls[0] > 75
    assert [line.text for line in lines] == ['אוֹר קָטָן']
    assert lines[0].box[1] >= 199/640
