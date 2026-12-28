"""Small rows low on a page are notes only when something says so: a mark, a rule over them, or a beginning at the text's margin."""
import pytest

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading import _labels

BODY = [Line([Word(w) for w in 'הסירה חזרה אל המזח לפני הערב'.split()], 'text', (.10, .10 + .03 * i, .48, .12 + .03 * i)) for i in range(6)]


def small(text, right, y, note=None, wide=.12):
    return Line([Word(w) for w in text.split()], 'footnote', (right - wide, y, right, y + .01), note=note)


def told(*rows, ruled=False, below=()):
    return [line.text for line in _labels([*BODY, *rows], set(map(id, below)), lambda box: ruled)]


def test_the_labels_of_a_drawing_are_no_notes():
    assert told(small('ענף הצפצפה', .40, .6), small('השורש', .20, .7), small('הראשון', .20, .71)) == ['ענף הצפצפה', 'השורש', 'הראשון']


@pytest.mark.parametrize('note', [
    small('המשך ההערה מן העמוד הקודם', .48, .7),  # no mark: it goes on from the page before
    small('המשך ההערה מן העמוד הקודם', .455, .7),  # set in a little
    small('1 ראו שם', .40, .7, note='1'),
    small('ibid 12', .20, .7),  # begins at the left
])
def test_a_note_stays_one(note):
    assert told(note) == []


def test_a_rule_over_the_rows_says_that_they_are_notes():
    row = small('הערה באמצע השורה', .35, .7)
    assert told(row, ruled=True) == told(row, below=[row]) == []


def test_the_rows_under_the_first_of_a_note_can_begin_anywhere():
    assert told(small('המשך ההערה מן העמוד הקודם', .48, .7, wide=.38), small('סוף', .30, .72, wide=.05)) == []


def test_without_text_over_them_nothing_is_said():
    assert _labels([small('שורה קטנה', .30, .7)], set(), lambda box: False) == []
