from collections import Counter
from dataclasses import replace

from heocr_proofreader.deciding import decide
from heocr_proofreader.editing import required_review
from heocr_proofreader.model import Line, Reading, Weights, Word


def printed(text, left, right, top):
    words = text.split()
    step = (right - left) / max(1, len(words))
    return Line([Word(word, (right - (i + 1) * step, top, right - i * step, top + .024))
                 for i, word in enumerate(words)], box=(left, top, right, top + .024))


def draft(ordinary, neural, current=None):
    return decide('p', {
        'heocr': Reading('heocr', 'heocr', lines=ordinary),
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=neural),
    }, 'old', Weights(), current)


def test_overlapping_fragments_share_one_printed_row_and_keep_alternatives():
    whole = printed('רוח קרירה נשבה מעל הים', .12, .88, .19)
    first = printed('רוח קרירה נשבה', .42, .88, .19)
    second = printed('קרירה נשבה מעל היום', .12, .73, .19)
    following = printed('הסירה הקטנה שבה הביתה', .25, .88, .23)
    out = draft([whole, following], [first, second, following])
    assert [line.text for line in out.lines] == ['רוח קרירה נשבה מעל היום', following.text]
    assert out.lines[0].box == whole.box
    assert {c.text for c in out.lines[0].tokens[-1].choices} == {'הים', 'היום'}
    assert [first.text, second.text] == ['רוח קרירה נשבה', 'קרירה נשבה מעל היום']


def test_disjoint_verse_halves_can_repeat_words():
    right = printed('רוח טובה', .61, .90, .20)
    left = printed('רוח טובה', .14, .46, .20)
    out = draft([right, left], [right, left])
    assert [line.text for line in out.lines] == [right.text, left.text]


def test_split_verse_rows_follow_the_boxes_when_the_peer_joins_them():
    from heocr_proofreader.model import reading_from_text

    a = printed('רוח טובה', .59, .90, .20)
    b = printed('נשבה בלילה', .16, .47, .203)
    c = printed('כוכב קטן', .56, .90, .24)
    d = printed('זרח מעלינו', .14, .48, .241)
    whole = [printed(f'{a.text} {b.text}', .16, .90, .20),
             printed(f'{c.text} {d.text}', .14, .90, .24)]
    cloud = reading_from_text('\n'.join(row.text for row in whole), 'gemini', 'gemini')
    neural = Reading('heocr-n2', 'heocr', lines=[a, c, b, d])
    local = Reading('heocr', 'heocr', lines=whole)
    out = decide('p', {r.reader: r for r in (cloud, local, neural)}, 'pointed', Weights())
    assert [line.text for line in out.lines] == [line.text for line in [a, b, c, d]]
    assert not any(token.mark for token in out.tokens())
    assert neural.lines == [a, c, b, d]


def test_parallel_columns_keep_the_source_order_without_joined_peer_rows():
    a = printed('רוח טובה', .59, .90, .20)
    b = printed('נשבה בלילה', .16, .47, .203)
    c = printed('כוכב קטן', .56, .90, .24)
    d = printed('זרח מעלינו', .14, .48, .241)
    columns = [a, c, b, d]
    assert [line.text for line in draft(columns, columns).lines] == [line.text for line in columns]


def test_joined_peer_boxes_cannot_interleave_sustained_prose_columns():
    right = [printed('הרוח הטובה נשבה מן ההרים עד הכפר', .51, .93, .15+i*.029) for i in range(12)]
    left = [printed('הגשם ירד על הסירה ליד רציף האבן', .08, .49, .15+i*.029) for i in range(12)]
    joined = [printed(f'{a.text} {b.text}', .08, .93, a.box[1]) for a, b in zip(right[::4], left[::4])]
    result = draft(joined, right+left)
    assert [line.box for line in result.lines] == [line.box for line in right+left]


def test_two_read_rows_cover_one_tall_unread_region():
    a = printed('רוח טובה נשבה מן הים', .15, .88, .30)
    b = printed('הסירה שכנה ליד הנהר', .18, .87, .329)
    unread = Line(box=(.14, .30, .89, .353))
    out = draft([unread], [a, b])
    assert [row.text for row in out.lines] == [a.text, b.text]
    assert not any(required_review(token) for token in out.tokens())


