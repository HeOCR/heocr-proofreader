"""An existing transcription laid over a draft, on invented pages only."""

from heocr_proofreader import imported
from heocr_proofreader.model import PageText, TextLine, Token


def page(*rows, kinds=()):
    lines = []
    for n, row in enumerate(rows):
        kind = dict(kinds).get(n, 'text')
        lines.append(TextLine(f'l{n}', [Token(f'l{n}-{i}', w, mark='soft', why='letters') for i, w in enumerate(row.split())], kind=kind, paragraph=1))
    return PageText('p1', lines)


def words(text):
    return [t.text for t in text.tokens() if t.text]


def suspects(text):
    return [(t.text, [c.text for c in t.choices]) for t in text.tokens() if t.mark == 'strong']


def test_the_transcription_is_the_default_and_only_disagreements_are_suspects():
    draft = page('הילד הלך אל הבית', 'הגדול ברחוב')
    out = imported.apply(draft, 'הילד הלך אל הביח הגדול ברחוב')
    assert words(out) == 'הילד הלך אל הביח הגדול ברחוב'.split()
    assert suspects(out) == [('הביח', ['הביח', 'הבית'])]
    assert draft.lines[0].tokens[0].mark == 'soft'  # the draft is not changed
    assert all(t.mark == '' for t in out.tokens() if t.text != 'הביח')  # the OCR's own doubts are not suspects


def test_niqqud_punctuation_and_full_spelling_are_not_suspects():
    out = imported.apply(page('בוקר טוב, חבר'), 'בֹּקֶר טוב חבר.')
    assert suspects(out) == []
    assert words(out) == ['בֹּקֶר', 'טוב', 'חבר.']


def test_a_missing_and_an_extra_word():
    out = imported.apply(page('אחד שניים שלושה'), 'אחד שלושה ארבעה')
    marks = {t.id: (t.text, t.why) for t in out.tokens() if t.mark}
    assert ('', 'transcription_missing') in marks.values()  # "שניים" is not in the transcription
    assert any(why == 'transcription_extra' for _, why in marks.values())
    assert [t.text for t in out.tokens() if t.text] == ['אחד', 'שלושה', 'ארבעה']


def test_running_heads_and_page_numbers_are_left_alone():
    out = imported.apply(page('כותרת עליונה', 'הילד הלך', '17', kinds={0: 'running_head', 2: 'page_number'}.items()), 'הילד הלך')
    assert suspects(out) == []
    assert [t.text for t in out.lines[0].tokens + out.lines[2].tokens] == ['כותרת', 'עליונה', '17']


def test_a_word_the_proofreader_settled_is_never_touched_and_applying_twice_is_stable():
    draft = page('הילד הלך הביתה')
    draft.lines[0].tokens[1].text, draft.lines[0].tokens[1].by = 'הלכה', 'user'
    once = imported.apply(draft, 'הילד הלך הביתה')
    assert words(once) == ['הילד', 'הלכה', 'הביתה']
    assert imported.apply(once, 'הילד הלך הביתה') == once


def test_inserted_words_get_stable_ids():
    first = imported.apply(page('אחד שלושה'), 'אחד שניים שלושה')
    second = imported.apply(page('אחד שלושה'), 'אחד שניים שלושה')
    assert [t.id for t in first.tokens()] == [t.id for t in second.tokens()]
    assert imported.apply(first, 'אחד שניים שלושה') == first


def test_marks_that_are_not_in_the_print_are_cleaned():
    assert imported.clean('&&& שם היצירה / מחבר\n[כותרת שהוספה] / השיר') == 'שם היצירה / מחבר\nהשיר'


def test_split_by_page_start_anchors():
    text = 'א ב ג ד ה ו ז ח ט י כ ל'
    cut = imported.split(text, ['ה ו', 'ט י'], 3)
    assert cut == {0: 'א ב ג ד', 1: 'ה ו ז ח', 2: 'ט י כ ל'}
    assert imported.split(text, ['א ב', 'ט י'], 2) == {0: 'א ב ג ד ה ו ז ח', 1: 'ט י כ ל'}
    assert imported.split(text, ['ה ו'], 3) is None  # the anchors do not fit the pages
    assert imported.split(text, ['שלא קיים'], 2) is None


def test_anchors_from_highlighted_runs():
    runs = [('קדימה ', False), ('המילים ', True), ('הראשונות', True), (' ועוד', False), ('עמוד שני', True)]
    assert imported.anchors_in(runs) == ['המילים הראשונות', 'עמוד שני']


