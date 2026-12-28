"""The foot of a magazine's page: number and title at the two edges, the issue and the season outside the text over the number."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word

BODY = ['הסירה עגנה ליד המזח הישן', 'והדייגים ירדו אל החוף', 'איש לא דיבר עד הערב', 'הפנס נדלק מעל השער', 'ואחר כך כבה', 'הנער ספר את הגלים',
        'וחיכה לאורו של הירח', 'רוח קלה עברה בסמטה', 'והביאה ריח של מלח', 'אז נסגרה הדלת']


def page(parts):
    """A scan with ink where the parts stand: (text, left, right, top)."""
    scan = Image.new('L', (1000, 1500), 246)
    draw = ImageDraw.Draw(scan)
    for text, left, right, top in parts:
        words = text.split()
        unit = (right - left) * 1000 / (sum(map(len, words)) + .6 * (len(words) - 1))
        x = right * 1000
        for word in words:
            draw.rectangle((x - unit * len(word), top * 1500 + 5, x, top * 1500 + 22), fill=30)
            x -= unit * (len(word) + .6)
    return scan


def line(text, left, right, top):
    return Line([Word(word) for word in text.split()], box=(left - .003, top, right + .003, top + .018))


def magazine(right_side, joined):
    """The parts as they are printed, and the rows as a reader joins them."""
    def place(left, right):
        return (left, right) if right_side else (1 - right, 1 - left)
    pitch, first = .024, .62
    text = [(row, *place(.10, .80), first + i * pitch) for i, row in enumerate(BODY[:-1])]
    last = BODY[-1], *((.60, .80) if right_side else (.60, .90)), first + 9 * pitch
    issue, season = ('גיליון 8', *place(.84, .90), last[3]), ('קיץ 1874', *place(.84, .91), last[3] + .8 * pitch)
    number, title = ('106', *place(.88, .90), .905), ('שני מכתבים', *place(.10, .22), .905)
    order = [number, title] if right_side else [title, number]
    rows = [line(*part) for part in text]
    if joined:
        both = [issue, last] if right_side else [last, issue]
        rows.append(line(' '.join(part[0] for part in both), min(issue[1], last[1]), max(issue[2], last[2]), last[3]))
    else:
        rows += [line(*last), line(*issue)]
    rows += [line(*season), line(' '.join(part[0] for part in order), min(number[1], title[1]), max(number[2], title[2]), .905)]
    return rows, page([*text, last, issue, season, number, title])


@pytest.mark.parametrize('right_side', [True, False])
@pytest.mark.parametrize('joined', [True, False])
def test_the_foot_is_not_text_however_it_was_joined(right_side, joined):
    rows, scan = magazine(right_side, joined)
    out = reading.layout(rows, scan)
    assert [row.text for row in out[:10]] == BODY
    assert not {row.kind for row in out[:10]} & {'page_number', 'running_head'}
    assert sorted((row.kind, row.text) for row in out[10:]) == [
        ('page_number', '106'), ('running_head', 'גיליון 8'), ('running_head', 'קיץ 1874'), ('running_head', 'שני מכתבים')]


def test_the_number_and_the_title_can_be_read_as_two_lines():
    rows, scan = magazine(True, False)
    foot = rows.pop()
    rows += [line('שני מכתבים', .10, .22, .905), line('106', .88, .90, .905)]
    assert foot.words[0].text == '106'
    assert [(row.kind, row.text) for row in reading.layout(rows, scan)[-2:]] == [('page_number', '106'), ('running_head', 'שני מכתבים')]


@pytest.mark.parametrize('issue', [True, False])
def test_with_white_under_the_page_on_the_scan_the_issue_tells_the_foot(issue):
    """Without the issue beside the text, such a row in the middle of the scan can as well be a row of a list."""
    rows, scan = magazine(True, True)
    if not issue:
        rows = rows[:-3] + [line(BODY[-1], .60, .80, rows[-3].box[1]), rows[-1]]
    taller = Image.new('L', (1000, 2000), 246)
    taller.paste(scan)
    for row in rows:
        left, top, right, bottom = row.box
        row.box = left, top * .75, right, bottom * .75
    kinds = {row.kind for row in reading.layout(rows, taller)}
    assert ('page_number' in kinds) == issue


def contents(gap):
    """Titles at the right, numbers of pages at the left."""
    parts = [(row, .55, .90, .62 + i * .03) for i, row in enumerate(BODY)]
    parts[-1] = (*parts[-1][:3], parts[-2][3] + gap)
    numbers = [(str(100 + 7 * i), .10, .13, part[3]) for i, part in enumerate(parts)]
    rows = [line(f'{part[0]} {number[0]}', number[1], part[2], part[3]) for part, number in zip(parts, numbers)]
    return rows, page([*parts, *numbers])


@pytest.mark.parametrize('gap', [.03, .06])
def test_the_last_row_of_a_list_with_numbers_is_no_foot(gap):
    rows, scan = contents(gap)
    before = [row.text for row in rows]
    assert rows[-1].box[3] > .90
    assert reading.foot_row(rows, scan, .018, .03, reading._labelled) is None
    assert [row.text for row in rows] == before


def test_a_last_row_of_text_that_ends_with_a_number_is_no_foot():
    rows = [line(text, .10, .80, .62 + i * .03) for i, text in enumerate(BODY[:-1])]
    last = 'הסירה הפליגה מן הנמל בשנת 1874', .10, .80, .905
    scan = page([(row.text, .10, .80, row.box[1]) for row in rows] + [last])
    assert reading.foot_row([*rows, line(*last)], scan, .018, .03, reading._labelled) is None