def test_a_read_row_on_either_side_does_not_cover_unread_ink():
    a = printed('רוח טובה נשבה מן הים', .15, .88, .30)
    b = printed('הסירה שכנה ליד הנהר', .18, .87, .36)
    unread = Line(box=(.14, .30, .89, .384))
    out = draft([unread], [a, b])
    assert [token.box for token in out.tokens() if required_review(token)] == [unread.box]


def test_a_tall_box_does_not_clear_the_next_printed_baseline():
    high = printed('זאת השורה הראשונה שבדף', .15, .88, .30)
    high.box = (.15, .30, .88, .346)
    unread = Line(box=(.24, .336, .88, .346))
    low = printed('הסירה שכנה ליד הנהר', .18, .87, .356)
    out = draft([high, unread, low], [high, low])
    assert [token.box for token in out.tokens() if required_review(token)] == [unread.box]


def test_the_second_local_reader_supplies_a_row_with_no_anchor_box():
    high = printed('רוח טובה נשבה מן הים', .15, .88, .30)
    mid = printed('בינתיים חלף הגשם מעל הכפר', .22, .88, .33)
    low = printed('הסירה שכנה ליד הנהר עם דייגים חדשים', .18, .87, .36)
    # Force the more verbose but incomplete reader to supply the page layout.
    fragment = printed('הרוח הטובה נשבה מן הים עוד ועוד כל הזמן במשך כל הלילה הקר', .15, .88, .30)
    out = draft([high, mid, low], [fragment, low])
    assert len(out.lines) == 3
    assert out.lines[1].text == mid.text
    assert out.lines[1].box == mid.box
    assert all(token.mark for token in out.lines[1].tokens)


def test_a_short_unread_fragment_does_not_mark_every_word_in_the_row():
    whole = printed('רוח טובה נשבה מן הים', .15, .88, .30)
    fragment = Line(box=(.55, .30, .88, .324))
    following = printed('הסירה שכנה ליד הנהר', .18, .87, .36)
    out = draft([fragment, following], [whole, following])
    assert out.lines[0].text == whole.text
    assert not any(token.mark == 'strong' for token in out.lines[0].tokens)


def test_a_preferred_reader_cannot_leave_a_whole_boxed_row_blank():
    from heocr_proofreader.model import reading_from_text

    top = printed('רוח טובה נשבה מן הים', .15, .88, .30)
    row = printed('בינתיים חלף הגשם מעל הכפר', .22, .88, .33)
    bottom = printed('הסירה שכנה ליד הנהר', .18, .87, .36)
    local = Reading('heocr', 'heocr', lines=[top, row, bottom])
    cloud = reading_from_text(f'{top.text}\n{bottom.text}', 'gemini', 'gemini')
    result = decide('p', {r.reader: r for r in (local, cloud)}, 'modern', Weights())
    actual = next(line for line in result.lines if line.box == row.box)
    assert actual.text == row.text
    assert all(token.mark == 'strong' for token in actual.tokens)


def test_nested_unread_boxes_make_one_stop_at_the_larger_box():
    small = Line(box=(.21, .08, .24, .10))
    large = Line(box=(.17, .08, .24, .106))
    a = printed('רוח טובה נשבה מן הים', .15, .88, .30)
    out = draft([small, a], [large, a])
    assert [token.box for token in out.tokens() if required_review(token)] == [large.box]


def test_cloud_joined_verse_places_both_boxed_halves_once():
    from heocr_proofreader.model import reading_from_text

    first = printed('גשר קטן', .61, .91, .21)
    second = printed('נישא מעל הנהר', .14, .45, .21)
    third = printed('רוח קרירה', .61, .91, .26)
    fourth = printed('חלפה בין העצים', .15, .44, .26)
    note = printed('כאן בא הסבר קצר', .6, .88, .76)
    note.kind = 'footnote'
    columns = [first, third, note, second, fourth]
    for line in columns:
        for word in line.words:
            word.exact = True
    boxed = Reading('heocr', 'heocr', lines=columns)
    neural = Reading('heocr-n2', 'heocr', lines=columns)
    joined = reading_from_text(f'{first.text} {second.text}\n{third.text} {fourth.text}\n{note.text}', 'gemini', 'gemini')
    result = decide('p', {r.reader: r for r in (neural, boxed, joined)}, 'pointed', Weights())
    assert [line.text for line in result.lines] == [line.text for line in (first, second, third, fourth, note)]
    assert not any(required_review(token) for token in result.tokens())
    assert boxed.lines == columns and neural.lines == columns


