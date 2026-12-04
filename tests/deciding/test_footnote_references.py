import pytest

from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Weights, reading_from_text


@pytest.mark.parametrize(('reference', 'note', 'shown'), [
    ('זָהִיר⁶)', '⁶)', 'זָהִיר⁶)'),
    ('זָהִיר⁶)', '⁵)', "זָהִיר'"),
    ('זָעִיר⁶)', '⁶)', "זָהִיר'"),
    ('זֶהִיר⁶)', '⁶)', "זָהִיר'"),
])
def test_matching_note_anchors_an_observed_reference_without_changing_the_word(reference, note, shown):
    readings = {
        'gemini': reading_from_text(f'הַדָּג {reference}\n{note} צֶבַע שֶׁל מַיִם', 'gemini', 'gemini'),
        'heocr-n2': reading_from_text(f"הַדָּג זָהִיר'\n{note} צֶבַע שֶׁל מַיִם", 'heocr-n2', 'heocr'),
    }
    for reading in readings.values():
        reading.lines[1].kind = 'footnote'
    weights = Weights(letters={'pointed': {'heocr-n2': [80, 80]}})

    result = decide('p', readings, 'pointed', weights)
    token = result.lines[0].tokens[-1]
    assert token.text == shown
    assert token.mark
    assert {choice.text for choice in token.choices} == {reference, "זָהִיר'"}
