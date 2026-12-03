import pytest

from heocr_proofreader.deciding import decide
from heocr_proofreader.editing import apply
from heocr_proofreader.model import Line, Reading, Weights, Word, reading_from_text


BEFORE = 'השמש זרחה מוקדם'
AFTER = 'הילדים רצו הביתה'
GAP = (0.10, 0.22, 0.80, 0.27)


def line(text, box):
    return Line([Word(w, box=box) for w in text.split()], box=box)


def local(*gaps):
    lines = [line(BEFORE, (.1, .1, .8, .15)), *[Line(box=box) for box in gaps],
             line(AFTER, (.1, .4, .8, .45))]
    return Reading('heocr-n2', 'heocr', lines=lines)


@pytest.mark.parametrize('reader', ['gemini', 'gemini-pasted'])
def test_a_whole_cloud_line_replaces_the_unread_mark(reader):
    n2 = local(GAP)
    cloud = reading_from_text(BEFORE + '\nהדלת ט3עות פתוחה\n' + AFTER, reader, 'gemini')
    original = decide('p', {'heocr-n2': n2}, 'old', Weights())
    fresh = decide('p', {'heocr-n2': n2, reader: cloud}, 'old', Weights(), original)
    assert [line.text for line in fresh.lines] == [BEFORE, 'הדלת ט3עות פתוחה', AFTER]
    restored = fresh.lines[1]
    assert restored.box == GAP
    assert [token.mark for token in restored.tokens] == ['', 'strong', '']
    assert all(token.why != 'unread_line' for token in fresh.tokens())
    assert all(token.box[1::2] == GAP[1::2] for token in restored.tokens)
    assert all(not token.exact for token in restored.tokens)


def test_a_typed_line_in_the_box_keeps_its_id_and_text():
    n2 = local(GAP)
    cloud = reading_from_text(BEFORE + '\nהדלת היתה פתוחה\n' + AFTER, 'gemini', 'gemini')
    current = decide('p', {'heocr-n2': n2}, 'old', Weights())
    line_id = current.lines[1].id
    current = apply(current, {'do': 'line', 'line': line_id, 'text': 'סגרנו אותה'})
    fresh = decide('p', {'heocr-n2': n2, 'gemini': cloud}, 'old', Weights(), current)
    assert fresh.shaped
    assert [line.text for line in fresh.lines] == [BEFORE, 'סגרנו אותה', AFTER]
    assert fresh.lines[1].id == line_id


@pytest.mark.parametrize('reader', ['gemini', 'gemini-pasted'])
@pytest.mark.parametrize('paragraph', [
    BEFORE + ' הדלת ט3עות פתוחה ' + AFTER,
    BEFORE + ' הדלת ט3עות\nפתוחה ' + AFTER,
    BEFORE + '\nהדלת ט3עות פתוחה ' + AFTER,
])
def test_text_between_matched_lines_fills_the_only_unread_box(reader, paragraph):
    n2 = local(GAP)
    cloud = reading_from_text(paragraph, reader, 'gemini')
    result = decide('p', {'heocr-n2': n2, reader: cloud}, 'old', Weights())
    assert [line.text for line in result.lines] == [BEFORE, 'הדלת ט3עות פתוחה', AFTER]
    assert result.lines[1].box == GAP
    assert [token.mark for token in result.lines[1].tokens] == ['', 'strong', '']
    assert all(token.why != 'unread_line' for token in result.tokens())


def test_an_ambiguous_gap_does_not_clear_the_boxes():
    cloud = reading_from_text(BEFORE + '\nהדלת היתה פתוחה\n' + AFTER, 'gemini', 'gemini')
    result = decide('p', {'heocr-n2': local(GAP, (.1, .29, .8, .32)), 'gemini': cloud}, 'old', Weights())
    assert sum(token.why == 'unread_line' for token in result.tokens()) == 2


@pytest.mark.parametrize('cloud_folio', ['17\n', ''])
@pytest.mark.parametrize('ordinary_boxed_words', [False, True])
def test_first_body_line_uses_unread_boxes_instead_of_the_folio(cloud_folio, ordinary_boxed_words):
    folio_box = (.46, .04, .52, .08)
    body_box = (.10, .22, .80, .27)
    bottom_box = (.10, .4, .80, .45)
    folio = line('17', folio_box)
    folio.kind = 'page_number'
    n2 = Reading('heocr-n2', 'heocr', lines=[
        folio, Line(box=(.10, .22, .38, .27)), Line(box=(.45, .22, .80, .27)),
        line(AFTER, bottom_box),
    ])
    ordinary_body = line('הדלת היתה פתוחה', body_box)
    if not ordinary_boxed_words:
        for word in ordinary_body.words:
            word.box = None  # n2 supplies the anchor; ordinary heocr still knows the row.
    ordinary = Reading('heocr', 'heocr', lines=[folio, ordinary_body, line(AFTER, bottom_box)])
    cloud = reading_from_text(cloud_folio + 'הדלת היתה פתוחה\n' + AFTER, 'gemini', 'gemini')
    result = decide('p', {'heocr-n2': n2, 'heocr': ordinary, 'gemini': cloud}, 'old', Weights())
    assert [line.text for line in result.lines] == ['17', 'הדלת היתה פתוחה', AFTER]
    assert result.lines[0].kind == 'page_number'
    restored = result.lines[1]
    assert restored.kind == 'text' and restored.box == body_box
    assert all(t.why != 'unread_line' for t in result.tokens())
    assert all(t.choices[0].readers == ['gemini', 'heocr'] for t in restored.tokens)


def test_a_cloud_body_line_uses_its_two_neighbours_without_a_scan_box():
    heading = line('ספר הדוגמה', (.1, .05, .8, .09))
    heading.kind = 'running_head'
    n2 = Reading('heocr-n2', 'heocr', lines=[heading, line(AFTER, (.1, .4, .8, .45))])
    cloud = reading_from_text(heading.text + '\nהדלת היתה פתוחה\n' + AFTER, 'gemini-pasted', 'gemini')
    result = decide('p', {'heocr-n2': n2, 'gemini-pasted': cloud}, 'old', Weights())
    assert [line.text for line in result.lines] == [heading.text, 'הדלת היתה פתוחה', AFTER]
    assert result.lines[0].kind == 'running_head' and result.lines[1].kind == 'text'
    assert all(token.mark for token in result.lines[1].tokens)


def test_a_local_anchor_cannot_duplicate_a_line_already_typed_in_the_box():
    n2 = local(GAP)
    current = decide('p', {'heocr-n2': n2}, 'old', Weights())
    line_id = current.lines[1].id
    current = apply(current, {'do': 'line', 'line': line_id, 'text': 'סגרנו אותה'})
    classic = Reading('heocr', 'heocr', lines=[
        n2.lines[0], line('הדלת היתה פתוחה', GAP), n2.lines[2],
    ])
    cloud = reading_from_text(BEFORE + '\nהדלת היתה פתוחה\n' + AFTER, 'gemini', 'gemini')
    result = decide('p', {'heocr-n2': n2, 'heocr': classic, 'gemini': cloud}, 'old', Weights(), current)
    assert [line.text for line in result.lines] == [BEFORE, 'סגרנו אותה', AFTER]
    assert result.lines[1].id == line_id
