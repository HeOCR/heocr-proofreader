"""The slanted quotation marks of a magazine: one reader gives each of them as two marks."""
from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Line, Reading, Weights, Word

ROWS = [('הנער קרא "סירה" בקול', 'הנער קרא \'"סירה\'" בקול'), ('ואז אמר: "הביתה", וחזר', 'ואז אמר: \'"הביתה\'", וחזר')]


def text(first, second):
    """The page's rows as decided from the two readers' rows."""
    readings = {}
    for reader, rows in (('heocr', first), ('heocr-n2', second)):
        lines = []
        for i, row in enumerate(rows):
            words, right = [], .9
            for word in row.split():
                words.append(Word(word, (right - .1, .1 + i * .05, right, .13 + i * .05), sure=.99, letter_sure=(.99,) * len(word)))
                right -= .12
            lines.append(Line(words, box=(right, .1 + i * .05, .9, .13 + i * .05)))
        readings[reader] = Reading(reader, 'heocr', lines=lines)
    return decide('p1', readings, 'modern', Weights())


def plain(page):
    return [' '.join(token.text for token in line.tokens).replace('״', '"') for line in page.lines]


def test_a_doubled_mark_is_the_one_mark_that_the_other_reader_has():
    page = text(*zip(*ROWS))
    assert plain(page) == [row for row, _ in ROWS]
    assert not [token.text for token in page.tokens() if token.mark]


def test_on_such_a_page_a_word_that_the_other_reader_has_without_the_mark_goes_with_them():
    page = text([*(row for row, _ in ROWS), 'והדייג ענה: לא עכשיו'], [*(row for _, row in ROWS), 'והדייג ענה: לא עכשיו\'"'])
    assert plain(page)[-1] == 'והדייג ענה: לא עכשיו"'


def test_without_the_other_reader_and_such_a_page_the_two_marks_stay():
    assert plain(text(['והדייג ענה: לא עכשיו'], ['והדייג ענה: לא עכשיו\'"']))[-1].endswith('\'"')


def test_a_quotation_that_ends_with_another_one_keeps_both_marks():
    nested = 'הנער סיפר: "הוא קרא \'סירה\'"'
    assert plain(text([*(row for row, _ in ROWS), nested], [*(row for _, row in ROWS), nested]))[-1] == nested


def test_a_quotation_in_a_quotation_is_not_taken_for_a_doubled_mark_when_the_other_reader_lost_a_mark():
    page = text([*(row for row, _ in ROWS), 'הנער סיפר: הוא קרא \'סירה'], [*(row for _, row in ROWS), 'הנער סיפר: הוא קרא \'סירה\'"'])
    assert plain(page)[-1].endswith('\'"')
