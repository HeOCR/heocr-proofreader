"""The contents page and the editorial of a magazine: titled columns, a large first letter, short last rows. All pages are invented."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._flow import order_columns
from heocr_proofreader.reading._titled import titled_columns

ROWS = ('הסירה חזרה אל המזח', 'לפני שירד הערב על', 'החוף והרוח נחלשה מעט', 'ואז נדלקו כל הפנסים', 'לאורך הרציף הישן כולו',
        'הדייגים קיפלו את הרשתות', 'ואיש מהם לא דיבר', 'עד שנשמע קול הפעמון')


def printed(text, y, left, right, height=.016):
    return Line([Word(word) for word in text.split()], box=(left, y, right, y + height))


def contents(count=4, titles=2, first=None, foot=True):
    """Columns with a title over each, from right to left, each a little longer than the one before it."""
    columns = []
    for at in range(count):
        right = .96 - .24 * at
        title = [printed(f'שער {at}', .20 + .022 * i, right - .10, right, .019) for i in range(titles)]
        body = [printed(f'{at} {ROWS[i % 8]}', .30 + .02 * i, right - .19 - .004 * (i % 3), right) for i in range(12 + 2 * at)]
        if first:
            body[0] = printed(first, .294, right - .19, right, .034)
        number = [printed(str(8 + 10 * at), .32 + .02 * len(body), right - .05, right, .03)] if foot else []
        columns.append([*title, *body, *number])
    return columns


def across(columns):
    """As it is read when the reader goes over all columns row by row."""
    return sorted((line for own in columns for line in own), key=lambda line: (round(line.box[1], 2), -line.box[2]))


def laid(lines):
    with Image.new('L', (1000, 1400), 'white') as scan:
        return reading.layout(lines, scan)


@pytest.mark.parametrize('count', (3, 4))
def test_each_title_stands_over_its_own_column(count):
    columns = contents(count)
    out = laid(across(columns))
    assert [line.text for line in out] == [line.text for own in columns for line in own]
    assert [line.kind for line in out] == ['heading' if line.text.startswith('שער') else 'text' for line in out]
    assert len({line.paragraph for line in out if line.text[0] == '1' and ' ' in line.text}) == 1


@pytest.mark.parametrize('letter', ('ב הסירה חזרה אל המזח', 'ב: הסירה חזרה אל המזח'))
def test_a_large_letter_that_was_read_as_a_word_joins_the_first_word_under_a_title(letter):
    assert [line.text for line in laid(across(contents(first=letter)))].count('בהסירה חזרה אל המזח') == 4


def test_other_things_beside_each_other_are_no_titled_columns():
    words = [printed('סירה', .20 + .02 * i, .90 - .24 * at, .96 - .24 * at) for at in range(4) for i in range(14)]
    assert titled_columns(words) is None  # a list of words
    assert titled_columns([line for own in contents(titles=0) for line in own]) is None  # columns that go on from the page before
    assert titled_columns([line for own in contents(2) for line in own]) is None
    one = contents()
    one[2] = one[2][2:]  # one of the columns has no title: the text goes on in it
    assert titled_columns([line for own in one for line in own]) is None
    over = [*(line for own in contents() for line in own), printed('שורה אחת ארוכה מעל כל הטורים בעמוד', .25, .10, .90)]
    assert titled_columns(over) is None


def test_the_lines_of_other_pages_keep_their_order():
    one = contents()
    one[2] = one[2][2:]
    lines = [line for own in one for line in own]
    before = [line.text for line in lines]
    order_columns(lines)
    assert sorted(line.text for line in lines) == sorted(before) and not any(line.kind == 'heading' for line in lines)


LONG = 'הסירה חזרה אל המזח לפני שירד הערב על החוף והרוח נחלשה מעט'


def editorial(ends={8: 'ואז חזרו כולם הביתה.', 14: 'והים שקט.'}, letter=False):
    """Wide rows whose left ends are uneven, with no indents."""
    out = []
    for i in range(22):
        text = ends.get(i, LONG)
        left = .62 if i in ends else .04 + .013 * (i * 5 % 7)
        out.append(printed(text, .30 + .027 * i, left, .90 - (.036 if letter and i < 2 else 0), .02))
    return [out[0], printed('ב', .30, .874, .90, .044), *out[1:]] if letter else out


def starts(lines):
    return [i for i, line in enumerate(lines) if i and line.paragraph != lines[i - 1].paragraph]


def test_a_much_shorter_row_at_the_end_of_a_sentence_ends_a_paragraph():
    assert starts(laid(editorial())) == [9, 15]
    assert starts(laid(editorial({8: 'ואז חזרו כולם אל'}))) == []  # no end of a sentence


def test_a_large_first_letter_joins_its_word_and_begins_no_paragraph():
    out = laid(editorial(letter=True))
    assert [line.text for line in out[:2]] == ['ב' + LONG, LONG] and len(out) == 22
    assert starts(out) == [9, 15]


def test_a_letter_in_the_margin_stays_by_itself():
    lines = editorial()
    lines.insert(4, printed('ב', lines[4].box[1], .93, .956, .044))  # outside the text, which does not make room for it
    assert 'ב' in [line.text for line in laid(lines)]


@pytest.mark.parametrize('y, kind', ((.08, 'heading'), (.70, 'text')))
def test_very_large_type_at_the_side_is_a_title_over_the_text_only(y, kind):
    rows = [printed(LONG, .20 + .027 * i, .06, .90, .02) for i in range(16)]
    title = printed('גלים', y, .45, .90, .078)
    with Image.new('L', (1000, 1400), 'white') as scan:
        draw = ImageDraw.Draw(scan)
        for line, wide in [*((row, 3) for row in rows), (title, 24)]:
            left, top, right, bottom = line.box
            for x in range(round(left * 1000) + 4, round(right * 1000) - 4 - wide, 4 * wide):
                draw.rectangle((x, top * 1400 + 4, x + wide, bottom * 1400 - 4), fill=20)
        out = reading.layout([title, *rows] if y < .2 else [*rows, title], scan)
    assert next(line for line in out if line.text == 'גלים').kind == kind


def test_a_row_in_pieces_does_not_disturb_titled_columns():
    columns = contents()
    whole = columns[1][6]
    left, top, right, bottom = whole.box
    columns[1][6:7] = [printed('1 הסירה', top, .64, right), printed('חזרה אל המזח', top, left, .62)]
    out = laid(across(columns))
    assert [line.text for line in out] == [line.text for own in columns for line in own]
    assert sum(line.kind == 'heading' for line in out) == 8
