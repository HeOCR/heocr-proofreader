import pytest

from heocr_proofreader.deciding import decide, learn, line_choices
from heocr_proofreader.model import Weights, reading_from_text
from support import PAGES, canned


def reading(reader, family, text):
    return reading_from_text(text, reader, family)


def test_empty_and_single():
    assert list(decide('p', {}, 'unknown', Weights()).tokens()) == []
    one = reading('gemini', 'gemini', 'אחד שני')
    assert decide('p', {'gemini': one}, 'unknown', Weights()).text == 'אחד שני'


def test_printing_error_is_a_marked_choice_with_a_place():
    readers = {r: canned(r, PAGES[1]) for r in ('heocr', 'heocr-n2', 'gemini')}
    result = decide(PAGES[1], readers, 'old', Weights())
    token = next(t for t in result.tokens() if any(c.text == 'והגדןל' for c in t.choices))
    assert token.mark and token.box
    assert all(t.text in {c.text for c in t.choices} for t in result.tokens())


def test_alignment_tracks_insertions_and_line_breaks():
    readers = {'heocr': reading('heocr', 'heocr', 'אחד שני\nשלישי'),
               'gemini': reading('gemini', 'gemini', 'אחד נוסף שני שלישי')}
    result = decide('p', readers, 'unknown', Weights())
    assert result.text.replace('\n', ' ') == 'אחד נוסף שני שלישי'
    assert next(t for t in result.tokens() if t.text == 'נוסף').mark


def test_every_arrival_order_keeps_user_words_and_ids():
    from itertools import permutations
    from heocr_proofreader.model import Note, Token

    readers = {r: canned(r, PAGES[0]) for r in ('heocr', 'heocr-n2', 'gemini', 'claude')}
    for order in permutations(readers):
        seen = {}
        first = readers[order[0]]
        seen[first.reader] = first
        current = decide(PAGES[0], seen, 'old', Weights())
        token = next(current.tokens())
        token.text, token.by = 'מילהשלי', 'user'
        current.lines[0].tokens.insert(1, Token('added', 'נוסףשלי', by='user'))
        current.lines[0].kind = 'heading'
        current.lines[0].by = 'user'
        current.lines[0].starts = False
        current.notes = [Note('note', 'בדיקה', token.id)]
        original_id = token.id
        for name in order[1:]:
            seen[name] = readers[name]
            current = decide(PAGES[0], seen, 'old', Weights(), current)
            found = {t.id: t for t in current.tokens()}
            assert found[original_id].text == 'מילהשלי'
            assert found['added'].text == 'נוסףשלי'
            assert len(found) == len(list(current.tokens()))
            assert current.notes[0].token == original_id
            assert current.lines[0].kind == 'heading' and current.lines[0].starts is False


def test_line_choices_and_replacement_keep_matching_tokens():
    from heocr_proofreader.deciding import line_choices, replace_line
    readers = {'heocr': reading('heocr', 'heocr', 'אחד שני שלישי'),
               'gemini': reading('gemini', 'gemini', 'אחד אחר שלישי')}
    result = decide('p', readers, 'unknown', Weights())
    line = result.lines[0]
    assert {c.text for c in line_choices(result, line.id, readers)} == {'אחד שני שלישי', 'אחד אחר שלישי'}
    before = [t.id for t in line.tokens]
    changed = replace_line(result, line.id, 'אחד נוסף שלישי')
    after = changed.lines[0].tokens
    assert [t.text for t in after] == ['אחד', 'נוסף', 'שלישי']
    assert (after[0].id, after[2].id) == (before[0], before[2])
    assert all(t.by == 'user' for t in after)
    assert result.lines[0].text != changed.lines[0].text


def test_paste_conflict_defers_to_other_family():
    readers = {r.reader: r for r in [reading('gemini', 'gemini', 'אחד'),
                                       reading('gemini-pasted', 'gemini', 'שני'),
                                       reading('heocr', 'heocr', 'שלישי')]}
    token = next(decide('p', readers, 'unknown', Weights()).tokens())
    assert token.text == 'שלישי' and token.why == 'paste_disagrees'


def test_points_and_different_printed_signs_get_distinct_reasons():
    readers = {'heocr': reading('heocr', 'heocr', 'שָׁם אב״ג'),
               'gemini': reading('gemini', 'gemini', 'שם אב"ג')}
    tokens = list(decide('p', readers, 'unknown', Weights()).tokens())
    assert tokens[0].why == 'points'
    assert tokens[1].mark == 'soft' and tokens[1].review_cause == 'punctuation'
    assert {c.text for c in tokens[1].choices} == {'אב״ג', 'אב"ג'}


def test_weighted_reader_can_outvote_two_families():
    readers = {r.reader: r for r in [reading('heocr-n2', 'heocr', 'אחד'),
                                       reading('gemini', 'gemini', 'שני'),
                                       reading('claude', 'claude', 'שני')]}
    token = next(decide('p', readers, 'old', Weights()).tokens())
    assert token.text == 'אחד' and token.mark == 'soft'


