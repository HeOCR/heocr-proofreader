"""Rows read across a picture or across the white between two columns, on invented pages drawn here."""
import random

from PIL import Image, ImageDraw

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._apart import part_page, part_rows, pictures, without_pictures
from heocr_proofreader.reading._tables import Rows
from heocr_proofreader.tables import Table

W, H = 1000, 1400
STEP, TALL = 28, 16  # from row to row, and the height of a letter


class Page:
    """A scan with letter-like marks. It knows what stands where, and reads a crop as a reader would."""

    def __init__(self):
        self.scan = Image.new('RGB', (W, H), (246, 246, 240))
        self.draw = ImageDraw.Draw(self.scan)
        self.rows = []

    def row(self, text, y, right, ink=(30, 30, 30), wide=2):
        x = right
        for word in text.split():
            for _ in word:
                self.draw.rectangle((x - 9, y, x, y + TALL), outline=ink, width=wide)
                x -= 12
            x -= 6
        self.rows.append((text, (x + 9, y, right, y + TALL)))
        return Line([Word(word) for word in text.split()], box=((x + 9) / W, y / H, right / W, (y + TALL) / H))

    def photo(self, left, top, right, bottom):
        dice = random.Random(7)
        for y in range(top, bottom, 10):
            for x in range(left, right, 10):
                self.draw.rectangle((x, y, min(right, x + 9), min(bottom, y + 9)), fill=(dice.randint(40, 140),) * 3)

    def read(self, _, boxes):
        out = []
        for a, b, c, d in boxes:
            found = [text for text, (x0, y0, x1, y1) in self.rows if a * W - 4 <= x0 and x1 <= c * W + 4 and b * H < (y0 + y1) / 2 < d * H]
            out.append(' '.join(found))
        return out


def across(*lines):
    """One row, as a reader gives it that does not see what stands between its parts."""
    boxes = [line.box for line in lines]
    return Line([word for line in lines for word in line.words],
                box=(min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)))


def round_a_photo(rows=16, without=None):
    """Two columns with a photograph between them from row 4 to row 11: the rows in pairs, the right one first."""
    page = Page()
    page.photo(330, 100 + 4 * STEP - 6, 670, 100 + 12 * STEP - 12)
    pairs = []
    for i in range(rows):
        if i == without:
            continue
        beside = 4 <= i < 12
        pairs.append((page.row('הסירה חזרה' if beside else 'הסירה חזרה אל המזח לפני הערב', 100 + i * STEP, 930),
                      page.row('והדייג ישב' if beside else 'והדייג ישב לתקן את הרשת שלו', 100 + i * STEP, 230 if beside else 460)))
    return page, pairs


def texts(lines):
    return [line.text for line in lines]


def test_the_photograph_is_found_and_the_print_is_not():
    page, _ = round_a_photo()
    art = pictures(page.scan)
    height, width = art.shape
    assert art[int(.18 * height):int(.29 * height), int(.35 * width):int(.65 * width)].all()
    assert not art[:, :int(.31 * width)].any() and not art[:, int(.69 * width):].any() and not art[int(.33 * height):].any()
    assert without_pictures(page.scan, art).getpixel((500, 300)) == (255, 255, 255)
    assert without_pictures(page.scan, art).getpixel((921, 300)) == page.scan.getpixel((921, 300))
    plain = Page()
    plain.row('הסירה חזרה אל המזח', 100, 900)
    art = pictures(plain.scan)
    assert not art.any() and without_pictures(plain.scan, art) is plain.scan


def test_rows_read_across_a_photograph_are_parted():
    page, pairs = round_a_photo()
    lines = [line for i, pair in enumerate(pairs) for line in ([across(*pair)] if 4 <= i < 12 else pair)]
    out = part_rows(lines, page.scan, pictures(page.scan), page.read)
    assert texts(out) == texts([line for pair in pairs for line in pair])
    for line, printed in zip(out, [line for pair in pairs for line in pair]):
        assert all(abs(a - b) < .006 for a, b in zip(line.box, printed.box))


def test_rows_read_across_the_white_between_two_columns_are_parted():
    page = Page()
    pairs = [(page.row('הסירה חזרה אל המזח לפני הערב', 100 + i * STEP, 930), page.row('והדייג ישב לתקן את הרשת שלו', 100 + i * STEP, 460))
             for i in range(24)]
    lines = [line for i, pair in enumerate(pairs) for line in ([across(*pair)] if 6 <= i < 12 else pair)]
    assert texts(part_rows(lines, page.scan, pictures(page.scan), page.read)) == texts([line for pair in pairs for line in pair])


