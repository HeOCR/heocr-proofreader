"""The rows of a ruled table: heocr's words, at the places that the rules on the scan give."""
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import tables
from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading import _tables, spread_words

ACROSS, DOWN = (300, 360, 420, 540), (100, 300, 600, 900)  # three rows, the last one high; three columns


def page(texts, *, lean=0, open_side=False, joined=(), below=()):
    """A page of 1000 by 1400 with a table; ``texts`` by (row, column from the left), a bar for every word.
    ``joined`` and ``below``: the cells with no rule to the next column and to the next row."""
    scan = Image.new('L', (1000, 1400), 245)
    draw = ImageDraw.Draw(scan)
    for n, y in enumerate(ACROSS):
        for col, (x0, x1) in enumerate(zip(DOWN, DOWN[1:])):
            if (n - 1, col) not in below:
                draw.line((x0, y, x1, y), fill=30, width=3)
    for n, x in enumerate(DOWN):
        for row, (y0, y1) in enumerate(zip(ACROSS, ACROSS[1:])):
            if not (open_side and n == 0) and (row, n - 1) not in joined:
                draw.line((x, y0, x, y1), fill=30, width=3)
    for (row, col), text in texts.items():
        for n, printed in enumerate(text.split('\n')):
            right = DOWN[col + 1] - 30
            for word in printed.split():
                draw.rectangle((right - 9 * len(word), ACROSS[row] + 20 + 30 * n, right, ACROSS[row] + 38 + 30 * n), fill=30)
                right -= 9 * len(word) + 12
    return scan.rotate(lean, fillcolor=245)


def document(rows, box=(100, 300, 900, 540)):
    cells = [[SimpleNamespace(text=text, colspan=span) for text, span in row] for row in rows]
    return SimpleNamespace(pages=[SimpleNamespace(index=0, width=1000, height=1400)],
                           blocks=[SimpleNamespace(kind='table', cells=cells, page=0, bbox=box, direction='rtl')])


TEXTS = {(0, 2): 'שם', (0, 1): 'מחיר', (0, 0): 'הערה', (1, 2): 'לחם שחור', (1, 1): '12', (1, 0): 'טרי',
         (2, 2): 'חלב', (2, 1): '7', (2, 0): 'רק בבוקר\nולא בשבת'}
ROWS = [[(TEXTS[row, col], 1) for col in (2, 1, 0)] for row in range(3)]


def nothing(crops):
    return [None] * len(crops)


@pytest.mark.parametrize('lean', [0, 1.2, -1.2])
def test_every_word_of_a_table_stands_in_its_cell(lean):
    found, = _tables.table_rows(document(ROWS), page(TEXTS, lean=lean), spread_words, nothing)
    assert [line.text for line in found.lines] == ['שם מחיר הערה', 'לחם שחור 12 טרי', 'חלב', '7', 'רק בבוקר', 'ולא בשבת']
    assert [line.paragraph for line in found.lines] == [0, 1, 2, 3, 4, 4]
    places = {word.text: found.table.cell((word.box[0] + word.box[2]) / 2, (word.box[1] + word.box[3]) / 2)
              for line in found.lines for word in line.words}
    assert places == {word: place for place, text in TEXTS.items() for word in text.split()}


def test_cells_that_heocr_does_not_know_are_read():
    """The left column has no rule at its side, and heocr left one cell empty."""
    asked = []

    def read(crops):
        asked.extend(crop.size for crop in crops)
        return ['נקרא'] * len(crops)

    rows = [[cell for cell in row[:2]] for row in ROWS]
    rows[1][1] = '', 1
    found, = _tables.table_rows(document(rows, (300, 300, 900, 540)), page(TEXTS, open_side=True), spread_words, read)
    assert found.table.cols == 3 and len(asked) == 5  # one cell has two printed lines
    assert [line.text for line in found.lines] == ['שם מחיר נקרא', 'לחם שחור נקרא נקרא', 'חלב', '7', 'נקרא', 'נקרא']


def test_a_cell_over_two_columns():
    texts = {**TEXTS, (0, 1): 'מחיר והערה'}
    del texts[0, 0]
    rows = [[('שם', 1), ('מחיר והערה', 2)], *ROWS[1:]]
    found, = _tables.table_rows(document(rows), page(texts, joined={(0, 0)}), spread_words, nothing)
    assert found.table.joined == {(0, 0)} and found.table.pieces(0) == [(0, 1), (2, 2)]
    assert found.lines[0].text == 'שם מחיר והערה'


@pytest.mark.parametrize('lean', [0, 1.2, -1.2])
def test_a_cell_over_two_rows(lean):
    """At the right, and with a heading over two columns beside it: the rule under the heading is short."""
    texts = {(0, 2): 'שם', (0, 1): 'מחיר והערה', (1, 1): '12', (1, 0): 'טרי', (2, 2): 'חלב', (2, 1): '7', (2, 0): 'ישן'}
    rows = [[('שם', 1), ('מחיר והערה', 2)], [('', 1), ('12', 1), ('טרי', 1)], [('חלב', 1), ('7', 1), ('ישן', 1)]]
    scan = page(texts, joined={(0, 0)}, below={(0, 2)}, lean=lean)
    found, = _tables.table_rows(document(rows), scan, spread_words, nothing)
    assert found.ruled and found.table.rows == 3 and found.table.below == {(0, 2)}
    assert found.table.spans[0, 2] == found.table.spans[1, 2] == (0, 1) and found.table.spans[0, 0] == (0, 0)
    assert [line.text for line in found.lines] == ['שם', 'מחיר והערה', '12 טרי', 'חלב 7 ישן']
    assert [line.paragraph for line in found.lines] == [0, 1, 2, 3]