def test_readers_disagreeing_only_on_maqaf_offer_both_exact_signs():
    readers = {'heocr': reading('heocr', 'heocr', 'שָׁם־כָּאן'),
               'gemini': reading('gemini', 'gemini', 'שָׁם-כָּאן')}
    token, = decide('p', readers, 'pointed', Weights()).tokens()
    assert (token.mark, token.review_cause) == ('soft', 'punctuation')
    assert {choice.text for choice in token.choices} == {'שָׁם־כָּאן', 'שָׁם-כָּאן'}


def test_a_lone_local_reader_flags_a_word_without_points_in_pointed_print():
    readers = {'heocr-n2': reading('heocr-n2', 'heocr', 'שָׁלוֹם ספר')}
    _, missing = decide('p', readers, 'pointed', Weights()).tokens()
    assert missing.mark == 'soft'


def test_point_comparison_ignores_encoding_and_direction_controls():
    readers = {
        'heocr': reading('heocr', 'heocr', 'ש\u05b8\u05bc\u05c1ם'),
        'gemini': reading('gemini', 'gemini', 'שׁ\u200f\u05bc\u05b8ם'),
    }
    assert not next(decide('p', readers, 'pointed', Weights()).tokens()).mark


def test_point_comparison_distinguishes_printed_meteg_and_holam():
    readers = {'heocr': reading('heocr', 'heocr', 'שָֽׁם וֹרֶד'),
               'gemini': reading('gemini', 'gemini', 'שָׁם וֺרֶד')}
    tokens = list(decide('p', readers, 'pointed', Weights()).tokens())
    assert [token.why for token in tokens] == ['points', 'points']


def test_gemini_letters_keep_their_signs_with_n2_points_on_matching_words():
    readers = {
        'gemini': reading('gemini', 'gemini', 'שֵׁם-כָּאן בַּיִת'),
        'heocr-n2': reading('heocr-n2', 'heocr', 'שָׁם־כַּאן דֶּלֶת'),
    }
    weights = Weights(points={'pointed': {'heocr-n2': [30, 30]}})
    draft = decide('p', readers, 'pointed', weights)
    matched, mismatched = draft.tokens()
    assert (matched.text, matched.why) == ('שָׁם-כַּאן', 'points')
    assert (mismatched.text, mismatched.why) == ('בַּיִת', 'letters')
    assert matched.mark and mismatched.mark
    assert [(c.text, c.readers) for c in matched.choices] == [
        ('שָׁם-כַּאן', []), ('שֵׁם-כָּאן', ['gemini']), ('שָׁם־כַּאן', ['heocr-n2']),
    ]
    assert {choice.text for choice in line_choices(draft, draft.lines[0].id, readers)} == {
        reader.text for reader in readers.values()
    }


def test_transferred_points_match_hebrew_presentation_forms_and_keep_direction():
    readers = {
        'gemini': reading('gemini', 'gemini', 'שׁ\u200fֵם'),
        'heocr-n2': reading('heocr-n2', 'heocr', 'שָׁם'),
    }
    weights = Weights(points={'pointed': {'heocr-n2': [30, 30]}})
    token, = decide('p', readers, 'pointed', weights).tokens()
    assert token.text == 'שָׁ\u200fם'
    assert token.why == 'points'


def test_when_the_points_winner_read_other_letters_keep_the_letter_winners_points():
    readers = {
        'gemini': reading('gemini', 'gemini', 'שֵׁם'),
        'heocr-n2': reading('heocr-n2', 'heocr', 'שָׁר'),
        'heocr': reading('heocr', 'heocr', 'שָׁם'),
    }
    learned = Weights(points={'pointed': {'heocr': [19, 25]}})
    token, = decide('p', readers, 'pointed', learned).tokens()
    assert token.text == 'שֵׁם'
    assert token.why == 'letters'


def test_pointed_draft_combines_observed_marks_and_keeps_its_letter_winners_signs():
    readers = {
        'gemini': reading('gemini', 'gemini', 'שָׁלַם!'),
        'heocr-n2': reading('heocr-n2', 'heocr', 'שַׂלֹם'),
        'heocr': reading('heocr', 'heocr', 'שַׂלַם'),
    }
    token, = decide('p', readers, 'pointed', Weights()).tokens()
    assert token.text == 'שַׁלַם!'
    assert token.mark
    assert token.choices[0].text == token.text and not token.choices[0].readers
    assert {choice.text for choice in token.choices[1:]} == {r.text for r in readers.values()}


