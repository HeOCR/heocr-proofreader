from heocr_proofreader.deciding import decide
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
