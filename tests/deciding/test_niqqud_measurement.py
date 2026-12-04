import importlib
from pathlib import Path
import unicodedata

import pytest


@pytest.fixture
def experiment(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts'))
    return importlib.import_module('measure_niqqud')


def pointed_item(experiment, shown, readings):
    current = experiment.PointWord.parse(shown)
    voices = {name: experiment.PointWord.parse(text) for name, text in readings.items()}
    return experiment.Item(current, None, voices, experiment.contests(current, voices))


def test_marks_can_win_independently_without_changing_letters_or_punctuation(experiment):
    item = pointed_item(experiment, 'שַׁלֹם!', {
        'heocr': 'שַׁלֹם',
        'gemini': 'שָׁלַם',
        'heocr-n2': 'שָׂלֹם',
        'o1': 'שַׁלֹן',
    })
    assert unicodedata.normalize('NFD', experiment.predicted(item, experiment.Rates(), 'majority')) == (
        unicodedata.normalize('NFD', 'שָׁלֹם!')
    )
    assert {contest.agreement for contest in item.contested} == {'letters differ'}
    assert all('o1' not in contest.votes for contest in item.contested)


def test_holam_movement_is_a_single_choice_and_a_bare_word_abstains(experiment):
    item = pointed_item(experiment, 'חוֹל.', {
        'heocr': 'חֹול',
        'gemini': 'חֹול',
        'heocr-n2': 'חוֹל',
        'o1': 'חול',
    })
    [contest] = item.contested
    assert contest.kind == 'holam placement'
    assert 'o1' not in contest.votes
    assert experiment.predicted(item, experiment.Rates(), 'majority') == 'חֹול.'


def test_tied_mark_replacements_keep_the_displayed_mark(experiment):
    item = pointed_item(experiment, 'גָּל', {
        'heocr-n2': 'גַּל',
        'gemini': 'גֶּל',
    })
    assert experiment.predicted(item, experiment.Rates(), 'majority') == 'גָּל'
