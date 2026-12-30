"""„ before a word is seen on the scan. The rows are drawn and the texts invented."""
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Line, Reading, Weights, Word
from heocr_proofreader.reading._low_quotes import low_quotes

W, H, LETTER, TOP = 1000, 1400, 24, 200
FOOT = TOP + LETTER


def strokes(draw, x, bottom, high=10, apart=4, joined=False):
    """Two leaning strokes that end at x."""
    for left in (x, x + 4 + apart):
        draw.polygon([(left, bottom), (left + 3, bottom), (left + 5, bottom - high), (left + 2, bottom - high)], fill=20)
    if joined:
        draw.rectangle((x + 3, bottom - high, x + 8 + apart, bottom - high + 1), fill=20)


def row(words, paint=lambda draw, x: None, kind='text', **scores):
    """Words of four letter-like forms each. ``paint`` gets the place right after the second word's first letter."""
    with Image.new('L', (W, H), 236) as gray:
        draw, right, line = ImageDraw.Draw(gray), 860, []
        for at, text in enumerate(words):
            for n in range(4):
                draw.rectangle((right - 18 - n * 24, TOP, right - n * 24, FOOT), outline=25, width=4)
            if at == 1:
                paint(draw, right + 4)
            line.append(Word(text, ((right - 90) / W, TOP / H, (right + (14 if at == 1 else 0)) / W, FOOT / H), **(scores if at == 1 else {})))
            right -= 140
        lines = [Line(line, kind, (.1, (TOP - 5) / H, .87, (FOOT + 6) / H))]
        low_quotes(gray, lines)
    return lines[0].words


@pytest.mark.parametrize('read, want', [
    ('"בואו', '„בואו'), ('בואו,"', '„בואו,"'), ('("בואו', '(„בואו'), ("'\"בואו", '„בואו'), ('„בואו', '„בואו')])
@pytest.mark.parametrize('joined', [False, True])
def test_a_low_mark_is_kept_whether_it_was_read_as_straight_or_left_out(read, want, joined):
    words = row(['אמר', read, 'הנה'], lambda draw, x: strokes(draw, x, FOOT + 1, joined=joined))
    assert [word.text for word in words] == ['אמר', want, 'הנה']


@pytest.mark.parametrize('paint', [
    lambda draw, x: strokes(draw, x, TOP + 11),  # the usual high mark
    lambda draw, x: draw.polygon([(x, FOOT + 5), (x + 3, FOOT + 5), (x + 5, FOOT - 4), (x + 2, FOOT - 4)], fill=20),  # a comma
    lambda draw, x: [draw.ellipse((x + n, FOOT - 3, x + n + 3, FOOT), fill=20) for n in (0, 8, 16)],  # dots
    lambda draw, x: draw.rectangle((x, FOOT - 9, x + 13, FOOT), fill=20),  # a blot
    lambda draw, x: strokes(draw, x + 24, FOOT + 1),  # apart from the word
    lambda draw, x: [draw.ellipse((x + n, FOOT - 7, x + n + 7, FOOT), fill=20) for n in (0, 9, 18)],  # larger dots
    lambda draw, x: (strokes(draw, x, FOOT + 1), draw.rectangle((x, TOP, x + 13, TOP + 4), fill=20)),  # the feet and the roof of a pale letter
    lambda draw, x: None])
def test_other_things_beside_the_word_change_nothing(paint):
    for read in ('"בואו', 'בואו'):
        assert [word.text for word in row(['אמר', read, 'הנה'], paint)] == ['אמר', read, 'הנה']


def test_a_speck_over_the_row_does_not_hide_the_mark():
    words = row(['אמר', 'בואו', 'הנה'], lambda draw, x: (strokes(draw, x, FOOT + 1), draw.rectangle((x, TOP - 13, x + 9, TOP - 7), fill=20)))
    assert words[1].text == '„בואו'


@pytest.mark.parametrize('upside_down', [False, True])
def test_a_scan_read_from_the_foot_up_gets_no_low_marks(upside_down):
    """Its high marks look low."""
    with Image.new('L', (W, H), 236) as gray:
        draw, lines = ImageDraw.Draw(gray), []
        for at in range(6):
            top = TOP + 60 * at
            for n in range(10):
                draw.rectangle((842 - n * 24, top, 860 - n * 24, top + LETTER), outline=25, width=4)
            strokes(draw, 864, top + LETTER + 1)
            lines.append(Line([Word('בואו', (.75, top / H, .874, (top + LETTER) / H)), Word('הנה', (.6, top / H, .74, (top + LETTER) / H))],
                              'text', (.6, (top - 5) / H, .874, (top + LETTER + 6) / H)))
        lines = lines[::-1] if upside_down else lines
        low_quotes(gray, lines)
    assert {line.words[0].text for line in lines} == {'בואו' if upside_down else '„בואו'}


def test_the_scores_stay_with_their_letters():
    def low(draw, x):
        strokes(draw, x, FOOT + 1)

    for read, before in (('"בואו', (.3, .9, .8, .7, .6)), ('בואו', (.9, .8, .7, .6))):
        word = row(['אמר', read, 'הנה'], low, letter_sure=before, letter_margins=before)[1]
        assert word.letter_sure == (1., .9, .8, .7, .6) and word.letter_margins == (100., .9, .8, .7, .6)


@pytest.mark.parametrize('other, mark', [('"בואו', ''), ('„בואו', ''), ('בואו', 'soft')])
def test_the_draft_keeps_the_low_mark_beside_a_reader_that_gives_a_straight_one(other, mark):
    def reading(reader, family, text):
        words = [Word(word, (.8 - n * .1, .1, .88 - n * .1, .13), sure=.99) for n, word in enumerate(('אמר', text, 'הנה'))]
        return Reading(reader, family, lines=[Line(words, box=(.6, .1, .88, .13))])

    for local, service in (('„בואו', other), (other, '„בואו')):
        page = decide('p1', {'heocr': reading('heocr', 'heocr', local), 'gemini': reading('gemini', 'gemini', service)}, 'modern', Weights())
        token = [token for token in page.tokens()][1]
        assert bool(token.mark) == bool(mark)
        if not mark:
            assert token.text == '„בואו'
            assert {choice.text for choice in token.choices} == {local, service}
