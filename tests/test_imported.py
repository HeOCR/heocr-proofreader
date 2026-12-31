"""An existing transcription laid over a draft, on invented pages only."""

from heocr_proofreader import editing, imported
from heocr_proofreader.model import Line, PageText, Reading, TextLine, Token, Word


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


def test_niqqud_and_punctuation_are_not_suspects_and_full_spelling_is():
    out = imported.apply(page('בקר טוב, חבר'), 'בֹּקֶר טוב חבר.')
    assert suspects(out) == []
    assert words(out) == ['בֹּקֶר', 'טוב', 'חבר.']
    for small in ('hide', 'after'):
        out = imported.apply(page('בוקר טוב, חבר'), 'בֹּקֶר טוב חבר.', small=small)
        assert suspects(out) == [('בֹּקֶר', ['בֹּקֶר', 'בוקר'])]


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


def test_unclosed_brackets_and_quotes_are_soft_marked_when_asked():
    out = imported.apply(page('הוא אמר (שלום וחזר "הביתה ובא'), 'הוא אמר (שלום וחזר "הביתה ובא', integrity=True)
    assert {t.text for t in out.tokens() if t.why == 'unclosed'} == {'(שלום', '"הביתה'}
    plain = imported.apply(page('הוא אמר (שלום'), 'הוא אמר (שלום')
    assert not any(t.why == 'unclosed' for t in plain.tokens())


def test_clean_drops_quote_marks():
    assert imported.clean("אמר התחלהה ציטוט כאן סוףף ואז הלך") == "אמר ציטוט כאן ואז הלך"
    assert imported.clean("התחלה וסוף") == "התחלה וסוף"


def split(text, pages):
    starts, unsure = imported.cut_by_words(text, pages)
    return imported.parts_from(text, starts)


def test_the_cut_keeps_boundaries_in_step():
    pages = [["אחד", "שניים", "שלושה", "ארבעה"], ["חמישה", "ששה", "שבעה", "שמונה"], ["תשעה", "עשרה", "אחת", "שתים"]]
    text = "אחד שניים שלושה ארבעה חמישה ששה נוסף שבעה שמונה תשעה עשרה אחת שתים"
    cut = split(text, pages)
    assert cut == {0: "אחד שניים שלושה ארבעה", 1: "חמישה ששה נוסף שבעה שמונה", 2: "תשעה עשרה אחת שתים"}


def test_a_long_book_is_split_without_comparing_all_of_it_with_all_of_the_file(monkeypatch):
    import difflib
    import random

    rng = random.Random(5)
    vocabulary = ["".join(rng.choice("אבגדהוזחטיכלמנסעפצקרשת") for _ in range(rng.randint(2, 6))) for _ in range(2000)]
    typed = [rng.choices(vocabulary, [1 / (n + 3) for n in range(2000)], k=60) for _ in range(60)]
    read = [[word if rng.random() > .05 else word[:-1] + "ץ" for word in page] for page in typed]
    whole, compared = difflib.SequenceMatcher, []

    def spy(junk, a, b, autojunk=True):
        compared.append(len(a) * len(b))
        return whole(junk, a, b, autojunk)

    monkeypatch.setattr(imported.difflib, "SequenceMatcher", spy)
    cut = split("\n".join(" ".join(page) for page in typed), read)
    assert [cut[n].split() for n in range(60)] == typed
    assert sum(compared) < 60 * 60 * 60  # no more than each page with itself, where the whole book is 3,600 times one page


def test_a_passage_typed_in_another_place_does_not_pull_the_pages_apart():
    pages = [f"דף{n} מילה{n} שורה{n} סוף{n} עוד{n}".split() for n in range(6)]
    moved = pages[4] + pages[0] + pages[1] + pages[2] + pages[3] + pages[5]
    cut = split(" ".join(moved), pages)
    assert {n: cut[n].split() for n in (1, 2, 3)} == {n: pages[n] for n in (1, 2, 3)}


