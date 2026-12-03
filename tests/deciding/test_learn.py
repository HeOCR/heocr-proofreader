from heocr_proofreader.deciding import learn
from heocr_proofreader.model import Choice, PageText, TextLine, Token, Weights, reading_from_text


def test_letters_and_points_learn_separately_without_mutating_input():
    readings = {name: reading_from_text('א', name, family) for name, family in [('heocr', 'heocr'), ('gemini', 'gemini')]}
    letters = Token('a', 'גדול', [Choice('גדול', ['heocr']), Choice('קטן', ['gemini'])])
    points = Token('b', 'שָׁם', [Choice('שָׁם', ['heocr']), Choice('שם', ['gemini'])])
    original = Weights()
    result = learn(original, 'pointed', readings, PageText('p', [TextLine('l', [letters, points])]))
    assert original == Weights()
    assert result.letters['pointed'] == {'heocr': [1, 1], 'gemini': [0, 1]}
    assert result.points['pointed'] == {'heocr': [1, 1], 'gemini': [0, 1]}