def test_the_white_between_the_columns_is_seen_over_a_quotation_in_large_type():
    """The rows beside the quotation were read well. The one after it was not, and the next ones like it stand over the quotation."""
    page = Page()
    pairs = [(page.row('הסירה חזרה אל המזח לפני הערב', 100 + i * STEP, 930), page.row('והדייג ישב לתקן את הרשת שלו', 100 + i * STEP, 460))
             for i in range(24)]
    lines = [line for i, pair in enumerate(pairs) for line in ([across(*pair)] if i in (4, 5, 6, 11) else pair)]
    assert texts(part_rows(lines, page.scan, pictures(page.scan), page.read)) == texts([line for pair in pairs for line in pair])


def test_every_part_gets_its_own_words():
    """The rows are asked for in another order than they stand in: first those at the photograph, then those at the white strip."""
    page, pairs = round_a_photo(rows=0)
    pairs = [(page.row(f'הסירה {"אבגדהוזחטיכל"[i] * 4}' if 4 <= i < 12 else 'הסירה חזרה אל המזח לפני הערב', 100 + i * STEP, 930),
              page.row(f'והדייג {"אבגדהוזחטיכל"[i] * 3}' if 4 <= i < 12 else 'והדייג ישב לתקן את הרשת שלו', 100 + i * STEP, 230 if 4 <= i < 12 else 460))
             for i in range(24)]
    lines = [line for i, pair in enumerate(pairs) for line in (pair if i % 5 == 4 and i > 11 else [across(*pair)])]
    assert texts(part_rows(lines, page.scan, pictures(page.scan), page.read)) == texts([line for pair in pairs for line in pair])


def test_a_list_with_white_between_its_parts_stays_as_it_was_read():
    page = Page()
    lines = [across(page.row(f'פרק {"אבגדהוזחטי"[i % 10] * 3}', 100 + i * STEP, 930), page.row('עמוד', 100 + i * STEP, 300)) for i in range(20)]
    assert part_rows(lines, page.scan, pictures(page.scan), page.read) == lines


def test_a_row_that_runs_into_a_photograph_ends_at_its_edge():
    page, pairs = round_a_photo()
    lines = [line for pair in pairs for line in pair]
    row = pairs[6][0]
    row.words, row.box = [Word('הסירה'), Word('חזרה'), Word('ררר')], (.42, *row.box[1:])
    out = part_rows(lines, page.scan, pictures(page.scan), page.read)
    assert len(out) == len(lines) and out[12].text == 'הסירה חזרה' and out[12].box[0] > .67


def test_a_caption_and_the_row_beside_it_are_parted_at_the_edge_of_the_photograph():
    page, pairs = round_a_photo(without=12)
    caption = page.row('נמל קטן בקצה המפרץ לעת ערב', 100 + 12 * STEP - 8, 668)
    beside = page.row('הסירה שבה', 100 + 12 * STEP - 4, 790)
    lines = [line for pair in pairs for line in pair] + [across(beside, caption)]
    out = part_rows(lines, page.scan, pictures(page.scan), page.read)
    assert texts(out)[-2:] == ['הסירה שבה', 'נמל קטן בקצה המפרץ לעת ערב']


def table(rows, ruled=False):
    boxes = [row.box for row in rows]
    top, bottom, left, right = min(b[1] for b in boxes), max(b[3] for b in boxes), min(b[0] for b in boxes), max(b[2] for b in boxes)
    down = [(left + (right - left) * n / 2,) * 2 for n in range(3)]
    return Rows(Table([(top + (bottom - top) * n / len(rows),) * 2 for n in range(len(rows) + 1)], down), rows, ruled)


def test_the_text_at_both_sides_of_a_photograph_is_no_table():
    """heocr gives it as a table of two columns. Its rows go back to their places in the two columns."""
    page, pairs = round_a_photo()
    outside = [pair for i, pair in enumerate(pairs) if not 4 <= i < 12]
    lines = [right for right, _ in outside] + [left for _, left in outside]
    rows = [across(*pair) for pair in pairs[4:12]]
    out, tables = part_page(lines, [table(rows)], page.scan, pictures(page.scan), page.read)
    assert tables == [] and texts(out) == texts([right for right, _ in pairs] + [left for _, left in pairs])