def test_local_reading_fills_unread_first_row_and_marks_only_its_words():
    opening = printed('הסירה הפליגה מעבר לגשר עם אור ראשון של בוקר', .10, .90, .20)
    following = printed('הרוח עוד נשבה מעבר לים', .20, .90, .24)
    tail = printed('ומנגד הנהר הכחול כבר נצבע באור הזהוב', .12, .90, .28)
    unread = Line(box=(.11, .202, .89, .223))
    # The other local reading still wins the anchor by its later rows.
    neural_tail = printed('ומנגד הנהר הכחול כבר נצבע באור הזהוב עם זריחת שמש', .12, .90, .28)
    bottom = printed('דייגים יצאו בסירה חדשה אל המים כשעלה השחר', .12, .90, .32)
    out = draft([opening, following, tail], [unread, following, neural_tail, bottom])
    assert [line.text for line in out.lines[:2]] == [opening.text, following.text]
    assert len(out.lines[0].tokens) == 9
    assert all(t.mark == 'strong' and t.why == 'missing' and t.box for t in out.lines[0].tokens)
    assert all(t.text and not t.mark for t in out.lines[1].tokens)


def test_locally_read_row_between_matches_keeps_its_measured_words():
    before = printed('מעל הגן זרח הירח', .15, .86, .20)
    middle = printed('נחל קטן זרם בשקט', .16, .83, .24)
    after = printed('ובבוקר קמו כולם', .17, .80, .28)
    for word in middle.words:
        word.exact = True

    result = draft([before, middle, after], [before, after])
    line = next(line for line in result.lines if line.box == middle.box)
    assert line.text == middle.text
    assert [token.box for token in line.tokens] == [word.box for word in middle.words]
    assert all(token.mark and not required_review(token) for token in line.tokens)

    # The peer's exact word boxes support a soft reading even at the edge.
    unbounded = draft([middle, after], [after])
    line = next(line for line in unbounded.lines if line.box == middle.box)
    assert line.text == middle.text
    assert all(token.mark == 'soft' and not required_review(token) for token in line.tokens)

    middle.kind = 'heading'
    heading = next(line for line in draft([middle, after], [after]).lines if line.kind == 'heading')
    assert heading.text == middle.text
    assert all(token.mark == 'soft' and not required_review(token) for token in heading.tokens)


def test_inline_label_read_by_a_peer_is_separate_from_its_first_word():
    body = printed('רוח קטנה עברה בשדות', .15, .82, .20)
    label = (.830, .207, .847, .216)
    peer = Line([Word('טו.', label, exact=True), *body.words], box=(.15, .20, .847, .224))
    following = printed('בין העצים רחשו עלים', .16, .83, .25)
    last = printed('טל בהיר נפל על הדשא הרך', .20, .86, .30)

    result = draft([peer, following], [Line(box=label), body, following, last])
    line = next(line for line in result.lines if line.box == body.box)
    assert line.text == f'טו. {body.text}'
    marker, word, *_ = line.tokens
    assert marker.box == label and marker.mark == 'soft'
    assert marker.choices[0].readers == ['heocr']
    assert all('טו.' not in choice.text for choice in word.choices)
    assert not any(required_review(token) for token in line.tokens)
    assert sum(token.text == marker.text for token in result.tokens()) == 1


def test_unread_note_fragment_keeps_a_soft_place_beside_the_note():
    note = printed('סימן זה בא בתחילת הבית', .13, .78, .20)
    note.kind = 'footnote'
    fragment = (.787, .201, .809, .221)
    unread = (.23, .26, .81, .28)

    result = draft([note], [Line(box=fragment), note, Line(box=unread)])
    line = next(line for line in result.lines if line.kind == 'footnote')
    assert line.text == note.text
    assert line.tokens[0].box == fragment and line.tokens[0].mark == 'soft'
    assert [(token.box, required_review(token)) for token in result.tokens() if required_review(token)] == [
        (unread, 'unread_line'),
    ]