def test_unclosed_brackets_and_quotes_are_soft_marked_when_asked():
    out = imported.apply(page('הוא אמר (שלום וחזר "הביתה ובא'), 'הוא אמר (שלום וחזר "הביתה ובא', integrity=True)
    assert {t.text for t in out.tokens() if t.why == 'unclosed'} == {'(שלום', '"הביתה'}
    plain = imported.apply(page('הוא אמר (שלום'), 'הוא אמר (שלום')
    assert not any(t.why == 'unclosed' for t in plain.tokens())


def test_clean_drops_quote_marks():
    assert imported.clean("אמר התחלהה ציטוט כאן סוףף ואז הלך") == "אמר ציטוט כאן ואז הלך"
    assert imported.clean("התחלה וסוף") == "התחלה וסוף"


def test_split_global_keeps_boundaries_in_step():
    pages = [["אחד", "שניים", "שלושה", "ארבעה"], ["חמישה", "ששה", "שבעה", "שמונה"], ["תשעה", "עשרה", "אחת", "שתים"]]
    text = "אחד שניים שלושה ארבעה חמישה ששה נוסף שבעה שמונה תשעה עשרה אחת שתים"
    cut = imported.split_global(text, pages)
    assert cut == {0: "אחד שניים שלושה ארבעה", 1: "חמישה ששה נוסף שבעה שמונה", 2: "תשעה עשרה אחת שתים"}


def test_split_global_none_when_nothing_matches():
    assert imported.split_global("אלף בית גימל דלת", [["זזזז", "חחחח"], ["טטטט", "יייי"]]) is None


def test_unmatched_first_line_becomes_running_head():
    draft = page("גיליון 8 קיץ 2004", "היא הלכה אל הים")
    out = imported.apply(draft, "היא הלכה אל הים")
    assert out.lines[0].kind == "running_head"
    assert all(not t.mark for t in out.lines[0].tokens) and out.lines[0].tokens[0].text == "גיליון"
    assert not [t for t in out.tokens() if t.mark]


def test_a_two_line_foot_becomes_running_heads():
    draft = page("היא הלכה אל הים", "גיליון 8 קיץ", "2004 106")
    out = imported.apply(draft, "היא הלכה אל הים")
    assert [l.kind for l in out.lines] == ["text", "running_head", "running_head"]
    assert not [t for t in out.tokens() if t.mark]


def marked(text):
    return {t.text: (t.mark, t.why) for t in text.tokens() if t.why}


def test_a_small_difference_is_marked_by_the_setting_and_the_mark_follows_a_change_of_it():
    draft = page('בוקר טוב, חבר שלי')
    after = imported.apply(draft, 'בֹּקֶר טוב חבר. שלי', small='after')
    assert marked(after) == {'בֹּקֶר': ('soft', 'transcription_small'), 'טוב': ('soft', 'transcription_small'),
                             'חבר.': ('soft', 'transcription_small')}  # niqqud, a comma less, a full stop more
    assert suspects(after) == []  # not in the strong flow: looked at after the others
    shown = imported.apply(after, 'בֹּקֶר טוב חבר. שלי', small='show')  # the setting changed: the same words, marked again
    assert {mark for mark, _ in marked(shown).values()} == {'strong'}
    hidden = imported.apply(shown, 'בֹּקֶר טוב חבר. שלי', small='hide')
    assert marked(hidden) == {w: ('', 'transcription_small') for w in ('בֹּקֶר', 'טוב', 'חבר.')}  # kept, so it can be shown again
    assert imported.apply(hidden, 'בֹּקֶר טוב חבר. שלי', small='after') == after
    assert [c.text for c in after.lines[0].tokens[0].choices] == ['בֹּקֶר', 'בוקר']  # the print's word is the other choice


def test_small_marks_leave_a_settled_word_and_an_unclosed_bracket_alone():
    draft = page('(בוקר טוב חבר')
    draft.lines[0].tokens[1].by, draft.lines[0].tokens[1].text = 'user', 'טוב'
    out = imported.apply(draft, '(בֹּקֶר טוֹב חבר', integrity=True, small='show')
    assert marked(out)['(בֹּקֶר'][1] == 'transcription_small'
    settled = out.lines[0].tokens[1]
    assert (settled.text, settled.mark, settled.why, settled.choices) == ('טוב', 'soft', 'letters', [])  # untouched
    again = imported.apply(out, '(בֹּקֶר טוֹב חבר', integrity=True, small='hide')
    assert marked(again)['(בֹּקֶר'] == ('soft', 'unclosed')  # unmarked as small, so the integrity check may mark it
    assert marked(imported.apply(again, '(בֹּקֶר טוֹב חבר', integrity=True, small='show'))['(בֹּקֶר'] == ('soft', 'unclosed')
