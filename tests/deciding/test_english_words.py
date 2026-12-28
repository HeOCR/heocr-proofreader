"""A quotation in English is no sign of a bad reading. A misread word in it is, and so is a stray Latin word in a Hebrew row."""
import gzip
from dataclasses import replace
from importlib.resources import files

import pytest

from heocr_proofreader.deciding import decide
from heocr_proofreader.deciding._english import english_row, is_english
from heocr_proofreader.model import Weights, reading_from_text


def marks(text, readers=('heocr', 'heocr-n2')):
    first = reading_from_text(text, readers[0], 'heocr')
    out = decide('p', {name: replace(first, reader=name) for name in readers}, 'modern', Weights())
    assert ' '.join(token.text for token in out.tokens()) == ' '.join(text.split())
    return [token.text for token in out.tokens() if token.mark]


@pytest.mark.parametrize('readers', [('heocr', 'heocr-n2'), ('heocr',)])
def test_a_quotation_has_no_marks_but_for_its_misread_words(readers):
    text = 'שלום שלום\nThe boats were tied to the wharf, and Mr. Charles walked home.\nHe stopped bchind the gate, carrying two baskets (p. 20)\nשלום שלום'
    assert marks(text, readers) == ['bchind']


def test_the_ends_of_a_quotation_reach_into_the_rows_beside_it():
    assert marks('שלום שלום the\nboats were tied near the wharf\nand waited. שלום שלום') == []


def test_a_stray_word_in_a_hebrew_row_stays_marked():
    assert marks('שלום שלום NIN שלום\nשלום ox שלום\nשלום the שלום') == ['NIN', 'ox', 'the']


def test_letters_of_two_scripts_in_one_word_stay_marked():
    assert marks('The boats were tied near the whאrf') == ['whאrf']


@pytest.mark.parametrize('word', ['walked', 'stopped', 'carries', 'colour', "boat's", 'I', 'THE', 'happiest', 'Charles', "doesn't"])
def test_regular_forms_are_known(word):
    assert is_english(word)


@pytest.mark.parametrize('word', ['tjme', 'Iunch', 'carlicr', 'xo', 'n', 'whArf', 'Zorbleton', '12', ''])
def test_misread_words_are_not(word):
    assert not is_english(word)


def test_two_words_are_no_quotation():
    assert not english_row(['wharf', 'boat']) and not english_row(['to', 'of', 'the', 'at'])


def test_the_list_stays_small():
    source = files('heocr_proofreader.deciding').joinpath('english_words.txt.gz')
    assert 100_000 < len(gzip.decompress(source.read_bytes())) < 3_000_000
