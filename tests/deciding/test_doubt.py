from dataclasses import replace
import gzip
from importlib.resources import files

import pytest

from heocr_proofreader.deciding import decide
from heocr_proofreader.model import PageText, Weights, reading_from_text
from support import PAGES, all_read, open_madeup, wait_for


def draft(text):
    reading = reading_from_text(text, 'heocr', 'heocr')
    return decide('p', {'heocr': reading}, 'old', Weights())


@pytest.mark.parametrize('word', ['אxות', 'ש2לם', 'ז', 'מלךבת'])
def test_unexpected_signs_are_strong_and_never_rewritten(word):
    result = draft(word)
    token, = result.tokens()
    assert (token.text, token.mark, token.why) == (word, 'strong', 'one_family')


def test_vocabulary_handles_niqqud_prefixes_and_joined_words():
    result = draft('שָׁלוֹם וּשֶׁבַּבַּיִת בְּשָׁלוֹם־בַּבַּיִת י״ד 17 קרפנטזב')
    assert [token.mark for token in result.tokens()] == ['', '', '', '', '', 'soft']


def test_weakest_letter_and_fallback_line_confidence():
    reading = reading_from_text('שלום שלום\nשלום', 'heocr-n2', 'heocr')
    reading.lines[0].sure = .01
    reading.lines[0].words[0].sure = 1.0
    reading.lines[0].words[0].letter_sure = (1.0, 1.0, .76, 1.0)
    reading.lines[0].words[1].letter_sure = (1.0, 1.0, 1.0, 1.0)
    reading.lines[1].sure = .01
    result = decide('p', {'heocr-n2': reading}, 'old', Weights())
    assert [token.mark for token in result.tokens()] == ['strong', '', 'strong']


def test_two_local_voices_compare_without_changing_the_family_count():
    reader = reading_from_text('קרפנטזב', 'heocr-n2', 'heocr')
    same_family = replace(reader, reader='heocr')
    compared = replace(reader, reader='gemini', family='gemini')
    single = decide('p', {'n2': reader, 'h': same_family}, 'unknown', Weights())
    assert single.reader_family_count == 1
    assert not next(single.tokens()).mark
    two = decide('p', {'n2': reader, 'h': same_family, 'gemini': compared}, 'unknown', Weights())
    assert two.reader_family_count == 2
    assert not next(two.tokens()).mark