def test_a_boxed_scansion_reading_does_not_block_review():
    verse = printed('כוכב נח מעל הגן', .18, .86, .25)
    scansion = printed('˘ – ◡ –', .44, .82, .19)
    result = draft([scansion, verse], [Line(box=scansion.box), verse])
    assert not any(required_review(token) for token in result.tokens())
    assert not any(token.mark for token in result.tokens() if token.box and token.box[1] < verse.box[1])


def test_folio_from_donor_does_not_join_filled_first_row():
    folio = printed('24', .45, .49, .06)
    folio.kind = 'page_number'
    opening = printed('עננים נמוכים כיסו את העמק', .16, .87, .12)
    next_row = printed('מול הבתים נראה ברק', .31, .88, .16)
    tail = printed('הילדים ירדו בדרך אל הנחל עם סל מלא תפוחים', .15, .87, .20)
    out = draft([folio, opening, next_row], [Line(box=opening.box), next_row, tail])
    assert (out.lines[0].kind, out.lines[0].text) == ('page_number', '24')
    first = next(line for line in out.lines if line.box == opening.box)
    assert first.text == opening.text and len(first.tokens) == 5


def test_dashed_cloud_folio_backs_the_local_number_without_body_insertions():
    from heocr_proofreader.model import reading_from_text

    neural = printed('1', .44, .49, .075)
    ordinary = printed('14', .44, .49, .075)
    neural.kind = ordinary.kind = 'page_number'
    opening = printed('סירה קטנה שבה אל החוף', .17, .90, .13)
    cloud = reading_from_text('– 14 –\n' + opening.text, 'gemini', 'gemini')
    out = decide('p', {
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=[neural, opening]),
        'heocr': Reading('heocr', 'heocr', lines=[ordinary, opening]),
        'gemini': cloud,
    }, 'old', Weights())
    label, body = out.lines
    assert (label.kind, label.text) == ('page_number', '14')
    assert {choice.text for choice in label.tokens[0].choices} == {'1', '14', '– 14 –'}
    assert body.text == opening.text
    assert all(not choice.text.isdecimal() for token in body.tokens for choice in token.choices)


def test_cloud_opening_does_not_align_to_a_stray_quote_near_the_folio():
    from heocr_proofreader.model import reading_from_text

    folio = printed('15', .44, .49, .065)
    folio.kind = 'page_number'
    quote = printed('"', .90, .91, .098)
    opening = printed('הסירה שבה אל החוף', .16, .89, .135)
    cloud = reading_from_text(opening.text, 'gemini', 'gemini')
    clipped = printed('שבה אל החוף', .16, .71, .135)
    later = printed('מאוחר יותר ירד גשם', .15, .85, .18)
    out = decide('p', {
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=[folio, quote, clipped, later]),
        'heocr': Reading('heocr', 'heocr', lines=[folio, opening]),
        'gemini': cloud,
    }, 'old', Weights())
    assert out.lines[0].text == '15'
    first = next(line for line in out.lines if line.box == clipped.box or line.box == opening.box)
    assert first.text == opening.text
    assert all('הסירה' not in choice.text for line in out.lines if line is not first
               for token in line.tokens for choice in token.choices)


def test_split_local_running_head_supplies_the_roles_of_the_combined_row():
    folio = printed('9', .09, .14, .075)
    folio.kind = 'page_number'
    head = printed('מכתבים מהחוף', .40, .57, .075)
    head.kind = 'running_head'
    combined = printed('מכתבים מן החוף.9', .09, .57, .075)
    body = printed('גלים גבוהים הגיעו אל הרציף', .18, .86, .14)
    another = printed('המים נראו כהים באותו בוקר', .19, .86, .17)
    out = draft([combined, body, another], [head, folio, body])
    assert [(line.kind, line.text) for line in out.lines[:2]] == [
        ('running_head', 'מכתבים מהחוף'), ('page_number', '9'),
    ]
    assert out.lines[2].text == body.text