def test_there_is_no_cut_when_nothing_matches():
    assert imported.cut_by_words("אלף בית גימל דלת", [["זזזז", "חחחח"], ["טטטט", "יייי"]]) is None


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


def test_a_first_line_the_proofreader_called_text_stays_text():
    draft = page("גיליון 8 קיץ 2004", "היא הלכה אל הים")
    draft.lines[0].by = "user"
    out = imported.apply(draft, "היא הלכה אל הים")
    assert (out.lines[0].kind, out.lines[0].by) == ("text", "user")
    assert words(out)[:4] == ["גיליון", "8", "קיץ", "2004"] and not [t for t in out.tokens() if t.mark]


def marked(text):
    return {t.text: (t.mark, t.why) for t in text.tokens() if t.why}


def test_a_small_difference_is_marked_by_the_setting_and_the_mark_follows_a_change_of_it():
    draft = page('בקר טוב, חבר שלי')
    after = imported.apply(draft, 'בֹּקֶר טוב חבר. שלי', small='after')
    assert marked(after) == {'בֹּקֶר': ('soft', 'transcription_small'), 'טוב': ('soft', 'transcription_small'),
                             'חבר.': ('soft', 'transcription_small')}  # niqqud, a comma less, a full stop more
    assert suspects(after) == []  # not in the strong flow: looked at after the others
    shown = imported.apply(after, 'בֹּקֶר טוב חבר. שלי', small='show')  # the setting changed: the same words, marked again
    assert {mark for mark, _ in marked(shown).values()} == {'strong'}
    hidden = imported.apply(shown, 'בֹּקֶר טוב חבר. שלי', small='hide')
    assert marked(hidden) == {w: ('', 'transcription_small') for w in ('בֹּקֶר', 'טוב', 'חבר.')}  # kept, so it can be shown again
    assert imported.apply(hidden, 'בֹּקֶר טוב חבר. שלי', small='after') == after
    assert [c.text for c in after.lines[0].tokens[0].choices] == ['בֹּקֶר', 'בקר']  # the print's word is the other choice


def test_small_marks_leave_a_settled_word_and_an_unclosed_bracket_alone():
    draft = page('(בקר טוב חבר')
    draft.lines[0].tokens[1].by, draft.lines[0].tokens[1].text = 'user', 'טוב'
    out = imported.apply(draft, '(בֹּקֶר טוֹב חבר', integrity=True, small='show')
    assert marked(out)['(בֹּקֶר'][1] == 'transcription_small'
    settled = out.lines[0].tokens[1]
    assert (settled.text, settled.mark, settled.why, settled.choices) == ('טוב', 'soft', 'letters', [])  # untouched
    again = imported.apply(out, '(בֹּקֶר טוֹב חבר', integrity=True, small='hide')
    assert marked(again)['(בֹּקֶר'] == ('soft', 'unclosed')  # unmarked as small, so the integrity check may mark it
    assert marked(imported.apply(again, '(בֹּקֶר טוֹב חבר', integrity=True, small='show'))['(בֹּקֶר'] == ('soft', 'unclosed')


def test_the_points_of_a_letter_in_another_order_are_no_difference():
    typed, read = 'ת\u05bc\u05b4קרא', 'ת\u05b4\u05bcקרא'
    assert typed != read
    out = imported.apply(page(f'הספר {read} טוב'), f'הספר {typed} טוב', small='show')
    assert not [t for t in out.tokens() if t.mark or t.why] and words(out)[1] == typed


def test_the_kind_of_a_small_difference():
    kinds = {t.text: imported.difference(t) for t in imported.apply(
        page('ילד טוב, בגן שלום. ספר גדול'), 'יֶלֶד טוב בגן שָׁלום ספר גודל').tokens()}
    assert kinds == {'יֶלֶד': 'niqqud', 'טוב': 'punctuation', 'בגן': '', 'שָׁלום': 'punctuation', 'ספר': '', 'גודל': ''}


