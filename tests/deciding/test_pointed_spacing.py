import pytest

from heocr_proofreader.deciding import decide, line_choices
from heocr_proofreader.model import Weights, reading_from_text


@pytest.mark.parametrize(('local_word', 'box', 'expected'), [
    ('עָנָן!', (.2, .3, .4, .34), 'עָנָן!'),
    ('עָנָן!', None, 'עָנָן !'),
    ('עָנָן !', (.2, .3, .4, .34), 'עָנָן !'),
    ('עֲנָן!', (.2, .3, .4, .34), 'עָנָן !'),
])
def test_punctuation_attachment_uses_the_boxed_form_with_the_same_points(local_word, box, expected):
    local = reading_from_text(local_word, 'heocr-n2', 'heocr')
    local.lines[0].box = box
    local.lines[0].words[0].box = box
    cloud = reading_from_text('עָנָן !', 'gemini', 'gemini')
    weights = Weights(points={'pointed': {'gemini': [30, 30]}})
    readings = {'gemini': cloud, local.reader: local}
    result = decide('p', readings, 'pointed', weights)
    assert result.text == expected
    assert {choice.text for choice in line_choices(result, result.lines[0].id, readings)} >= {local_word}
