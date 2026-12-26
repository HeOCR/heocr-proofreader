import pytest

from heocr_proofreader import deciding
from heocr_proofreader.deciding._doubt import word_evidence
from heocr_proofreader.model import Line, Reading, Weights, Word


@pytest.mark.parametrize('text', ['ב-23', 'ב־1948', '(ב-1948)', 'שב-12,', 'ה-70', 'מ-30.1%'])
def test_a_letter_before_a_number_is_no_malformed_word(text):
    assert word_evidence(text) == ''


@pytest.mark.parametrize('text', ['ג-23', 'ב23', 'ב-2א', 'ב-', 'ב-ט'])
def test_other_single_letters_are_still_a_sign_of_a_misreading(text):
    assert word_evidence(text) == 'signs'


def test_both_local_readers_agree_on_a_date_and_nothing_is_marked():
    def reading(name):
        words = 'הסירה חזרה ב-23 במאי'.split()
        return Reading(name, 'heocr', lines=[Line([Word(word) for word in words], box=(.1, .2, .9, .22))])

    readings = {name: reading(name) for name in ('heocr', 'heocr-n2')}
    line, = deciding.decide('p', readings, 'modern', Weights()).lines
    assert [token.mark for token in line.tokens] == [''] * 4