def test_niqqud_alone_is_marked_by_how_much_of_the_page_is_pointed():
    bare, full = 'ילד קטן הלך אל הים, ושב', 'יֶלֶד קָטָן הָלַךְ אֶל הַיָּם, וְשָׁב'
    for read, typed, seen in ((bare, bare.replace('קטן', 'קָטָן'), False), (full, full.replace('קָטָן', 'קָטָן'.replace('\u05b8', '\u05b7', 1)), True)):
        assert imported.pointed(page(read)) is seen
        typed = typed.replace(',', '')
        out = imported.apply(page(read), typed, small='after', niqqud=imported.AUTO)
        marks = {imported.difference(t): t.mark for t in out.tokens() if t.why}
        assert marks == {'niqqud': 'soft' if seen else '', 'punctuation': 'soft'}
        for niqqud, mark in (('after', 'soft'), ('hide', ''), (imported.AUTO, marks['niqqud'])):
            again = imported.remark(out, 'hide', niqqud=niqqud)
            assert {imported.difference(t): t.mark for t in again.tokens() if t.why} == {'niqqud': mark, 'punctuation': ''}


def redrawn(change, draft_rows, transcription, **options):
    """The page after ``change`` and one more draft: what a late reading or a changed setting does to an open page."""
    from heocr_proofreader.deciding._refresh import merge_current

    current = imported.apply(page(*draft_rows), transcription, **options)
    current = change(current)
    again = imported.apply(merge_current(page(*draft_rows), imported.held(current)), transcription, before=current, **options)
    return words(current), words(again), again


def test_a_word_the_proofreader_took_out_of_the_transcription_stays_out_when_the_page_is_drawn_again():
    from heocr_proofreader import editing

    rows, typed = ('הילד הלך אל הבית', 'הגדול ברחוב'), 'הילד הלך אל הבית הגדול מאוד ברחוב'
    for word in ('הלך', 'מאוד'):  # one that the print's reading has too, and one that only the typed file has
        def delete(text, word=word):
            return editing.apply(text, {'do': 'delete', 'token': next(t.id for t in text.tokens() if t.text == word)})
        before, after, _ = redrawn(delete, rows, typed)
        assert word not in before and after == before


def test_a_deleted_line_two_words_made_one_and_a_retyped_line_stay_as_the_proofreader_left_them():
    from heocr_proofreader import deciding, editing

    rows, typed = ('הילד הלך אל הבית', 'הגדול ברחוב השקט'), 'הילד הלך אל הבית הגדול ברחוב השקט'

    def one_word(text):
        first, second = text.lines[0].tokens[:2]
        text = editing.apply(text, {'do': 'type', 'token': first.id, 'text': first.text + second.text})
        return editing.apply(text, {'do': 'delete', 'token': second.id})

    for change in (lambda text: editing.apply(text, {'do': 'delete_line', 'line': 'l1'}), one_word,
                   lambda text: deciding.replace_line(text, 'l0', 'הנערה באה')):
        before, after, _ = redrawn(change, rows, typed)
        assert after == before


def test_a_word_the_proofreader_added_takes_no_other_words_place_and_keeps_its_own():
    from heocr_proofreader import editing

    def add(after):
        return lambda text: editing.apply(text, {'do': 'insert', 'text': 'תוספת',
                                                 'after': next(t.id for t in text.tokens() if t.text == after)})
    rows = ('הילד הלך אל הביח', 'הגדול ברחוב')
    before, after, again = redrawn(add('אל'), rows, 'הילד הלך אל הבית הגדול ברחוב')
    assert before == after == 'הילד הלך אל תוספת הבית הגדול ברחוב'.split()
    assert suspects(again) == [('הבית', ['הבית', 'הביח'])]
    before, after, _ = redrawn(add('הלך'), rows, 'הילד הלך מאוד אל הביח הגדול ברחוב')
    assert before == after == 'הילד הלך תוספת מאוד אל הביח הגדול ברחוב'.split()


