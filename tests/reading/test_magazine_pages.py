"""Page numbers in a corner, dirt, and the signs of a magazine page: black squares, bold questions, captions. All pages are invented."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._apart import pictures
from heocr_proofreader.reading._flow import order_columns, prose_in_columns
from heocr_proofreader.reading._type import SQUARE, Print, coloured, differ

W, H = 1000, 1400
STEP, TALL = 28, 16
ROW = 'הסירה חזרה אל המזח לפני הערב'


class Page:
    """A scan with letter-like marks and the rows a reader would give for it."""

    def __init__(self):
        self.scan = Image.new('RGB', (W, H), (246, 246, 240))
        self.draw = ImageDraw.Draw(self.scan)
        self.lines = []

    def row(self, text, y, right=930, ink=(30, 30, 30), wide=2, said=None, tall=TALL):
        x = right
        for word in text.split():
            for _ in word:
                self.draw.rectangle((x - 9, y, x, y + tall), outline=ink, width=wide)
                x -= 12
            x -= 6
        line = Line([Word(word) for word in (said or text).split()], box=((x + 9) / W, y / H, right / W, (y + tall) / H))
        self.lines.append(line)
        return line

    def rows(self, count, top=200, right=930, last=None, **print_):
        out = [self.row(ROW, top + i * STEP, right, **print_) for i in range(count - bool(last))]
        return out + ([self.row(last, top + (count - 1) * STEP, right, **print_)] if last else [])

    def book(self, count=24, last=None):
        """Full rows over the whole width of a page."""
        for i in range(count):
            self.row(last if last and i == count - 1 else f'{ROW} {ROW}', 200 + i * STEP)

    def laid(self, recognize=None, art=None):
        return reading.layout(self.lines, self.scan, recognize=recognize, art=art)


def numbers(lines):
    return [line.text for line in lines if line.kind == 'page_number']


# A page number close to the text

FOOT = 200 + 24 * STEP


def test_a_number_at_the_left_under_the_text_is_the_page_number():
    page = Page()
    page.book()
    page.row('56', FOOT, 330)
    assert numbers(page.laid()) == ['56']


def test_a_number_at_the_right_is_one_when_the_text_above_it_has_ended():
    page = Page()
    page.book(last='הסירה חזרה.')
    page.row('56', FOOT)
    assert numbers(page.laid()) == ['56']


@pytest.mark.parametrize('last', ['1948', '56'])
def test_a_number_that_ends_a_sentence_at_the_right_stays_in_the_text(last):
    page = Page()
    page.book()
    page.row(last, FOOT)
    assert numbers(page.laid()) == []


def test_a_number_in_the_middle_under_the_text():
    page = Page()
    page.book()
    page.row('7', FOOT, 588)
    assert numbers(page.laid()) == ['7']


def test_the_numbers_of_a_list_are_no_page_numbers():
    page = Page()
    page.book(20)
    for i in range(4):
        page.row(str(i + 11), 200 + (20 + i) * STEP, 330)
    assert numbers(page.laid()) == []


def test_a_badly_read_number_is_read_again():
    page = Page()
    page.book()
    page.row('56', FOOT, 330, said='5ס')
    assert numbers(page.laid(lambda crops: ['56'] * len(crops))) == ['56']


# Dirt above the text

def test_specks_above_the_text_are_dropped():
    page = Page()
    page.book()
    page.draw.rectangle((500, 120, 503, 122), fill=(90, 90, 90))
    page.lines.insert(0, Line([Word('ל')], box=(.495, 118 / H, .508, 126 / H)))
    assert all(line.text != 'ל' for line in page.laid())


def test_a_pale_mark_of_the_other_side_is_dropped_and_a_printed_letter_stays():
    for ink, stays in (((175, 175, 170), False), ((30, 30, 30), True)):
        page = Page()
        page.book()
        letter = page.row('ל', 120, 505, ink=ink)
        letter.box = 488 / W, 114 / H, 513 / W, 142 / H  # a reader leaves room around it
        assert any(line is letter for line in page.laid()) == stays


def test_three_stars_stay():
    page = Page()
    page.book()
    for x in (480, 500, 520):
        page.draw.rectangle((x, 124, x + 5, 129), fill=(30, 30, 30))
    stars = Line([Word('***')], box=(.475, 120 / H, .53, 133 / H))
    assert not reading._dirt(stars, page.scan.convert('L'), TALL, 200)


# The look of the print

def test_bold_print_a_black_square_and_colour_are_seen():
    page = Page()
    plain, bold = page.row(ROW, 200), page.row(ROW, 300, wide=4)
    asked = page.row(ROW, 400, 905)
    page.draw.rectangle((915, 402, 926, 413), fill=(20, 20, 20))
    page.rows(14, top=500)
    blue = page.row(ROW, 1000, ink=(60, 130, 170))
    look, gray = Print(page.scan, TALL / H), page.scan.convert('L')
    assert differ(look.weight(plain), look.weight(bold)) and not differ(look.weight(plain), look.weight(asked))
    assert look.square(asked, gray) and not look.square(plain, gray) and not look.square(bold, gray)
    assert coloured(page.lines, look) == {id(blue)}


def in_columns(right, left):
    """Two columns; each gets the rows its function draws."""
    page = Page()
    right(page, 930)
    left(page, 460)
    return page


def plain(page, right):
    page.rows(24, right=right)


def paragraphs(lines):
    out = {}
    for line in lines:
        out.setdefault(line.paragraph, []).append(line)
    return [len(rows) for rows in out.values()]


def test_a_black_square_opens_a_paragraph_and_stays_in_the_text():
    def questions(page, right):
        page.rows(8, right=right)
        page.row(ROW, 200 + 8 * STEP, right - 22)
        page.draw.rectangle((right - 12, 202 + 8 * STEP, right - 1, 213 + 8 * STEP), fill=(20, 20, 20))
        page.rows(15, 200 + 9 * STEP, right)
    lines = in_columns(questions, plain).laid()
    asked = [line for line in lines if line.text.startswith(SQUARE)]
    assert len(asked) == 1 and asked[0].text == f'{SQUARE} {ROW}'
    assert paragraphs(lines)[0] == 8


@pytest.mark.parametrize('end, apart', [('הסירה חזרה אל המזח לפני הערב.', True), (ROW, False)])
def test_an_answer_after_a_bold_question_opens_a_paragraph(end, apart):
    """Only after the end of a sentence: a bold word inside one does not break it."""
    def interview(page, right):
        page.rows(5, right=right, wide=4, last=end)
        page.rows(19, 200 + 5 * STEP, right)
    first = paragraphs(in_columns(interview, plain).laid())[0]
    assert (first == 5) == apart


def test_a_coloured_row_is_a_caption_only_on_a_page_with_a_picture():
    page = Page()
    page.draw.rectangle((330, 700, 670, 900), fill=(90, 70, 60))
    page.rows(16)
    caption = page.row('נמל קטן בקצה המפרץ', 910, 668, ink=(60, 130, 170))
    page.rows(8, top=950)
    assert [line for line in page.laid(art=pictures(page.scan)) if line.kind == 'caption'] == [caption]


def test_the_pieces_of_a_pale_running_head_are_read_again_as_one_row():
    page = Page()
    page.row('מסע אל', 40, 620)
    page.row('הים', 40, 535)
    page.book()
    lines = page.laid(lambda crops: ['מסע אל הים'] * len(crops))
    assert [line.text for line in lines if line.box[1] < .07] == ['מסע אל הים']


# Columns

def column_of(page, right, kind, count=24, top=200):
    rows = page.rows(count, top=top, right=right)
    for line in rows:
        line.kind = kind
    return rows


def test_text_between_a_photograph_and_the_foot_is_no_footnote_and_real_notes_stay():
    page = Page()
    column_of(page, 930, 'text')
    column_of(page, 460, 'text', 12)
    under = column_of(page, 460, 'footnote', 5, top=200 + 19 * STEP)
    columns = order_columns(page.lines)
    prose_in_columns(page.lines, columns)
    assert {line.kind for line in under} == {'text'}

    page = Page()
    column_of(page, 930, 'text')
    column_of(page, 460, 'text', 12)
    notes = [page.row(ROW, 700 + i * 20, 460, tall=11) for i in range(5)]
    for line in notes:
        line.kind = 'footnote'
    prose_in_columns(page.lines, order_columns(page.lines))
    assert {line.kind for line in notes} == {'footnote'}


def test_a_caption_beside_the_text_of_a_column_stands_after_it():
    page = Page()
    page.rows(24)
    narrow = [page.row('הסירה חזרה', 200 + i * STEP, 230) if 6 <= i < 14 else page.row(ROW, 200 + i * STEP, 460) for i in range(24)]
    caption = page.row('נמל קטן', 200 + 9 * STEP, 440)
    caption.kind = 'caption'
    order_columns(page.lines)
    places = [next(i for i, line in enumerate(page.lines) if line is row) for row in narrow]
    assert places == list(range(places[0], places[0] + 24))
    assert next(i for i, line in enumerate(page.lines) if line is caption) > places[-1]


def test_prose_that_follows_the_edge_of_a_drawing_is_no_verse_and_a_poem_beside_one_is():
    from heocr_proofreader.reading._flow import prose_round_a_picture

    lefts = [.50, .50, .51, .50, .52, .54, .56, .58, .59, .60, .61, .60, .62, .63, .62, .61]
    for poem in (False, True):
        lines = [Line([Word(word) for word in (ROW + (',' if poem and i % 2 else '')).split()], 'verse',
                      (left if not poem else .50 + .13 * (i % 3), .2 + .02 * i, .93, .212 + .02 * i)) for i, left in enumerate(lefts)]
        prose_round_a_picture(lines)
        assert {line.kind for line in lines} == {'verse' if poem else 'text'}


def test_the_pieces_of_a_head_that_cannot_be_read_as_one_are_joined():
    page = Page()
    page.row('מסע אל', 40, 620)
    page.row('הים', 40, 535)
    page.book()
    assert [line.text for line in page.laid(lambda crops: [''] * len(crops)) if line.box[1] < .07] == ['מסע אל הים']


def test_a_part_of_a_row_that_was_read_twice_is_not_joined_to_it_again():
    whole = Line([Word(word) for word in 'שוק הדגים הישן ליד נמל קטן'.split()], box=(.30, .40, .80, .412))
    part = Line([Word(word) for word in 'שוק הדגים הישן'.split()], box=(.55, .402, .80, .411))
    lines = [whole, part]
    with Image.new('L', (1000, 1400), 'white') as gray:
        reading._one_row(lines, [whole, part], gray, lambda image, boxes: ['' for _ in boxes])
    assert [line.text for line in lines] == ['שוק הדגים הישן ליד נמל קטן'] and lines[0].box == (.30, .40, .80, .412)
