from heocr_proofreader.deciding.crop_review import Answer, UNKNOWN, consensus, frames, judge, plan
from heocr_proofreader.model import Choice, PageText, TextLine, Token


def page(*tokens):
    return PageText('p', [TextLine('l', list(tokens), box=(.1, .2, .9, .3))])


def word(id, text, bounds, *, exact=True):
    return Token(id, text, box=bounds, exact=exact)


def disputed(id='t', *, by='draft'):
    return Token(id, 'מַטֶּה', [Choice('מַטֶּה', ['gemini']), Choice('מַטֵּה', ['heocr']),
                               Choice('מַטָּה'), Choice('מִטָּה', ['heocr-n2'])],
                 'strong', 'points', (.4, .2, .6, .3), True, by)


def test_opt_in_frames_exact_words_and_measured_rtl_gaps():
    target = Token('t', '', [Choice('גפן', ['gemini']), Choice('', ['heocr'])],
                   'strong', 'missing', (.6, .2, .8, .3))
    scan = page(word('r', 'הנה', (.6, .2, .8, .3)), target,
                word('l', 'צומחת', (.2, .2, .4, .3)))
    assert frames(scan, (1000, 1000)) == []
    [gap] = frames(scan, (1000, 1000), mode='gemini')
    assert gap.gap and gap.target == (400, 200, 600, 300)
    assert gap.bounds[0] < 400 and gap.bounds[2] > 600
    assert not frames(scan, (1000, 1000), mode='gemini', ink=lambda row: [(390, 420)])
    [exact] = frames(page(disputed()), (1000, 1000), mode='local')
    assert exact.target == (400, 200, 600, 300) and not exact.gap


def test_estimated_places_require_distinct_ink_and_never_target_user_words():
    target = disputed()
    target.exact = False
    assert not frames(page(target), (1000, 1000), mode='gemini')
    assert not frames(page(target), (1000, 1000), mode='gemini', ink=lambda row: [(250, 420)])
    [located] = frames(page(target), (1000, 1000), mode='gemini', ink=lambda row: [(410, 570)])
    assert located.target == (410, 200, 570, 300)
    target.by = 'user'
    assert not frames(page(target), (1000, 1000), mode='gemini', ink=lambda row: [(410, 570)])


def test_only_reader_forms_can_win_and_original_is_untouched():
    start = page(disputed(), disputed('user', by='user'))
    answers = {'t': Answer('word', 'מִטָּה'), 'user': Answer('word', 'מִטָּה')}
    unchanged = judge(start, answers, pointed=True)
    assert unchanged is start
    result = judge(start, answers, pointed=True, mode='gemini')
    token, user = result.tokens()
    assert (token.text, token.mark, token.choices[0].readers) == ('מִטָּה', 'soft', ['heocr-n2'])
    assert (user.text, user.mark) == ('מַטֶּה', 'strong')
    assert next(start.tokens()).text == 'מַטֶּה'

    for out_of_set in [Answer('word', 'מַטָּה'), Answer('word', 'בשדה'), Answer('blank'), UNKNOWN]:
        token = next(judge(start, {'t': out_of_set}, pointed=True, mode='gemini').tokens())
        assert (token.text, token.mark) == ('מַטֶּה', 'strong')


def test_confirmation_can_be_soft_or_clear_and_points_are_comparable():
    start = page(disputed())
    for clear, expected in [(False, 'soft'), (True, '')]:
        answer = {'t': Answer('word', 'מַטֶּה')}
        token = next(judge(start, answer, pointed=True, mode='gemini', clear_confirmed=clear).tokens())
        assert (token.text, token.mark) == ('מַטֶּה', expected)
    answer = {'t': Answer('word', 'מטה')}
    assert next(judge(start, answer, pointed=True, mode='gemini').tokens()).mark == 'strong'
    assert next(judge(start, answer, pointed=False, mode='gemini').tokens()).mark == 'soft'


def test_positive_blank_can_select_an_existing_omission():
    token = Token('t', 'טל', [Choice('טל', ['gemini']), Choice('', ['heocr'])], 'strong', 'extra')
    result = next(judge(page(token), {'t': Answer('blank')}, pointed=False, mode='gemini').tokens())
    assert (result.text, result.mark) == ('', 'soft')


def test_a_review_plan_expires_when_a_reader_or_the_proofreader_changes_the_draft():
    draft = page(disputed(), disputed('unplanned'))
    outside = next(t for t in draft.tokens() if t.id == 'unplanned')
    outside.box = None
    review = plan(draft, (1000, 1000), mode='gemini')
    answers = {t.id: Answer('word', 'מִטָּה') for t in draft.tokens()}
    applied = judge(draft, answers, pointed=True, mode='gemini', review_plan=review)
    assert [token.text for token in applied.tokens()] == ['מִטָּה', 'מַטֶּה']
    outside.text = 'טל'
    assert judge(draft, answers, pointed=True, mode='gemini', review_plan=review) is draft


def test_local_consensus_is_more_than_half_and_uses_same_print_normalization():
    left = Answer('word', 'מַטֶּה')
    right = Answer('word', 'מַטֶּה')
    assert consensus([left, right, UNKNOWN], pointed=True) == left
    assert consensus([left, UNKNOWN], pointed=True) == UNKNOWN
    assert consensus([left, Answer('word', 'מטה')], pointed=True) == UNKNOWN
    assert consensus([left, Answer('word', 'מטה')], pointed=False) == left
