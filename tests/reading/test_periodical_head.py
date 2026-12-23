"""The head of a periodical: the page's number, the title and the issue's number, joined by the readers in any way."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import deciding, reading
from heocr_proofreader.model import Line, Reading, Weights, Word

BODY = ('הרוח נשבה בסמטה ליד השער', 'ואיש לא ידע מאין באה הסירה', 'רק הנער עמד על הרציף וחיכה', 'עד שכבו כל הפנסים בנמל')
PAGE, TITLE, ISSUE = (.87, .96), (.45, .55), (.04, .13)  # where the three parts stand on the invented page


def scan(*parts):
    """A page with a block of ink for each word of the head: (text, left, right)."""
    page = Image.new('L', (1000, 1400), 246)
    draw = ImageDraw.Draw(page)
    for text, left, right in parts:
        words = text.split()
        unit = (right - left) * 1000 / (sum(map(len, words)) + .6 * (len(words) - 1))
        x = right * 1000
        for word in words:
            draw.rectangle((x - unit * len(word), 30, x, 47), fill=30)
            x -= unit * (len(word) + .6)
    return page


def lines(*heads):
    head = [Line([Word(word) for word in text.split()], box=(left - .004, .020, right + .004, .035)) for text, left, right in heads]
    return head + [Line([Word(word) for word in text.split()], box=(.04, .07 + i * .03, .96, .09 + i * .03)) for i, text in enumerate(BODY)]


WHOLE = scan(('עמוד 6', *PAGE), ('הכוכב', *TITLE), ('גליון 11', *ISSUE))


@pytest.mark.parametrize('heads', [
    [('עמוד 6 הכוכב', TITLE[0], PAGE[1]), ('גליון 11', *ISSUE)],
    [('הכוכב גליון 11', ISSUE[0], TITLE[1]), ('עמוד 6', *PAGE)],
    [('עמוד 6 הכוכב גליון 11', ISSUE[0], PAGE[1])],
])
def test_a_head_in_three_parts_is_not_text_however_it_was_joined(heads):
    out = reading.layout(lines(*heads), WHOLE)
    assert [(line.text, line.kind) for line in out[:3]] == [
        ('עמוד 6', 'page_number'), ('הכוכב', 'running_head'), ('גליון 11', 'running_head')]
    assert [line.text for line in out[3:]] == list(BODY)
    assert not {line.kind for line in out[3:]} & {'page_number', 'running_head'}
    assert out[0].box[0] > .8 and .4 < out[1].box[0] < out[1].box[2] < .6 and out[2].box[2] < .2


def test_the_page_number_reaches_the_finished_page_and_not_the_issue_number():
    local = Reading('heocr', 'heocr', lines=reading.layout(
        lines(('עמוד 6 הכוכב', TITLE[0], PAGE[1]), ('גליון 11', *ISSUE)), WHOLE))
    out = deciding.decide('p', {local.reader: local}, 'old', Weights())
    assert [line.text for line in out.lines if line.kind == 'page_number'] == ['6']
    assert [line.text for line in out.lines if line.kind not in ('page_number', 'running_head')] == list(BODY)


def test_a_head_line_reads_in_order_when_a_part_came_after_the_body():
    read = lines(('עמוד 6 הכוכב', TITLE[0], PAGE[1]), ('גליון 11', *ISSUE))
    out = reading.layout([read[0], *read[2:], read[1]], WHOLE)
    assert [line.text for line in out] == ['עמוד 6', 'הכוכב', 'גליון 11', *BODY]


def test_a_number_across_the_blank_does_not_take_the_last_word_of_the_title():
    page = scan(('מכתבים לעיר', .40, .60), ('12', .04, .065))
    read = lines(('מכתבים לעיר 12', .04, .60))
    assert reading._head_cells(read[0], page) is None
    out = reading.layout(read, page)
    assert {line.text: line.kind for line in out[:2]} == {'מכתבים לעיר': 'running_head', '12': 'page_number'}


@pytest.mark.parametrize('parts', [
    [('פרק 3', *PAGE), ('הסירה בנמל', .10, .30)],  # a row of a table of contents
    [('בשנת 1874 נמכרו כל', .52, .96), ('ארגזי התפוחים בשוק הישן', .04, .48)],  # a row of text over two columns
])
def test_other_rows_with_a_number_stay_whole(parts):
    text = ' '.join(part[0] for part in parts)
    out = reading.layout(lines((text, parts[-1][1], parts[0][2])), scan(*parts))
    assert (out[0].text, out[0].kind) == (text, 'text')