def test_a_typed_line_made_a_running_head_is_not_put_in_a_second_time():
    from heocr_proofreader import editing

    before, after, _ = redrawn(lambda text: editing.apply(text, {'do': 'kind', 'line': 'l1', 'kind': 'running_head'}),
                               ('הילד הלך אל הבית', 'הגדול ברחוב', 'ואמר שלום לכולם'), 'הילד הלך אל הבית הגדול ברחוב ואמר שלום לכולם')
    assert after == before


def test_brackets_that_are_in_the_print_stay_in_the_typed_text():
    text = 'הספן שתק [...] והים\n[...] ענה לו בנו [הצעיר] בקול [צחוק]\n[...]\nסוף'
    assert imported.clean(text) == text
    assert imported.clean('[שם שהוסיפה הקלדנית]\nהספן שתק') == 'הספן שתק'
    out = imported.apply(page('הספן שתק [...] והים', '[...] ענה לו בנו [הצעיר] בקול'), 'הספן שתק [...] והים [...] ענה לו בנו [הצעיר] בקול', small='show')
    assert not [t for t in out.tokens() if t.mark]


def test_the_conventions_of_a_publisher_are_no_differences():
    typed = 'בית-ספר "ישן" אמר ר\' יוסי... ושוב – הלך\u00ad'
    for small in ('show', 'after'):
        out = imported.apply(page('בית־ספר ״ישן״ אמר ר׳ יוסי… ושוב — הלך'), typed, small=small)
        assert words(out) == typed.split() and not [t for t in out.tokens() if t.mark or t.why]
        assert not [t for t in imported.remark(out, 'show').tokens() if t.mark]
    out = imported.apply(page('בוקר טוב, חבר'), 'בוקר טוב. חבר', small='after')
    assert marked(out) == {'טוב.': ('soft', 'transcription_small')}  # a comma or a full stop is no convention


def test_a_dash_with_or_without_spaces_is_no_difference():
    for typed, read in (('הלך–וחזר מהים הקר–אמר הספן', 'הלך – וחזר מהים הקר — אמר הספן'), ('הלך – וחזר מהים', 'הלך—וחזר מהים'),
                        ('לך–וחזר\u00ad– ובא–ושב', 'לך — וחזר – ובא — ושב')):
        out = imported.apply(page(read), typed, small='show')
        assert words(out) == typed.split() and not [t for t in out.tokens() if t.mark or t.why]


def test_a_word_that_the_printed_line_broke_is_the_typed_word():
    out = imported.apply(page('הספן הביט אל האו־', 'פק הרחוק ושתק'), 'הספן הביט אל האופק הרחוק ושתק', small='show')
    assert words(out) == 'הספן הביט אל האופק הרחוק ושתק'.split() and not [t for t in out.tokens() if t.mark or t.why]


def test_a_maqaf_typed_as_a_space_is_a_small_difference_and_a_lost_space_a_real_one():
    for typed, read in (('ראה בית ספר קטן', 'ראה בית־ספר קטן'), ('ראה בית־ספר קטן', 'ראה בית ספר קטן')):
        out = imported.apply(page(read), typed, small='after')
        assert words(out) == typed.split() and [(t.mark, t.why) for t in out.tokens() if t.why] == [('soft', 'transcription_small')]
        assert [t.mark for t in imported.remark(out, 'show').tokens() if t.why] == ['strong']
        assert [t.mark for t in imported.remark(imported.remark(out, 'hide'), 'after').tokens() if t.why] == ['soft']
    assert suspects(imported.apply(page('ראה ספינה קטנה'), 'ראה ספינהקטנה'))


def test_a_real_mistake_beside_a_glued_dash_is_still_found():
    out = imported.apply(page('הים היה שקט – אבל הספן פחד — מאוד'), 'הים היה שקת–אבל הספן פחד–מאוד', small='show')
    assert [t.text for t in out.tokens() if t.mark] and words(out) == 'הים היה שקת–אבל הספן פחד–מאוד'.split()
    assert all('פחד' not in t.text for t in out.tokens() if t.mark)