def test_pasted_gemini_does_not_add_weight_to_the_api_point_vote():
    readers = {
        'gemini': reading('gemini', 'gemini', 'שָׁלַם'),
        'heocr-n2': reading('heocr-n2', 'heocr', 'שַׁלֹם'),
        'heocr': reading('heocr', 'heocr', 'שַׁלַם'),
    }
    token, = decide('p', readers, 'pointed', Weights()).tokens()
    assert token.text == 'שַׁלַם'
    readers['gemini-pasted'] = reading('gemini-pasted', 'gemini', 'שָׁלַם')
    pasted, = decide('p', readers, 'pointed', Weights()).tokens()
    assert pasted.text == token.text


@pytest.mark.parametrize(('gemini', 'n2', 'expected'), [
    ('הַגָּדוֹל', 'הגדול', 'הַגָּדוֹל'),
    ('הגדול', 'הַגָּדוֹל', 'הַגָּדוֹל'),
    ('הגדול', 'הַקָּטָן', 'הגדול'),
    ('הגדול', 'הגדול', 'הגדול'),
])
def test_draft_keeps_available_niqqud_only_when_letters_match(gemini, n2, expected):
    readers = {
        'gemini': reading('gemini', 'gemini', gemini),
        'heocr-n2': reading('heocr-n2', 'heocr', n2),
    }
    token, = decide('p', readers, 'pointed', Weights()).tokens()
    assert token.text == expected


def test_long_page_can_be_decided_again_promptly():
    from time import perf_counter

    words = [f'מילה{i:03d}' for i in range(450)]
    readings = {}
    for index, (reader, family) in enumerate([
        ('heocr-n2', 'heocr'), ('heocr', 'heocr'), ('gemini', 'gemini'), ('claude', 'claude'),
    ]):
        changed = words.copy()
        for position in range(20 + index, 440, 25):
            changed[position] += 'ט'
        changed[100:104] = [f'קטע{index}{i}' for i in range(4)]
        changed[210:212] = [''.join(changed[210:212])]
        changed.insert(315 + index, 'נוסף')
        readings[reader] = reading(reader, family, ' '.join(changed))

    start = perf_counter()
    draft = decide('p', readings, 'old', Weights())
    update = decide('p', readings, 'old', Weights(), current=draft)
    assert perf_counter() - start < 3
    assert len(update.text.split()) >= 449
    assert update.text == draft.text


def test_two_family_lead_varies_by_print_and_book_learning_keeps_letter_priors():
    readers = {r.reader: r for r in [reading('heocr-n2', 'heocr', 'ראשון'),
                                       reading('gemini', 'gemini', 'אחרון')]}
    weights = Weights()
    for print_kind, expected in [('old', 'ראשון'), ('modern', 'אחרון'), ('unknown', 'אחרון')]:
        draft = decide('p', readers, print_kind, weights)
        token = next(draft.tokens())
        assert token.text == expected
        assert token.mark and token.why == 'letters'
    draft = decide('p', readers, 'old', weights)
    token = next(draft.tokens())
    token.text, token.by = 'אחרון', 'user'
    for _ in range(2):
        weights = learn(weights, 'old', readers, draft)
    assert weights.letters['old']['gemini'] == [2, 2]
    assert decide('p', readers, 'old', weights.for_vote()).text == 'ראשון'


def test_extra_heocr_reader_adds_a_soft_mark_without_a_vote():
    readers = {r.reader: r for r in [reading('heocr-n2', 'heocr', 'ראשון'),
                                       reading('heocr', 'heocr', 'אחרון'),
                                       reading('gemini', 'gemini', 'ראשון')]}
    token = next(decide('p', readers, 'old', Weights()).tokens())
    assert (token.text, token.mark, token.why) == ('ראשון', 'soft', 'letters')


@pytest.mark.parametrize(('shown', 'correction', 'why'), [
    ('כתר', 'קשר', 'letters'),
    ('שָׁם', 'שֵׁם', 'points'),
    ('מיותר', '', 'missing'),
])
def test_disagreement_from_any_secondary_reader_is_marked(shown, correction, why):
    agreed = f'לפני {shown} אחרי'
    differing = f'לפני {correction} אחרי'
    readers = {r.reader: r for r in [
        reading('heocr-n2', 'heocr', agreed),
        reading('heocr', 'heocr', agreed),
        reading('heocr-extra', 'heocr', differing),
        reading('gemini', 'gemini', agreed),
    ]}
    token = next(t for t in decide('p', readers, 'old', Weights()).tokens() if t.text == shown)
    assert any(c.text == correction and c.readers == ['heocr-extra'] for c in token.choices)
    assert (token.mark, token.why) == ('soft', why)


def test_agreeing_local_readers_still_flag_missing_points_and_mixed_digits():
    words = 'שָׁלוֹם ספר ש2לם'
    readers = {r: reading(r, 'heocr', words) for r in ('heocr', 'heocr-n2')}
    draft = decide('p', readers, 'pointed', Weights())
    assert draft.text == words
    first, second, third = draft.tokens()
    assert not first.mark
    assert second.mark == 'soft' and second.review_cause == 'points'
    assert third.mark and third.review_cause == 'signs'