def test_combined_cloud_margin_backs_both_local_lines_without_entering_verse():
    from heocr_proofreader.model import reading_from_text

    head = printed('פתקים מן הכפר', .40, .59, .065)
    head.kind = 'running_head'
    folio = printed('11', .09, .12, .066)
    folio.kind = 'page_number'
    verse = printed('יָרֵחַ קָטָן נָח מֵעַל הַמַּיִם', .25, .90, .13)
    verse.kind = 'verse'
    local = Reading('heocr-n2', 'heocr', lines=[head, folio, verse])
    for margin, number in (
            ('פתקים מן הכפר 11', '11'),
            ('11 פתקים מן הכפר', '11'),
            ('פתקים מן הכפר – 11 –', '– 11 –'),
            ('—11— פתקים מן הכפר', '—11—')):
        cloud = reading_from_text(margin + '\n' + verse.text, 'gemini', 'gemini')
        out = decide('p', {local.reader: local, cloud.reader: cloud}, 'old', Weights())
        title, label, body = out.lines
        assert (title.kind, label.kind, body.kind) == ('running_head', 'page_number', 'verse')
        assert body.text == verse.text
        assert all(token.mark == '' for token in body.tokens)
        assert any(c.text == head.text and 'gemini' in c.readers for c in title.tokens[0].choices)
        assert any(c.text == number and 'gemini' in c.readers for c in label.tokens[0].choices)
        assert cloud.lines[0].text == margin


def test_cloud_metre_lines_do_not_change_word_choices_or_marks():
    from heocr_proofreader.model import reading_from_text

    first = printed('יָרֵחַ קָטָן – מֵעַל הַמַּיִם', .24, .89, .15)
    second = printed('אוֹר קָטָן בְּעֵמֶק שָׁקֵט', .28, .88, .20)
    unread = Line(box=(.25, .13, .85, .138))
    local = Reading('heocr-n2', 'heocr', lines=[unread, first, second])
    plain = reading_from_text(first.text + '\n' + second.text, 'gemini', 'gemini')
    with_metre = reading_from_text('˘ – –\n' + first.text + '\n– ˘ —\n' + second.text,
                                   'gemini', 'gemini')
    expected = decide('p', {local.reader: local, plain.reader: plain}, 'old', Weights())
    out = decide('p', {local.reader: local, with_metre.reader: with_metre}, 'old', Weights())
    assert out == expected
    assert [line.text for line in out.lines if line.text] == [first.text, second.text]


def test_combined_margin_can_match_three_neighbouring_scan_lines():
    from heocr_proofreader.model import reading_from_text

    title = printed('מכתבים מן הכפר', .70, .87, .063)
    title.kind = 'running_head'
    subtitle = printed('חלק ראשון', .38, .56, .064)
    subtitle.kind = 'running_head'
    folio = printed('12', .10, .14, .065)
    folio.kind = 'page_number'
    verse = printed('רוח טובה עברה בשדות', .24, .91, .13)
    local = Reading('heocr-n2', 'heocr', lines=[title, subtitle, folio, verse])
    cloud = reading_from_text('12 חלק ראשון מכתבים מן הכפר\n' + verse.text, 'gemini', 'gemini')
    out = decide('p', {local.reader: local, cloud.reader: cloud}, 'old', Weights())
    assert [line.text for line in out.lines] == [title.text, subtitle.text, folio.text, verse.text]
    assert all('gemini' in line.tokens[0].choices[0].readers for line in out.lines[:3])


def test_printed_page_label_beats_the_issue_number_at_the_same_edge():
    from heocr_proofreader.model import reading_from_text

    issue = printed('גליון 11', .08, .22, .05)
    masthead = printed('קול הגבעה', .42, .58, .05)
    mistaken = printed('11', .10, .15, .05)
    mistaken.kind = 'page_number'
    labelled = printed('עמוד 6', .74, .91, .05)
    body = printed('הרוח עברה בשדה ירוק', .24, .91, .16)
    cloud = reading_from_text('עמוד 6\nקול הגבעה\nגליון 11\n' + body.text, 'gemini', 'gemini')
    out = decide('p', {
        'heocr': Reading('heocr', 'heocr', lines=[labelled, masthead, issue, body]),
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=[mistaken, masthead, body]),
        'gemini': cloud,
    }, 'old', Weights())
    assert [(line.kind, line.text) for line in out.lines if line.kind != 'running_head'] == [
        ('page_number', '6'), ('text', body.text),
    ]