def test_a_dash_or_dots_that_only_one_side_has_are_small():
    out = imported.apply(page('הים שקט – והספן ישן'), 'הים שקט והספן ישן [...]', small='after')
    assert {(t.mark, t.why) for t in out.tokens() if t.why} == {('soft', 'transcription_small')} and not suspects(out)


def test_words_divided_in_another_way_stay_so_when_the_page_is_drawn_again():
    for rows, typed in ((('הלך — וחזר אל האו־', 'פק הרחוק'), 'הלך–וחזר אל האופק הרחוק'), (('ראה בית־ספר — קטן',), 'ראה בית ספר–קטן')):
        def nothing(text):
            return text
        before, after, again = redrawn(nothing, rows, typed, small='after')
        assert before == after == typed.split() and not suspects(again)
        assert imported.apply(again, typed, small='after') == again


LEFT, RIGHT = 'ירד אל החוף ומצא שם סירה', 'הספן קם מוקדם בבוקר החורפי הזה'


def across(*, misread=()):
    """Two columns of three words a row, read across."""
    rows = []
    for n in range(2):
        rows.append(' '.join(RIGHT.split()[3 * n:3 * n + 3] + LEFT.split()[3 * n:3 * n + 3]))
    return [' '.join(dict(misread).get(word, word) for word in row.split()) for row in rows]


def test_a_passage_read_in_another_place_is_not_missing_and_asks_softly_where_it_belongs():
    out = imported.apply(page(*across()), f'{RIGHT} {LEFT}', small='after')
    assert words(out) == f'{RIGHT} {LEFT}'.split() and not suspects(out)
    assert {t.why for t in out.tokens() if t.mark} == {'transcription_moved'}
    assert all(t.mark == 'soft' for t in out.tokens() if t.why)


def test_a_misread_word_in_such_a_passage_shows_both_words():
    typed = 'אחד שניים שלושה ארבעה ים הר גן עץ פרח אור חול'
    read = ('ים הר גן עט פרח אור חול', 'אחד שניים שלושה ארבעה חמישה ששה שבעה שמונה')
    out = imported.apply(page(*read), typed + ' חמישה ששה שבעה שמונה', small='after')
    assert suspects(out) == [('עץ', ['עץ', 'עט'])] and words(out)[:11] == typed.split()


def test_two_words_that_stand_elsewhere_are_still_missing_and_extra():
    out = imported.apply(page('הספן קם מוקדם וירד אל החוף הרחוק'), 'וירד אל הספן קם מוקדם החוף הרחוק', small='after')
    assert {t.why for t in out.tokens() if t.mark} == {'transcription_missing', 'transcription_extra'}


def test_a_moved_passage_stays_so_when_the_page_is_drawn_again():
    rows = ('ים הר גן עט פרח אור חול', 'אחד שניים שלושה ארבעה חמישה ששה שבעה שמונה')
    typed = 'אחד שניים שלושה ארבעה ים הר גן עץ פרח אור חול חמישה ששה שבעה שמונה'

    def nothing(text):
        return text
    before, after, again = redrawn(nothing, rows, typed, small='after')
    assert before == after == typed.split() and suspects(again) == [('עץ', ['עץ', 'עט'])]


