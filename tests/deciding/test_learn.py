from heocr_proofreader.deciding import check_weights, decide, learn
from heocr_proofreader.model import Choice, PageText, TextLine, Token, Weights, reading_from_text


def test_clear_checked_point_evidence_changes_points_only():
    readings = {name: reading_from_text(word, name, family) for name, family, word in [
        ('heocr-n2', 'heocr', 'שָׁם־כַּאן'), ('gemini', 'gemini', 'שֵׁם-כָּאן'),
    ]}
    letters = Token('a', 'גדול', [Choice('גדול', ['heocr-n2']), Choice('קטן', ['gemini'])], by='user')
    points = [Token(f'b{i}', 'שָׁם־כַּאן', [Choice(reading.text, [name]) for name, reading in readings.items()],
                    by='user') for i in range(8)]
    original = Weights()
    result = learn(original, 'pointed', readings, PageText('p', [TextLine('l', [letters, *points])]))
    assert original == Weights()
    assert result.letters['pointed'] == {'heocr-n2': [1, 1], 'gemini': [0, 1]}
    assert result.point_evidence['pointed'] == {'heocr-n2': [16, 16], 'gemini': [0, 16]}
    assert decide('p', readings, 'pointed', original).text == 'שֵׁם-כָּאן'
    assert decide('p', readings, 'pointed', result.for_vote()).text == 'שָׁם-כַּאן'


def test_weak_point_comparison_keeps_the_priors_even_with_many_marks_per_word():
    readings = {name: reading_from_text(word, name, family) for name, family, word in [
        ('heocr', 'heocr', 'שָׁלוֹם'), ('gemini', 'gemini', 'שֶׁלּוּם'),
    ]}
    choices = [Choice(reading.text, [name]) for name, reading in readings.items()]
    for words in (['שָׁלוֹם'] * 4, ['שָׁלוֹם'] * 6 + ['שֶׁלּוּם'] * 3):
        final = PageText('p', [TextLine('l', [Token(str(i), word, choices, by='user') for i, word in enumerate(words)])])
        assert learn(Weights(), 'pointed', readings, final).for_vote() == Weights()


def test_legacy_counts_cannot_change_a_book_vote():
    legacy = Weights(letters={'old': {'gemini': [100, 100]}}, points={'pointed': {'gemini': [80, 100]}})
    assert legacy.for_vote() == legacy.learned_vote() == Weights()


def test_a_reader_win_against_one_opponent_does_not_change_an_unchecked_matchup():
    readings = {'heocr-n2': reading_from_text('שָׁם', 'heocr-n2', 'heocr'),
                'heocr': reading_from_text('שֵׁם', 'heocr', 'heocr')}
    choices = [Choice(reading.text, [name]) for name, reading in readings.items()]
    final = PageText('p', [TextLine('l', [Token(str(i), 'שָׁם', choices, by='user') for i in range(8)])])
    weights = learn(Weights(), 'pointed', readings, final).for_vote()
    assert weights.point_pairs == {'heocr:heocr-n2': 1}
    next_readings = {**readings, 'gemini': reading_from_text('שֵׁם', 'gemini', 'gemini')}
    assert decide('p', next_readings, 'pointed', Weights()).text == 'שֵׁם'
    assert decide('p', next_readings, 'pointed', weights).text == 'שֵׁם'


def test_learning_ignores_the_same_point_encoding_differences_as_voting():
    texts = {'heocr': 'ש\u05b8\u05bc\u05c1ם', 'gemini': 'שׁ\u200f\u05bc\u05b8ם'}
    readings = {reader: reading_from_text(text, reader, reader) for reader, text in texts.items()}
    tokens = [Token(str(i), texts['heocr'], [Choice(text, [reader]) for reader, text in texts.items()], by='user')
              for i in range(8)]
    assert learn(Weights(), 'pointed', readings, PageText('p', [TextLine('l', tokens)])) == Weights()


def test_checked_page_compares_splits_without_requiring_one_token_per_word():
    def page(words, by='draft'):
        return PageText('p', [TextLine('l', [Token(str(i), word, by=by) for i, word in enumerate(words)])])

    final = page(['על', 'הגבעה'], by='user')
    assert check_weights(final, page(['על', 'הגבעה']), page(['עלהגבעה'])) == [0, 1]
