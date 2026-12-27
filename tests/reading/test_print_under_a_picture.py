"""The rows of a caption under a photograph, on invented pages drawn here."""
import random

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._apart import pictures
from heocr_proofreader.reading._under import under_pictures

W, H = 1000, 1400
CAPTION = ['הגשר נפתח בערב וכל המים היו שקטים', 'הסירה חזרה אל הנמל לפני הערב', 'והדייג ישב']


def line(text, box):
    return Line([Word(word) for word in text.split()], box=box)


@pytest.fixture
def page():
    scan = Image.new('RGB', (W, H), (250, 250, 246))
    draw, dice = ImageDraw.Draw(scan), random.Random(7)

    def row(text, y, right, tall):
        x = right
        for word in text.split():
            for _ in word:
                draw.rectangle((x - tall // 2, y, x, y + tall), outline=(20, 90, 120), width=2)
                x -= tall // 2 + 3
            x -= tall // 2
        return line(text, (x / W, y / H, right / W, (y + tall) / H))

    body = [row('הסירה חזרה אל הנמל עם ערב', 80 + 28 * i, 930, 16) for i in range(8)]
    for y in range(400, 900, 10):
        for x in range(100, 930, 10):
            draw.rectangle((x, y, x + 9, y + 9), fill=(dice.randint(40, 140),) * 3)
    caption = [row(text, 916 + 18 * i, 930, 9) for i, text in enumerate(CAPTION)]
    return scan, body, caption


def reader(answers, asked):
    def read(_, boxes):
        asked.append(boxes)
        return answers[:len(boxes)]
    return read


def test_a_caption_in_scraps_is_read_row_by_row(page):
    scan, body, caption = page
    scraps = [line('ואת הנמל', (.72, .667, .8, .674)), line('', (.8, .654, .93, .69)), line('הגשר נפתח', (.7, .654, .93, .661))]
    asked = []
    out = under_pictures([*body, *scraps], scan, pictures(scan), reader(CAPTION, asked))
    assert [each.text for each in out] == [each.text for each in body] + CAPTION
    for found, printed in zip(out[len(body):], caption):
        assert abs(found.box[1] - printed.box[1]) < .003 and abs(found.box[2] - printed.box[2]) < .003
    assert len(asked) == 1


def test_a_caption_whose_pieces_all_have_words_is_left_alone(page):
    scan, body, caption = page
    asked = []
    lines = [*body, *caption]
    assert under_pictures(lines, scan, pictures(scan), reader(CAPTION, asked)) is lines and not asked


@pytest.mark.parametrize('answers', [['גגג'] * 3, ['', 'הסירה חזרה', 'ערב'], []])
def test_a_second_reading_that_is_no_better_changes_nothing(page, answers):
    scan, body, caption = page
    lines = [*body, *caption[:2], line('', caption[2].box)]
    out = under_pictures(lines, scan, pictures(scan), reader(answers, []))
    assert out is lines


def test_an_unread_piece_elsewhere_does_not_touch_the_caption(page):
    scan, body, caption = page
    asked = []
    lines = [*body, line('', (.2, .22, .4, .23)), *caption]
    assert under_pictures(lines, scan, pictures(scan), reader(CAPTION, asked)) is lines and not asked