def test_the_file_is_right_stays_answered_until_another_word_is_read_there():
    from heocr_proofreader import editing
    from heocr_proofreader.deciding._refresh import merge_current

    typed = 'הילד הלך מאוד אל הבית הגדול ברחוב'  # "מאוד" is only in the file, "הישן" only on the scan
    rows = ('הילד הלך אל הביח', 'הגדול הישן ברחוב')
    current = imported.apply(page(*rows), typed)
    asked = [t for t in current.tokens() if t.mark]
    assert [t.why for t in asked] == ['transcription_extra', 'transcription', 'transcription_missing']
    for token in asked:
        current = editing.apply(current, {'do': 'choose', 'token': token.id, 'choice_text': token.choices[0].text})
    assert words(current) == typed.split() and not any(t.mark for t in current.tokens())

    def again(*read):
        return imported.apply(merge_current(page(*read), imported.held(current)), typed, before=current)
    def places(text):
        return [(t.id, t.text, t.by, t.settled_by, t.mark, t.why, t.choices) for t in text.tokens()]
    assert places(again(*rows)) == places(current)
    assert places(imported.apply(current, typed)) == places(current)  # the whole file matched from the start
    for read, reopened in ((('הילד הלך אל הבור', 'הגדול הישן ברחוב'), ('הבית', ['הבית', 'הבור'])),
                           (('הילד הלך אל הביח', 'הגדול החדש ברחוב'), ('', ['', 'החדש']))):
        new = again(*read)
        assert words(new) == typed.split()  # the word stays; only the question is asked again
        assert suspects(new) == [reopened]
        assert [t.by for t in new.tokens() if t.mark] == ['draft']
    for read in (('הילד הלך אל הבית', 'הגדול הישן ברחוב'),  # read as in the file now
                 ('הילד הלך מאוד אל הביח', 'הגדול הישן ברחוב')):
        new = again(*read)
        assert words(new) == typed.split() and not suspects(new)
        assert [t.text for t in new.tokens() if t.by == 'user'] == ['מאוד', 'הבית', '']


def small(typed, read):
    return [(t.text, t.choices[-1].text) for t in imported.apply(page(read), typed, small='show').tokens() if t.mark]


def test_a_run_of_dots_is_read_unevenly_but_typed_dots_are_checked():
    for read in ('הלך..', 'הלך.…', 'הלך….', 'הלך…'):
        assert small('הילד הלך... הביתה', f'הילד {read} הביתה') == []
    assert small('הילד הלך... הביתה', 'הילד הלך. הביתה') == [('הלך...', 'הלך.')]
    assert small('הילד הלך.. הביתה', 'הילד הלך... הביתה') == [('הלך..', 'הלך...')]


def slashes(typed, *read, small='show'):
    """What is marked when each reader read the page as given; the draft is the first one's."""
    readings = [Reading(f'r{n}', 'heocr', lines=[Line([Word(w) for w in row.split()]) for row in rows.split('\n')]) for n, rows in enumerate(read)]
    out = imported.apply(page(*read[0].split('\n')), typed, small=small, readings=readings)
    assert imported.remark(out, small, readings=readings) == out
    assert ' '.join(words(out)) == typed
    return [(t.text, t.choices[-1].text) for t in out.tokens() if t.why]


def test_a_slash_that_was_misread_or_not_typed():
    verse = 'הים כחול / והחול חם'
    assert slashes(verse, *['הים כחול | והחול חם'] * 2) == []  # misread
    assert slashes(verse, *['הים כחול והחול חם'] * 2) == slashes('הים כחול,/ והחול חם', *['הים כחול, והחול חם'] * 2) == []  # not read
    assert slashes('הים כחול והחול חם', *[verse] * 2) == [('', '/')]  # not typed


def test_a_slash_with_no_space_in_print_takes_none():
    row = 'באו ילדים{}ילדות רבים'
    printed = [row.format('/')] * 2
    assert slashes(printed[0], *printed) == []
    assert slashes(row.format(' / '), *printed) == [('ילדים / ילדות', 'ילדים/ילדות')]
    assert slashes(row.format(' /'), *printed) == [('ילדים /ילדות', 'ילדים/ילדות')]
    assert slashes(row.format('/ '), *printed) == [('ילדים/ ילדות', 'ילדים/ילדות')]