def test_contextual_dashed_folio_with_a_running_head_gets_the_cloud_vote():
    from heocr_proofreader.model import reading_from_text

    folio = printed('– 17', .08, .17, .06)
    folio.kind = 'running_head'
    title = printed('אגרות מן הגבעה', .42, .61, .06)
    title.kind = 'running_head'
    body = printed('שמענו את הרוח בחלון', .20, .88, .145)
    cloud = reading_from_text('אגרות מן הגבעה — 17 —\n' + body.text, 'gemini', 'gemini')
    out = decide('p', {
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=[title, folio, body]),
        'gemini': cloud,
    }, 'old', Weights(), expected_folio=17)
    assert [(line.kind, line.text) for line in out.lines] == [
        ('running_head', title.text), ('page_number', folio.text), ('text', body.text),
    ]
    assert any(choice.text == '— 17 —' and 'gemini' in choice.readers
               for choice in out.lines[1].tokens[0].choices)


def test_a_number_on_the_body_baseline_cannot_become_the_expected_folio():
    number = printed('7', .07, .10, .08)
    body = printed('הילדים הלכו יחד אל הבית האחרון בקצה רחוב ארוך', .18, .89, .08)
    out = decide('p', {'heocr': Reading('heocr', 'heocr', lines=[body, number])},
                 'old', Weights(), expected_folio=7)
    assert [line.kind for line in out.lines] == ['text', 'text']


def test_boxed_folio_and_head_stay_separate_when_another_local_reader_joins_them():
    folio = printed('9', .09, .16, .075)
    head = printed('מכתבים מן החוף', .40, .59, .075)
    head.kind = 'running_head'
    combined = printed('מכתבים מן החוף — 9 —', .09, .59, .075)
    combined.kind = 'running_head'
    body = printed('עופות המים עברו בשקט', .20, .87, .15)
    out = decide('p', {
        'heocr': Reading('heocr', 'heocr', lines=[head, folio, body]),
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=[combined, body]),
    }, 'old', Weights(), expected_folio=9)
    title, label, first = out.lines
    assert (title.kind, title.text, label.kind, first.text) == (
        'running_head', head.text, 'page_number', body.text)
    assert {'9', '— 9 —'} == {choice.text for choice in label.tokens[0].choices}


def test_a_gap_and_the_adjacent_folio_split_a_joined_running_head():
    title_words = [Word('פתקי', (.51, .06, .57, .08), exact=True),
                   Word('הכפר', (.42, .06, .50, .08), exact=True)]
    folio = Word('9', (.36, .06, .38, .08), exact=True)
    joined = Line(title_words + [folio], box=(.36, .06, .57, .08))
    body = printed('בבית הקטן דלק עוד אור', .20, .90, .17)
    local = Reading('heocr', 'heocr', lines=[joined, body])
    out = decide('p', {local.reader: local}, 'old', Weights(), expected_folio=9)
    assert [(line.kind, line.text) for line in out.lines] == [
        ('running_head', 'פתקי הכפר'), ('page_number', '9'), ('text', body.text),
    ]
    assert out.lines[1].box == folio.box


def test_neighbouring_folio_supports_a_cloud_number_on_a_boxed_margin():
    from heocr_proofreader.model import reading_from_text

    head = printed('פתקים מן הכפר', .40, .58, .075)
    head.kind = 'running_head'
    misread = printed('0', .10, .15, .075)
    misread.kind = 'page_number'
    body = printed('הילדים מצאו אבן חלקה', .18, .86, .15)
    cloud = reading_from_text('פתקים מן הכפר 9\n' + body.text, 'gemini', 'gemini')
    local = Reading('heocr', 'heocr', lines=[head, misread, body])
    out = decide('p', {local.reader: local, cloud.reader: cloud}, 'old', Weights(), expected_folio=9)
    assert [(line.kind, line.text) for line in out.lines] == [
        ('running_head', head.text), ('page_number', '9'), ('text', body.text),
    ]
    assert {choice.text for choice in out.lines[1].tokens[0].choices} == {'0', '9'}
    absent = decide('p', {local.reader: local}, 'old', Weights(), expected_folio=9)
    token = absent.lines[1].tokens[0]
    assert token.text == '0' and token.mark and token.box == misread.words[0].box


