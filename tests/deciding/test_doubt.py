from dataclasses import replace
import gzip
from importlib.resources import files

import pytest

from heocr_proofreader import deciding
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
    tokens = list(result.tokens())
    assert [token.review_cause for token in tokens] == ['', '', '', '', '', 'vocabulary']
    assert tokens[-1].mark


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


def test_single_n2_uses_margin_and_vocabulary_without_spending_a_quota(monkeypatch):
    monkeypatch.setattr(deciding, 'REVIEW_RATES', {
        ('confidence', 'n2:lt35'): (8, 20),
        ('confidence', 'n2:ge70'): (0, 20),
        ('confidence', 'vocabulary:00'): (4, 20),
    })
    reading = reading_from_text(' '.join(['שלום', 'קרפנטזב', *(['שלום'] * 32)]), 'heocr-n2', 'heocr')
    words = reading.lines[0].words
    for word in words:
        word.letter_margins = (96, 96)
    words[0].letter_margins = (29, 99)
    words[1].letter_margins = (65, 99)
    words[2].letter_margins = (29, 99)
    words[1].alternative = 'שלום'
    result = decide('p', {'heocr-n2': reading}, 'old', Weights())
    marks = [i for i, token in enumerate(result.tokens()) if token.mark]
    assert marks == [0, 1, 2]
    assert [token.mark for token in result.lines[0].tokens[:3]] == ['strong', 'soft', 'strong']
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
    assert third.mark and (third.text, third.why) == ('אחרון', 'missing')
    assert result.reader_family_count == 1


def test_n2_obvious_signs_stay_reviewable_even_at_high_margin(monkeypatch):
    monkeypatch.setattr(deciding, 'REVIEW_RATES', {
        ('signs',): (6, 20),
        ('confidence', 'n2:ge70'): (0, 20),
    })
    line = ['שלןם', 'גד0ל', *(['שלום'] * 32)]
    reading = reading_from_text(' '.join(line), 'heocr-n2', 'heocr')
    for index, word in enumerate(reading.lines[0].words):
        word.letter_margins = (0 if index == 0 else 100 if index == 1 else 85,)
    result = decide('p', {'heocr-n2': reading}, 'old', Weights())
    words = list(result.tokens())
    assert [token.mark for token in words[:5]] == ['strong', 'strong', '', '', '']
    assert sum(bool(token.mark) for token in words) == 2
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
