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