def test_two_local_peers_share_one_row_for_the_same_unread_ink():
    first = printed('עם בוקר הסירה התקרבה אל החוף', .16, .85, .20)
    middle = printed('הרוח עברה מעל הים', .18, .85, .25)
    alternate = printed('הרוח עברה מעל המים', .18, .85, .25)
    last = printed('הרוח עברה מעל הים', .18, .85, .31)
    unread = Line(box=middle.box)
    peer_first = Line([Word(word.text) for word in first.words], box=first.box)
    peer_last = Line([Word(word.text) for word in last.words], box=last.box)
    readings = {
        'heocr': Reading('heocr', 'heocr', lines=[first, unread, last]),
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=[peer_first, middle, peer_last]),
        'heocr-o1': Reading('heocr-o1', 'heocr', lines=[peer_first, alternate, peer_last]),
    }
    out = decide('p', readings, 'pointed', Weights())
    assert len(out.lines) == 3
    assert [row.box for row in out.lines] == [first.box, middle.box, last.box]
    assert out.lines[-1].text == last.text
    assert {choice.text for choice in out.lines[1].tokens[-1].choices} >= {'הים', 'המים'}


def test_unread_last_word_of_verse_stays_on_its_line():
    from heocr_proofreader import editing
    from heocr_proofreader.model import Line, Reading, Weights, Word

    opening = Line([Word('קול'), Word('עלה'), Word('לאט')], 'verse', (.36, .33, .81, .37))
    gap = Line(box=(.25, .336, .35, .356))
    following = Line([Word('ושב'), Word('אל'), Word('הבית')], 'verse', (.27, .38, .81, .41))
    result = decide('p', {'heocr': Reading('heocr', 'heocr', lines=[opening, gap, following])},
                    'pointed', Weights())
    assert len([line for line in result.lines if line.text]) == 2
    verse = next(line for line in result.lines if line.text.startswith('קול'))
    token = verse.tokens[-1]
    assert editing.required_review(token) == 'empty_ink'
    assert token.box == gap.box
    updated = editing.apply(result, {'do': 'type', 'token': token.id, 'text': 'בערב'})
    assert updated.lines[0].text == 'קול עלה לאט בערב'


def test_readers_that_order_the_same_rows_differently_neither_cut_nor_repeat_them():
    right = [printed(text, .56, .90, .20 + i * .03) for i, text in enumerate((
        'הילדים רצו אל החוף בבוקר', 'והגלים שטפו את החול החם', 'אחר כך ישבו ליד המדורה'))]
    left = [printed(text, .10, .44, .20 + i * .03) for i, text in enumerate((
        'הדייג הזקן תיקן את הרשת', 'ושר שיר ישן על הים', 'עד שהשמש ירדה במערב'))]
    caption = replace(printed('סירה אדומה עוגנת בנמל הקטן', .20, .80, .15), kind='caption')
    out = draft([*right, *left, caption], [caption, *left, *right])
    assert sorted(line.text for line in out.lines) == sorted(line.text for line in [caption, *left, *right])
    assert not any(token.mark for token in out.tokens())


def test_a_row_without_a_partner_is_offered_behind_the_row_it_followed():
    rows = [printed(text, .12, .88, .20 + i * .03) for i, text in enumerate((
        'רוח קרירה נשבה מעל הים', 'הסירה הקטנה שבה הביתה', 'ילדה אספה צדפים בחוף'))]
    unplaced = Line([Word(word) for word in 'ואז ירד הגשם'.split()])
    out = draft([rows[2], unplaced, rows[0], rows[1]], rows)
    assert [line.text for line in out.lines] == [row.text for row in rows]
    offered = [choice.text for token in out.lines[2].tokens for choice in token.choices if choice.text]
    assert offered == [*rows[2].text.split(), 'ואז', 'ירד', 'הגשם']
