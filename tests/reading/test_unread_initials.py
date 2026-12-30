"""A large first letter that no reader has read is found on the scan and read before its row. The page is drawn, its text invented."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._initials import find_initials, join_initials

W, H, STEP, HIGH = 1000, 1400, 26, 16
ROWS = ['סירה חזרה אל המזח', 'לפני שירד הערב על', 'החוף והרוח נחלשה מעט', 'ואז נדלקו כל הפנסים', 'לאורך הרציף הישן כולו', 'הדייגים קיפלו את הרשתות',
        'ואיש מהם לא דיבר', 'עד שנשמע קול הפעמון']


def page(second=None, letter=True, inset=2, first=0):
    """The scan and its rows: the first ``inset`` of them begin beside a letter two rows high. ``second`` is what was read in the second
    row, over the letter; ``first`` moves the first row."""
    gray = Image.new('L', (W, H), 246)
    draw, lines = ImageDraw.Draw(gray), []
    for at, text in enumerate(ROWS):
        right, y = 900 - (40 if at < inset else 0), 300 + STEP * at
        for n in range(len(text)):
            if text[n] != ' ':
                draw.rectangle((right - 14 * n - 10, y, right - 14 * n, y + HIGH), outline=30, width=3)
        over = second is not None and at == 1
        box = ((right - 14 * len(text)) / W, (y - 3) / H, (900 if over else right + (first if not at else 0)) / W, (y + HIGH + 3) / H)
        lines.append(Line([Word(word) for word in (f'{second} {text}' if over else text).split()], box=box))
    if letter:
        draw.rectangle((872, 301, 900, 300 + STEP + HIGH), outline=90, width=6)
    return gray, lines


def after(answer, again=ROWS[1], **what):
    gray, lines = page(**what)
    asked = []

    def recognize(pictures):
        asked.extend(picture.size for picture in pictures)
        return [answer, again][:len(pictures)]

    with gray:
        find_initials(gray, lines, recognize)
    join_initials(lines, 22 / H)
    return [line.text for line in lines], asked


@pytest.mark.parametrize('second', [None, '* *', '1', 'ה'])
def test_the_letter_joins_the_first_word_and_what_was_made_of_its_foot_goes(second):
    text, asked = after('הסירה חזרה אל המזח', second=second)
    assert text == ['הסירה חזרה אל המזח', *ROWS[1:]]
    assert len(asked) == (2 if second else 1)
    width, height = asked[0]
    assert height == 60 and width > 5 * height  # one row, the letter in front of it


def test_a_number_that_is_printed_in_the_second_row_stays():
    text, _ = after('הסירה חזרה אל המזח', again='5 ' + ROWS[1], second='5')
    assert text[:2] == ['הסירה חזרה אל המזח', '5 ' + ROWS[1]]
    assert after('הסירה חזרה אל המזח', again='', second='1')[0][1] == '1 ' + ROWS[1]  # not known, so it stays
    assert after('הסירה חזרה אל המזח', again='', second='|')[0][1] == ROWS[1]


@pytest.mark.parametrize('answer', ['', None, 'סירה חזרה אל המזח', 'גדולה חזרה אל המזח', 'הסירות חזרו', '* סירה'])
def test_nothing_is_added_when_the_word_is_not_the_same_with_one_more_letter(answer):
    assert after(answer)[0] == ROWS


@pytest.mark.parametrize('what', [dict(letter=False), dict(inset=8), dict(first=30)])
def test_other_pages_are_not_asked_about(what):
    assert after('הסירה חזרה אל המזח', **what) == (ROWS, [])


def test_a_letter_that_was_read_is_not_added_again():
    gray, lines = page()
    lines.append(Line([Word('ה')], box=(.87, 300 / H, .902, (302 + STEP + HIGH) / H)))
    with gray:
        find_initials(gray, lines, lambda pictures: pytest.fail('it was read'))
    join_initials(lines, 22 / H)
    assert [line.text for line in lines] == ['הסירה חזרה אל המזח', *ROWS[1:]]