def test_a_table_with_rules_and_a_list_in_two_columns_stay_tables():
    page, pairs = round_a_photo()
    outside = [line for i, pair in enumerate(pairs) if not 4 <= i < 12 for line in pair]
    ruled = table([across(*pair) for pair in pairs[4:12]], ruled=True)
    assert part_page(outside, [ruled], page.scan, pictures(page.scan), page.read)[1] == [ruled]
    page = Page()
    text = [page.row('הסירה חזרה אל המזח לפני הערב והדייג ישב לתקן את הרשת', 100 + i * STEP, 930) for i in range(10)]
    prices = table([across(page.row('לחם שחור', 500 + i * STEP, 930), page.row('שבעה', 500 + i * STEP, 300)) for i in range(6)])
    out, tables = part_page(text, [prices], page.scan, pictures(page.scan), page.read)
    assert out == text and tables == [prices]


def test_nothing_changes_when_the_parts_cannot_be_read():
    page, pairs = round_a_photo()
    lines = [line for i, pair in enumerate(pairs) for line in ([across(*pair)] if 4 <= i < 12 else pair)]
    art = pictures(page.scan)
    assert part_rows(lines, page.scan, art, lambda gray, boxes: []) == lines
    assert part_rows(lines, page.scan, art, lambda gray, boxes: [''] * len(boxes)) == lines


def test_a_row_read_as_two_that_cover_each_other_is_one_row():
    page, pairs = round_a_photo()
    lines = [line for pair in pairs for line in pair]
    whole = pairs[1][0]
    left, top, right, bottom = whole.box
    twice = Line([Word('המזח'), Word('לפני'), Word('הערב')], box=(left, top, left + .6 * (right - left), bottom))
    lines.insert(3, twice)
    whole.words, whole.box = [Word(word) for word in 'הסירה חזרה אל המז'.split()], (left + .4 * (right - left), top, right, bottom)
    out, _ = part_page(lines, [], page.scan, pictures(page.scan), page.read)
    assert texts(out) == ['הסירה חזרה אל המזח לפני הערב' if line is whole else line.text for line in lines if line is not twice]


def test_a_drawing_label_read_with_the_row_beside_it_is_parted_and_a_speaker_stays():
    for name, label in (('פסימום', True), ('דני', False)):
        page = Page()
        page.photo(330, 900, 670, 1100)
        lines = []
        for i in range(20):
            said = page.row('הסירה חזרה אל המזח', 100 + i * STEP, 460)
            if i == 9 or i in (4, 14) and not label:
                said = across(page.row(name, 100 + i * STEP, 460 + 18 + 12 * len(name)), said)
            lines.append(said)
        out = part_rows(lines, page.scan, pictures(page.scan), page.read)
        assert len(out) == 20 + label


def test_words_on_a_dark_ground_that_are_read_there_again_stay_and_those_of_a_photograph_go():
    page, pairs = round_a_photo()
    lines = [line for i, pair in enumerate(pairs) for line in pair]
    row = across(*pairs[6])
    row.words = [Word(word) for word in 'הסירה חזרה ארבעה כוכבים בלילה והדייג ישב'.split()]
    lines = [row if line is pairs[6][0] else line for line in lines if line is not pairs[6][1]]
    out = part_rows(list(lines), page.scan, pictures(page.scan), page.read)
    assert 'ארבעה כוכבים בלילה' not in texts(out) and {'הסירה חזרה', 'והדייג ישב'} <= set(texts(out))
    page.rows.append(('ארבעה כוכבים בלילה', (400, 100 + 6 * STEP, 600, 100 + 6 * STEP + TALL)))
    out = part_rows(list(lines), page.scan, pictures(page.scan), page.read)
    at = texts(out).index('ארבעה כוכבים בלילה')
    assert texts(out)[at - 1:at + 2] == ['הסירה חזרה', 'ארבעה כוכבים בלילה', 'והדייג ישב']


def test_a_small_row_inside_a_row_of_large_type_is_none():
    from heocr_proofreader.reading._apart import _without_edges

    def row(text, *box):
        return Line([Word(word) for word in text.split()], box=box)

    body = [row('הסירה חזרה אל הנמל עם ערב', .1, .1 + .02 * i, .45, .112 + .02 * i) for i in range(10)]
    title = row('הגשר נפתח בערב', .1, .40, .55, .43)
    feet = row('וחוזה חר רחוי בם', .15, .415, .50, .428)
    beside = row('המים היו שקטים', .6, .41, .9, .422)
    block = row('הסירה חזרה אל הנמל עם ערב והגשר נפתח בערב וכל המים היו שקטים', .1, .5, .45, .54)  # a box round several rows is no large type
    within = row('הגשר נפתח בערב', .1, .515, .45, .527)
    lines = [*body, title, feet, beside, block, within]
    assert _without_edges(lines) == [*body, title, beside, block, within]