def test_page_strip_reports_family_count_even_when_there_are_no_marks(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        page = PAGES[0]
        wait_for(lambda: len((session.page_view(page)['text'] or {}).get('readings', [])) == 2)
        for token in session.store.text(page).tokens():
            if token.mark:
                session.edit(page, {'do': 'confirm', 'token': token.id})
        summary, = [p for p in session.book_view()['pages'] if p['id'] == page]
        assert (summary['strong'], summary['soft'], summary['reader_family_count']) == (0, 0, 1)
        assert PageText(page, readings=['heocr-n2', 'heocr']).reader_family_count == 1
    finally:
        session.close()


def test_bundled_lexicon_stays_under_three_megabytes():
    source = files('heocr_proofreader.deciding').joinpath('hebrew_words.txt.gz')
    assert 100_000 < len(gzip.decompress(source.read_bytes())) < 3_000_000


def test_known_alternative_breaks_only_a_near_tie_between_families():
    local = reading_from_text('שלום', 'heocr-n2', 'heocr')
    service = reading_from_text('קרפנטזב', 'gemini', 'gemini')
    readings = {'heocr-n2': local, 'gemini': service}
    token, = decide('p', readings, 'modern', Weights()).tokens()
    assert token.text == 'שלום' and token.mark and token.choices[0].text == 'שלום'
    weights = Weights(letters={'modern': {'gemini': [30, 30], 'heocr-n2': [20, 30]}})
    token, = decide('p', readings, 'modern', weights).tokens()
    assert token.text == 'קרפנטזב' and token.mark


def test_single_n2_uses_the_lowest_margin_with_lexical_penalty_and_ties():
    reading = reading_from_text(' '.join(['שלום', 'קרפנטזב', *(['שלום'] * 32)]), 'heocr-n2', 'heocr')
    words = reading.lines[0].words
    for word in words:
        word.letter_margins = (96, 96)
    words[0].letter_margins = (89, 99)
    words[1].letter_margins = (98, 99)  # 98 - 10, ahead of 89
    words[2].letter_margins = (89, 99)  # tied with word 0
    words[1].alternative = 'שלום'
    result = decide('p', {'heocr-n2': reading}, 'old', Weights())
    marks = [i for i, token in enumerate(result.tokens()) if token.mark]
    assert marks == [0, 1]  # floor(34 * .06)
    token = result.lines[0].tokens[1]
    assert token.text == words[1].text
    assert [(c.text, c.readers) for c in token.choices] == [(words[1].text, ['heocr-n2']), ('שלום', [])]


def test_unscored_words_keep_the_fallback_and_alternatives_are_not_votes():
    reading = reading_from_text('ש2לם שלום', 'heocr-n2', 'heocr')
    reading.lines[0].words[1].alternative = 'קרפנטזב'
    other = reading_from_text('ש2לם שלום', 'gemini', 'gemini')
    result = decide('p', {'heocr-n2': reading}, 'old', Weights())
    assert [t.mark for t in result.tokens()] == ['strong', '']
    result = decide('p', {'heocr-n2': reading, 'gemini': other}, 'old', Weights())
    assert all(not t.mark for t in result.tokens())
    assert result.text == 'ש2לם שלום'


def test_local_disagreement_marks_the_n2_word_without_changing_it():
    new = reading_from_text('קשר שלום אחרון', 'heocr-n2', 'heocr')
    old = reading_from_text('כתר שלום', 'heocr', 'heocr')
    new.lines[0].words[0].letter_margins = (99, 99, 99)
    result = decide('p', {'heocr-n2': new, 'heocr': old}, 'old', Weights())
    first, second, third = result.lines[0].tokens
    assert (first.text, first.mark, first.why) == ('קשר', 'soft', 'letters')
    assert not second.mark
    assert (third.text, third.mark, third.why) == ('אחרון', 'soft', 'missing')
    assert result.reader_family_count == 1


def test_n2_obvious_signs_do_not_spend_the_confidence_budget():
    line = ['שלןם', 'גד0ל', *(['שלום'] * 32)]
    reading = reading_from_text(' '.join(line), 'heocr-n2', 'heocr')
    for index, word in enumerate(reading.lines[0].words):
        word.letter_margins = (0 if index == 0 else 100 if index == 1 else 85,)
    result = decide('p', {'heocr-n2': reading}, 'old', Weights())
    words = list(result.tokens())
    assert [token.mark for token in words[:5]] == ['strong', 'strong', 'soft', 'soft', '']
    assert sum(bool(token.mark) for token in words) == 4
    assert result.text.split() == line


def test_pointed_print_drafts_letters_and_niqqud_with_separate_weights():
    local = reading_from_text('שָׁם חֶבֶר', 'heocr-n2', 'heocr')
    service = reading_from_text('שֵׁם סֵפֶר', 'gemini', 'gemini')
    readings = {'heocr-n2': local, 'gemini': service}
    learned = Weights(
        letters={'pointed': {'gemini': [0, 40], 'heocr-n2': [40, 40]}},
        points={'pointed': {'gemini': [40, 40], 'heocr-n2': [0, 40]}},
    )
    result = decide('p', readings, 'pointed', learned)
    same_letters, different_letters = result.lines[0].tokens
    assert (same_letters.text, same_letters.why) == ('שֵׁם', 'points')
    assert (different_letters.text, different_letters.why) == ('חֶבֶר', 'letters')
    assert decide('p', readings, 'old', learned).text == local.text


def test_a_bare_local_reading_cannot_remove_matching_points():
    n2 = reading_from_text('אוֹר חֶבֶר', 'heocr-n2', 'heocr')
    classic = reading_from_text('אור סֵפֶר', 'heocr', 'heocr')
    weights = Weights(
        letters={'pointed': {'heocr': [0, 40], 'heocr-n2': [40, 40]}},
        points={'pointed': {'heocr': [40, 40], 'heocr-n2': [0, 40]}},
    )
    result = decide('p', {'heocr-n2': n2, 'heocr': classic}, 'pointed', weights)
    first, second = result.lines[0].tokens
    assert (first.text, first.why) == ('אוֹר', 'points')
    assert (second.text, second.why) == ('חֶבֶר', 'letters')
    assert result.reader_family_count == 1


def test_point_review_keeps_the_word_and_fills_the_general_quota_from_other_words():
    line = ['שָׁלוֹם'] * 34
    reading = reading_from_text(' '.join(line), 'heocr-n2', 'heocr')
    for index, word in enumerate(reading.lines[0].words):
        word.letter_margins = (index + 1,)
    reading.lines[0].words[0].check_points = True
    reading.lines[0].words[-1].check_points = True
    result = decide('p', {'heocr-n2': reading}, 'pointed', Weights())
    tokens = list(result.tokens())
    assert [(i, t.mark, t.review_cause) for i, t in enumerate(tokens) if t.mark] == [
        (0, 'soft', 'points'), (1, 'soft', 'confidence'), (2, 'soft', 'confidence'), (33, 'soft', 'points')]
    assert tokens[0].why == 'reviewVowels' and result.text.split() == line
    assert len(tokens[0].choices) == 1


def test_point_review_preserves_strong_warnings_and_missing_points_and_stays_in_pointed_print():
    reading = reading_from_text('שָׁלוֹם שָׁלוֹם שלום', 'heocr-n2', 'heocr')
    for word in reading.lines[0].words:
        word.check_points = True
    reading.lines[0].words[0].sure = .5
    words = list(decide('p', {'heocr-n2': reading}, 'pointed', Weights()).tokens())
    assert words[0].mark == 'strong'
    assert (words[1].mark, words[1].why) == ('soft', 'reviewVowels')
    assert words[2].mark and words[2].why != 'reviewVowels'
    ordinary = decide('p', {'heocr-n2': reading}, 'old', Weights())
    assert all(t.why != 'reviewVowels' for t in ordinary.tokens())


def test_agreeing_readers_leave_one_point_mark_and_a_disagreement_stays_stronger():
    local = reading_from_text('שָׁלוֹם שָׁלוֹם', 'heocr-n2', 'heocr')
    for word in local.lines[0].words:
        word.check_points = True
    other = reading_from_text('שָׁלוֹם סֵפֶר', 'gemini', 'gemini')
    result = decide('p', {'heocr-n2': local, 'gemini': other}, 'pointed', Weights())
    first, second = result.tokens()
    assert (first.mark, first.why) == ('soft', 'reviewVowels')
    assert second.mark == 'strong' and second.why != 'reviewVowels'