def test_rows_with_other_columns_are_not_one_cell():
    """No rule parts the heading over two columns from the two cells under it, but these are two."""
    table = tables.Table([(y, y) for y in (.1, .2, .3)], [(x, x) for x in (.1, .4, .7)], frozenset({(0, 0)}), frozenset({(0, 0), (0, 1)}))
    assert set(table.spans.values()) == {(0, 0), (1, 1)}


def test_a_line_under_a_word_is_no_rule():
    scan = page(TEXTS)
    ImageDraw.Draw(scan).line((330, 510, 570, 510), fill=30, width=3)
    assert tables.find(scan)[0].rows == 3


def test_words_at_one_side_of_a_wide_column():
    """heocr's box goes round the words only, and leaves out more than half of the column at the left."""
    found, = _tables.table_rows(document(ROWS, (320, 310, 880, 520)), page(TEXTS), spread_words, nothing)
    assert found.ruled and found.table.cols == 3
    narrow, = _tables.table_rows(document([[('שם', 1), ('מחיר', 1)]] * 2, (320, 310, 880, 410)), page(TEXTS), spread_words, nothing)
    assert (narrow.table.rows, narrow.table.cols) == (3, 3)  # as before: two of its rows and columns


def test_a_table_that_is_not_on_the_scan_as_heocr_says_keeps_its_words():
    found, = _tables.table_rows(document(ROWS), Image.new('L', (1000, 1400), 245), spread_words, nothing)
    assert ' '.join(line.text for line in found.lines).split() == [word for row in ROWS for text, _ in row for word in text.split()]


def test_the_page_is_read_when_something_is_wrong_with_its_table(monkeypatch):
    monkeypatch.setattr(tables, 'find', lambda image: 1 / 0)
    assert _tables.table_rows(document(ROWS), page(TEXTS), spread_words, nothing) == []


def test_a_table_goes_back_between_the_lines_around_it():
    def line(text, box, paragraph=0):
        return Line([Word(word) for word in text.split()], box=box, paragraph=paragraph)

    scan = page(TEXTS)
    found = _tables.table_rows(document(ROWS), scan, spread_words, nothing)
    lines = [line('לפני הטבלה', (.1, .1, .9, .12)), line('עוד שורה', (.1, .13, .9, .15)), line('שם מחיר', (.5, .229, .87, .241), 1),
             line('אחרי הטבלה', (.1, .5, .9, .52), 1), line('וסוף', (.1, .53, .9, .55), 1)]
    lines = _tables.without_doubles(lines, found)
    assert [line.text for line in lines] == ['לפני הטבלה', 'עוד שורה', 'אחרי הטבלה', 'וסוף']
    _tables.put_back(lines, found)
    assert [line.text for line in lines] == ['לפני הטבלה', 'עוד שורה', 'שם מחיר הערה', 'לחם שחור 12 טרי', 'חלב', '7', 'רק בבוקר',
                                             'ולא בשבת', 'אחרי הטבלה', 'וסוף']
    assert [line.paragraph for line in lines] == [0, 0, 1, 2, 3, 4, 5, 5, 6, 6]
    # Nothing of the table is left for the search for print that was not read.
    assert _tables.covered(scan, found).convert("L").getextrema()[0] > 200
    assert _tables.covered(scan, []) is scan


def test_a_quotation_between_two_columns_that_were_taken_for_a_table_stays():
    """It lies on the rows of the table, whose cells are read without it. It was gone from the page, without a mark."""
    def line(text, box):
        return Line([Word(word) for word in text.split()], box=box)

    def row(top, right, left):
        words = [*spread_words(right, (.5, top, .9, top + .014)), *spread_words(left, (.1, top, .5, top + .014))]
        return Line(words, box=(.1, top, .9, top + .014))

    texts = [('הסירה חזרה אל', 'הנמל לפני הערב'), ('והילדים רצו', 'לראות את הדגים'), ('שבתוך הרשת', 'הגדולה והכבדה')]
    found = [_tables.Rows(None, [row(.66 + .02 * i, *pair) for i, pair in enumerate(texts)])]
    quotation = line('הערב ירד על הנמל', (.31, .672, .71, .70))
    again = line('והילדים רצו', (.6, .68, .9, .694))  # with the white beside it
    other = line('והילדימ רצו', (.74, .68, .9, .694))  # the same print, read in another way
    assert _tables.without_doubles([quotation, again, other], found) == [quotation]


def test_a_page_of_text_and_a_frame_have_no_table():
    scan = Image.new('L', (1000, 1400), 245)
    draw = ImageDraw.Draw(scan)
    for y in range(200, 1200, 40):
        for x in range(100, 880, 60):
            draw.rectangle((x, y, x + 45, y + 18), fill=30)
    draw.rectangle((60, 150, 940, 1250), outline=30, width=3)
    draw.line((60, 700, 940, 700), fill=30, width=3)
    assert tables.find(scan) == []