def test_a_printed_space_beside_a_slash_stays_and_a_single_one_may_be_balanced():
    row = 'הים כחול{}והחול חם'
    for slash in ('/', '//'):
        for printed in (f'{slash} ', f' {slash}'):
            both = [row.format(printed)] * 2
            assert slashes(both[0], *both) == slashes(row.format(f' {slash} '), *both) == []
            assert [read for _, read in slashes(row.format(slash), *both)] == [f'כחול{printed}והחול']
        both = [row.format(f' {slash} ')] * 2
        assert slashes(both[0], *both) == []
        assert slashes(row.format(f'{slash} '), *both) == [(f'כחול{slash}', f'כחול {slash}')]
        assert slashes(row.format(f' {slash}'), *both) == [(f'{slash}והחול', f'{slash} והחול')]
        assert slashes(row.format(slash), *both) == [(f'כחול{slash}והחול', f'כחול {slash} והחול')]
    both = [row.format(' / ')] * 2
    assert slashes(row.format('/'), *both, small='hide') == [('כחול/והחול', 'כחול / והחול')]  # counted, not marked


def test_nothing_is_said_of_a_space_that_the_print_does_not_show_for_sure():
    row = 'באו ילדים{}ילדות רבים'
    for typed in ('/', ' / ', '/ ', ' /'):
        assert slashes(row.format(typed), row.format('/'), row.format(' / ')) == []  # the readers do not agree
        assert slashes(row.format(typed), row.format('/')) == []  # only one reader
        assert slashes(row.format(typed), *['באו ילדים/\nילדות רבים'] * 2) == []  # the end of a printed line


def test_one_answer_puts_all_the_words_around_a_slash_right():
    printed = 'באו ילדים/ילדות רבים'
    readings = [Reading(f'r{n}', 'heocr', lines=[Line([Word(w) for w in printed.split()])]) for n in range(2)]
    out = imported.apply(page(printed), 'באו ילדים / ילדות רבים', small='show', readings=readings)
    place = next(t for t in out.tokens() if t.mark)
    assert imported.difference(place) == 'punctuation'
    fixed = editing.apply(out, {'do': 'choose', 'token': place.id, 'choice_text': place.choices[1].text})
    assert ' '.join(words(fixed)) == printed


def test_words_that_the_reader_joined_or_broke_are_no_difference_and_those_the_typist_joined_are():
    assert small('הילד הוא בבית הגדול', 'הילד הואבבית הגדול') == []
    assert small('הילד בבית הגדול', 'הילד בבית הגדו ל') == []
    draft = page('הילד לא הגדול')
    draft.lines[0].tokens[1].text = 'לא רק'  # one place with two words
    assert suspects(imported.apply(draft, 'הילד לא רק הגדול')) == []
    assert small('הילד הואבבית הגדול', 'הילד הוא בבית הגדול')
    assert small('ספר Tomוהוא הלך', 'ספר Tom והוא הלך')  # words in another language are not known here


def test_a_whole_line_is_missing_and_not_parts_of_two():
    rows = ['הבית הישן עומד', 'ליד הנהר', 'פתח אותו', 'סגור אותו', 'ולך משם', 'אל היער', 'עד הערב']
    typed = ' '.join(rows[:3] + rows[4:])
    out = imported.apply(page(*rows), typed)
    assert [[t.why for t in line.tokens] for line in out.lines[2:5]] == [['', ''], ['transcription_missing'] * 2, ['', '']]
    # Near the head or the foot of the page such a line would be taken for a part of it: something has to stay marked.
    assert any(t.why == 'transcription_missing' for t in imported.apply(page(*rows[2:5]), 'פתח אותו ולך משם').tokens())


def test_only_a_page_that_nobody_changed_is_laid_anew():
    laid = imported.apply(page('הילד הלך הביתה'), 'הילד הלך הביתה')
    assert imported.untouched(laid) and not imported.untouched(page('הילד הלך הביתה'))
    laid.lines[0].tokens[0].looked = True
    assert imported.untouched(laid)
    assert [t.looked for t in imported.seen_before(imported.apply(page('הילד הלך הביתה'), 'הילד הלך הביתה'), laid).tokens()] == [True, False, False]
    laid.lines[0].tokens[1].by = 'user'
    assert not imported.untouched(laid)
