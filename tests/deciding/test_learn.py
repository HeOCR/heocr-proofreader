from heocr_proofreader.deciding import check_weights, learn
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


def test_learning_ignores_the_same_point_encoding_differences_as_voting():
    texts = {'heocr': 'ש\u05b8\u05bc\u05c1ם', 'gemini': 'שׁ\u200f\u05bc\u05b8ם'}
    readings = {reader: reading_from_text(text, reader, reader) for reader, text in texts.items()}
    token = Token('a', texts['heocr'], [Choice(text, [reader]) for reader, text in texts.items()])
    assert learn(Weights(), 'pointed', readings, PageText('p', [TextLine('l', [token])])) == Weights()


def test_checked_page_compares_splits_without_requiring_one_token_per_word():
    def page(words, by='draft'):
        return PageText('p', [TextLine('l', [Token(str(i), word, by=by) for i, word in enumerate(words)])])

    final = page(['על', 'הגבעה'], by='user')
    assert check_weights(final, page(['על', 'הגבעה']), page(['עלהגבעה'])) == [0, 1]
