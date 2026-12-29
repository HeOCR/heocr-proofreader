from PIL import Image, ImageDraw, ImageFont

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word


def printed(text, y, left=.15, right=.87, height=.022):
    return Line([Word(word) for word in text.split()], box=(left, y, right, y + height))


def prose(top, spacing=.030):
    return [
        printed(text, top + i * spacing)
        for i, text in enumerate((
            'עכשיו נספר איך הגיעה הסירה אל הרציף',
            'לפתע הופיע ענן קטן מעל לראש התורן',
            'לפני שקיעה אספנו את כל החבלים',
        ))
    ]


def kinds(lines):
    with Image.new('L', (500, 700), 'white') as scan:
        return [line.kind for line in reading.layout(lines, scan)]


def test_prose_can_start_at_the_top_even_with_wide_line_spacing():
    first = printed('הרוח דממה.', .025, left=.65)
    assert kinds([first, *prose(.095, spacing=.070)]) == ['text'] * 4


def test_short_running_head_stands_apart_from_the_body():
    head = printed('מכתבים מהחוף', .045, left=.38, right=.62, height=.018)
    assert kinds([head, *prose(.115)]) == ['running_head', 'text', 'text', 'text']


def test_larger_centered_heading_can_start_at_the_top():
    heading = printed('מכתב ראשון', .03, left=.32, right=.68, height=.038)
    assert kinds([heading, *prose(.100)]) == ['heading', 'text', 'text', 'text']


def test_verse_can_start_at_the_top():
    lines = [
        printed(text, .035 + i * .030, left=left, right=.74)
        for i, (text, left) in enumerate((
            ('הסירה ישנה', .49), ('הרוח תועה לאטה', .45), ('ורק אור אחד', .51), ('משיב לה', .57),
        ))
    ]
    assert kinds(lines) == ['verse'] * 4


def test_repeated_margin_text_ignores_page_numbers_and_small_ocr_differences():
    reader = reading.Heocr()
    with Image.new('L', (500, 700), 'white') as scan:
        for page, head, expected in (
            ('p0001', 'מכתבים מן החוף 12', 'text'),
            ('p0001', 'מכתבים מן החוף 12', 'text'),
            ('p0002', 'מכתבים מן החופ 13', 'running_head'),
        ):
            lines = [printed(head, .050, left=.32, right=.65), *prose(.080)]
            reader._layout(page, lines, scan)
            assert lines[0].kind == expected


def test_doubtful_footnotes_and_page_numbers_stay_in_body():
    # Small print and numeric text near the edge need independent evidence.
    lines = [
        *prose(.775),
        printed('עוד משפט קטן בלי סימן', .865, height=.017),
        printed('12', .895, left=.83),
        printed('יש כאן עוד שורה', .925),
    ]
    assert kinds(lines) == ['text'] * 6


def test_large_wide_centred_verse_does_not_become_heading():
    title = printed('שיר על הגשר', .05, left=.35, right=.65, height=.047)
    verses = [printed(text, .17 + i * .033, left=(1-width)/2, right=(1+width)/2, height=.030)
              for i, (width, text) in enumerate((
                  (.62, 'סירה קטנה נסחפה עם רוח הערב'),
                  (.56, 'כוכב אחד נשאר מעל הדרך'),
                  (.68, 'את הקול שמעתי עד קצה הנמל הזה'),
              ))]
    assert kinds([title, *verses, *prose(.46)])[:4] == ['heading', 'verse', 'verse', 'verse']


def test_repeated_verse_indent_keeps_an_oversized_ocr_row_in_the_stanza(tmp_path):
    from zipfile import ZipFile
    from xml.etree import ElementTree

    from heocr_proofreader import deciding, export
    from heocr_proofreader.model import Page, Reading, Weights
    from heocr_proofreader.store import Store

    title = printed('שיר על הרוח', .15, left=.31, right=.69, height=.05)
    subtitle = printed('פתיחה', .273, left=.47, right=.54, height=.010)
    words = (
        'רוח ערב נשבה מעל הגן', 'סירה קטנה חזרה אל החוף', 'ענן הוריד גשם',
        'אור חלון ריצד על המים', 'הציפורים ירדו ממעל', 'צל ירד על הגבעה',
        'נשמע קול רחוק מן העמק', 'ירד הערפל בדרך הצרה', 'איש לא פתח את שער הבית',
        'כוכב הראה לנו את הדרך', 'שב השקט אל הרציף',
    )
    tops = (.31, .343, .376, .409, .442, .475, .527, .579, .612, .645, .678)
    lefts = (.34, .42, .30, .29, .35, .31, .14, .39, .26, .32, .31)
    rows = [printed(text, top, left=left, right=.72 if i in (2, 5, 7, 10) else .84,
                    height=.052 if i == 6 else .028)
            for i, (text, top, left) in enumerate(zip(words, tops, lefts))]
    unread = Line(box=(.46, .519, .54, .535))
    with Image.new('L', (600, 800), 'white') as scan:
        lines = reading.layout([title, subtitle, *rows[:6], unread, *rows[6:]], scan)
    assert title.kind == 'heading'
    assert {line.kind for line in rows} == {'verse'}
    assert len({line.paragraph for line in rows}) == 1

    local = Reading('heocr', 'heocr', lines=lines)
    draft = deciding.decide('p1', {local.reader: local}, 'pointed', Weights())
    store = Store.create(tmp_path, 'ספר מומצא')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    store.save_text(draft)
    target = tmp_path / 'verse.docx'
    export.export_docx(store, target)
    with ZipFile(target) as doc:
        xml = ElementTree.fromstring(doc.read('word/document.xml'))
    verse = next(p for p in xml.findall('.//{*}p')
                 if words[6] in ''.join(t.text for t in p.findall('.//{*}t')))
    assert len(verse.findall('.//{*}br')) == len(rows) - 1

def test_footnote_block_can_start_above_bottom_fifth_after_a_rule():
    from PIL import ImageDraw

    lines = [
        *prose(.515),
        printed('שורה אחרונה לפני הפירוש', .605),
        printed('1) זהו הפירוש הראשון', .646, height=.013),
        printed('1796, וכאן ממשיכים לפרש את העניין', .670, height=.013),
        printed('2) כאן מתחיל פירוש אחר', .694, height=.013),
    ]
    with Image.new('L', (500, 700), 'white') as scan:
        ImageDraw.Draw(scan).line((300, 445, 438, 445), fill=30, width=2)
        out = reading.layout(lines, scan)
    assert [(line.kind, line.note) for line in out[-3:]] == [
        ('footnote', '1)'), ('footnote', None), ('footnote', '2)'),
    ]


def test_page_number_and_running_head_are_separated_using_scan_gap():
    from PIL import ImageDraw

    for folio_on_left in (True, False):
        left, right = (.08, .64) if folio_on_left else (.39, .90)
        combined = printed('12 מכתבים מהחוף', .040, left=left, right=right, height=.020)
        with Image.new('L', (500, 700), 'white') as scan:
            draw = ImageDraw.Draw(scan)
            x = 40 if folio_on_left else 435
            draw.rectangle((x, 29, x + 13, 37), fill=0)
            for x in (196, 211, 226, 267, 284, 302):
                draw.rectangle((x, 29, x + 7, 39), fill=0)
            lines = reading.layout([combined, *prose(.115)], scan)
        assert {line.kind: line.text for line in lines[:2]} == {
            'page_number': '12', 'running_head': 'מכתבים מהחוף',
        }
        number = next(line for line in lines if line.kind == 'page_number')
        assert (number.box[2] < .25) if folio_on_left else (number.box[0] > .75)


def test_already_separate_folio_and_head_on_same_row_keep_their_roles():
    number = printed('12', .048, left=.84, right=.87, height=.016)
    head = printed('מכתבים מהחוף', .047, left=.38, right=.63, height=.017)
    assert kinds([number, head, *prose(.117)])[:2] == ['page_number', 'running_head']


def test_folio_absent_in_page_ocr_can_be_read_from_margin_crop():
    from PIL import ImageDraw

    head = printed('מכתבים מהחוף', .04, left=.38, right=.63, height=.023)
    with Image.new('L', (500, 700), 'white') as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((40, 29, 53, 38), fill=0)
        for x in (196, 216, 232, 269, 293):
            draw.rectangle((x, 29, x + 7, 39), fill=0)

        def recognize(crops):
            assert len(crops) == 1 and crops[0].width < 75
            return ['12']

        lines = reading.layout([head, *prose(.120)], scan, recognize=recognize)
    assert {line.kind: line.text for line in lines[:2]} == {
        'page_number': '12', 'running_head': 'מכתבים מהחוף',
    }


def test_rule_and_small_type_identify_block_when_marker_was_not_read():
    from PIL import ImageDraw

    lines = [
        *prose(.515),
        printed('שורה אחרונה של השיר', .605),
        printed('כאן בא הפירוש הראשון', .647, height=.013),
        printed('המשך הפירוש כאן', .671, height=.013),
    ]
    with Image.new('L', (500, 700), 'white') as scan:
        ImageDraw.Draw(scan).line((300, 445, 438, 445), fill=30, width=2)
        out = reading.layout(lines, scan)
    assert all(line.kind == 'footnote' and line.note is None for line in out[-2:])


def test_dashed_folio_is_a_page_number_instead_of_a_heading():
    folio = printed('– 30 –', .06, left=.32, right=.47, height=.032)
    assert kinds([folio, *prose(.13)]) == ['page_number', 'text', 'text', 'text']
    assert folio.text == '– 30 –'


def test_a_connected_ornament_recognized_as_digits_stays_out_of_the_text():
    from PIL import ImageDraw

    title = printed('שיר על ענן', .14, left=.35, right=.65)
    ornament = printed('594', .192, left=.35, right=.65)
    number = printed('594', .222, left=.46, right=.53)
    with Image.new('L', (600, 800), 240) as scan:
        draw = ImageDraw.Draw(scan)
        draw.line([(210, 161), (244, 155), (278, 167), (312, 155), (346, 167), (390, 161)],
                  fill=20, width=3)
        for x in (280, 293, 306):
            draw.rectangle((x, 179, x + 5, 191), fill=20)
        lines = reading.layout([title, ornament, number, *prose(.28)], scan)
    assert title.text == 'שיר על ענן'
    assert ornament not in lines
    assert number.text == '594'


def test_split_flourish_is_not_a_digit_or_a_word_in_the_draft_or_word(tmp_path):
    from zipfile import ZipFile

    from PIL import ImageDraw

    from heocr_proofreader import deciding, export
    from heocr_proofreader.model import Page, Reading, Weights
    from heocr_proofreader.store import Store

    title = printed('שיר על גשם', .195, left=.36, right=.70)
    rows = prose(.29)
    ornament = printed('4', .50, left=.477, right=.530, height=.038)
    glyphs = printed('גר ,', .491, left=.405, right=.62, height=.040)
    real_digit = printed('7', .93, left=.49, right=.51, height=.022)
    with Image.new('L', (600, 800), 238) as scan:
        draw = ImageDraw.Draw(scan)
        for start in (201, 310):
            draw.line([(start, 406), (start+20, 403), (start+29, 389),
                       (start+62, 389), (start+79, 407), (start+61, 424), (start+36, 415)],
                      fill=28, width=3)
        draw.ellipse((293, 415, 308, 431), outline=26, width=3)
        draw.line([(301, 747), (307, 747), (302, 758)], fill=20, width=3)
        ordinary = reading.layout([title, *rows, ornament, real_digit], scan)
        empty_ornament = Line(box=ornament.box)
        neural = reading.layout([title, *rows, glyphs, empty_ornament, real_digit], scan)

    assert ornament not in ordinary and glyphs not in neural and empty_ornament not in neural
    assert real_digit in neural
    output = deciding.decide('p1', {
        'heocr': Reading('heocr', 'heocr', lines=ordinary),
        'heocr-n2': Reading('heocr-n2', 'heocr', lines=neural),
    }, 'pointed', Weights())
    assert not any(token.text in {'4', 'גר'} for token in output.tokens())
    store = Store.create(tmp_path, 'ספר מומצא')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1'))
    store.save_text(output)
    target = tmp_path / 'book.docx'
    export.export_docx(store, target)
    with ZipFile(target) as doc:
        xml = doc.read('word/document.xml').decode('utf-8')
    assert '>4<' not in xml and '>גר<' not in xml
    assert 'גשם' in xml and '>7</w:t>' in xml


def test_a_box_of_several_unread_rows_is_not_a_title_ornament():
    from PIL import ImageDraw

    unread = Line(box=(.25, .28, .68, .51))
    with Image.new('L', (600, 800), 238) as scan:
        draw = ImageDraw.Draw(scan)
        for y in range(228, 406, 23):
            for x in (151, 220, 275, 357):
                draw.rectangle((x, y, x+45, y+9), fill=35)
        lines = reading.layout([*prose(.12), unread, *prose(.55)], scan)
    assert unread in lines

def test_combined_margin_can_recover_misread_number_across_a_scan_gap():
    from PIL import ImageDraw

    combined = printed('מכתבים מהחוף il', .047, left=.08, right=.59)
    with Image.new('L', (600, 800), 'white') as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((49, 39, 64, 50), fill=0)
        for x in (224, 242, 260, 278, 303, 322, 342):
            draw.rectangle((x, 39, x + 9, 51), fill=0)

        def recognize(crops):
            assert len(crops) == 2
            return ['11', 'מכתבים מהחוף']

        lines = reading.layout([combined, *prose(.12)], scan, recognize=recognize)
    assert {line.kind: line.text for line in lines[:2]} == {
        'running_head': 'מכתבים מהחוף', 'page_number': '11',
    }


def test_number_joined_to_running_head_word_can_split_at_scan_gap():
    from PIL import ImageDraw

    line = printed('מכתבים מהחוף.23', .047, left=.08, right=.59)
    with Image.new('L', (600, 800), 'white') as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((49, 39, 64, 50), fill=0)
        for x in (224, 242, 260, 278, 303, 322, 342):
            draw.rectangle((x, 39, x + 9, 51), fill=0)
        lines = reading.layout([line, *prose(.080)], scan)
    assert [(line.kind, line.text) for line in lines[:2]] == [
        ('running_head', 'מכתבים מהחוף.'), ('page_number', '23'),
    ]


def test_dashed_folio_stays_separate_from_first_body_word_in_draft():
    from heocr_proofreader.deciding import decide
    from heocr_proofreader.model import Reading, Weights

    neural = [printed('– 30 –', .06, left=.32, right=.47, height=.032),
              printed('למכולת הבאנו ספר חדש', .13), *prose(.16)]
    ordinary = [printed('30', .06, left=.37, right=.43),
                printed('למכולתת הבאנו ספר חדש', .13), *prose(.16)]
    with Image.new('L', (500, 700), 'white') as scan:
        r = {'heocr': Reading('heocr', 'heocr', lines=reading.layout(ordinary, scan)),
             'heocr-n2': Reading('heocr-n2', 'heocr', lines=reading.layout(neural, scan))}
    out = decide('p', r, 'old', Weights())
    assert out.lines[0].kind == 'page_number' and out.lines[0].text == '– 30 –'
    assert out.lines[1].text == 'למכולת הבאנו ספר חדש'


def test_commentary_starts_at_the_rule_even_when_ocr_box_overlaps_it():
    from PIL import ImageDraw

    lines = [*prose(.54), printed('1) פירוש קצר לסוף הבית', .620, left=.18, right=.83, height=.016),
             printed('כאן בא המשך הפירוש', .643, left=.18, right=.84, height=.016)]
    with Image.new('L', (600, 800), 'white') as scan:
        ImageDraw.Draw(scan).line((350, 497, 513, 497), fill=10, width=1)
        out = reading.layout(lines, scan)
    assert [(line.kind, line.note) for line in out[-2:]] == [('footnote', '1)'), ('footnote', None)]


def test_footnote_continuation_does_not_cross_into_the_other_column():
    body = prose(.45)
    printed_note = printed('1) הנה פירוש הסימן', .65, left=.56, right=.88, height=.014)
    other = printed('דברי הסבר שאין להם סימן', .655, left=.09, right=.44, height=.014)
    following = printed('כאן ממשיך הפירוש', .675, left=.58, right=.88, height=.014)
    assert kinds([*body, printed_note, other, following])[-3:] == ['footnote', 'text', 'footnote']


def test_short_verse_subtitle_below_a_rule_does_not_start_footnotes():
    from PIL import ImageDraw

    subtitle = printed('בית אחרון', .63, left=.44, right=.57, height=.013)
    with Image.new('L', (600, 800), 'white') as scan:
        ImageDraw.Draw(scan).line((300, 500, 400, 500), fill=10)
        reading.layout([*prose(.49), subtitle, *prose(.655)], scan)
    assert subtitle.kind == 'text'


def test_local_layout_finishes_the_right_prose_column_before_switching_left():
    title = printed('מכתבים מן הכפר', .06, left=.30, right=.70, height=.033)
    right = [printed('הגשם ירד על הבתים בכפר', .16+i*.035, left=.505, right=.94) for i in range(10)]
    left = [printed('הרוח עברה בין עצי הגן', .165+i*.035, left=.055, right=.492) for i in range(10)]
    footer = printed('17', .94, left=.48, right=.52, height=.016)
    mixed = [title, *right[:4], *left[:5], *right[4:], *left[5:], footer]
    with Image.new('L', (700, 950), 'white') as scan:
        reading.layout(mixed, scan)
    assert mixed == [title, *right, *left, footer]


def test_unread_box_across_a_newspaper_gutter_does_not_mix_the_columns():
    right = [printed('הגשם ירד על הבתים בכפר', .16+i*.035, left=.505, right=.94) for i in range(12)]
    left = [printed('הרוח עברה בין עצי הגן', .165+i*.035, left=.055, right=.492) for i in range(12)]
    unread = Line(box=(.476, .33, .525, .347))
    mixed = [*right[:4], *left[:6], unread, *right[4:], *left[6:]]
    with Image.new('L', (700, 950), 'white') as scan:
        reading.layout(mixed, scan)
    assert [line for line in mixed if line.words] == right + left
    assert unread in mixed


def test_two_column_repair_keeps_a_third_newspaper_column_in_its_place():
    columns = [[printed('הגשם ירד על הבתים בכפר', .10+i*.035, left=a, right=b)
                for i in range(13)] for a, b in ((.68, .95), (.36, .64), (.05, .33))]
    expected = [line for column in columns for line in column]
    page = expected.copy()
    with Image.new('L', (700, 950), 'white') as scan:
        reading.layout(page, scan)
    assert page == expected


def test_a_printed_line_is_neither_text_nor_an_unread_row():
    head = printed('דרך הים', .05, left=.40, right=.60, height=.018)
    rows = prose(.12)
    note = printed('מן הספר הקודם', .30, height=.017)
    rule, unread = printed("--_ ו", .083, height=.005), Line(box=(.62, .270, .87, .274))
    dash = printed('— כן', .24, left=.70)
    with Image.new('L', (1000, 1400), 236) as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((150, 118, 500, 121), fill=25)
        draw.rectangle((504, 119, 870, 122), fill=25)  # A worn line has gaps.
        draw.rectangle((620, 380, 868, 382), fill=25)
        draw.rectangle((840, 350, 868, 352), fill=25)
        draw.rectangle((720, 340, 735, 362), outline=25, width=4)
        out = reading.layout([head, rule, *rows, dash, unread, note], scan)
    assert not any(line is rule or line is unread for line in out)
    assert any(line is dash for line in out) and len(out) == 6


def test_a_note_of_one_row_below_a_printed_line():
    rows = [*prose(.55), *prose(.64)]
    rule, note = printed('--', .745, left=.62, height=.003), printed('מן הספר הקודם', .765, left=.5, height=.017)
    with Image.new('L', (1000, 1400), 236) as scan:
        ImageDraw.Draw(scan).rectangle((620, 1044, 868, 1046), fill=25)
        out = reading.layout([*rows, rule, note], scan)
        assert [line.kind for line in out] == ['text'] * 6 + ['footnote']
    with Image.new('L', (1000, 1400), 236) as scan:
        out = reading.layout([*rows, note], scan)
        assert out[-1].kind == 'text'


def ruled(pieces, size=(1000, 1400)):
    scan = Image.new('L', size, 236)
    for left, right, y in pieces:
        ImageDraw.Draw(scan).rectangle((left * size[0], y * size[1], right * size[0], y * size[1] + 3), fill=30)
    return scan


def below(pieces, *notes):
    """Kinds of twelve rows of prose and of the rows below them. No row is of a smaller type."""
    rows = [row for i in range(4) for row in prose(.33 + .09 * i)]
    with ruled(pieces) as scan:
        out = reading.layout([*rows, *notes], scan)
    assert [line.kind for line in out[:12]] == ['text'] * 12
    return [line.kind for line in out[12:]]


def test_rows_below_the_short_line_at_the_right_are_notes_whatever_their_type():
    notes = printed('שם ההר', .735, left=.70), printed('שם הנחל', .765, left=.68)
    assert below([(.69, .87, .712)], *notes) == ['footnote', 'footnote']
    assert below([(.69, .77, .712), (.79, .87, .713)], *notes) == ['footnote', 'footnote']  # worn in the middle
    assert below([(.43, .59, .712)], *notes) == ['text', 'text']  # an ornament in the middle of the page
    assert below([(.69, .87, .712), (.15, .40, .712)], *notes) == ['text', 'text']  # a worn line across the column


def test_smaller_rows_in_the_middle_of_ordinary_text_are_no_notes():
    rows = [row for i in range(6) for row in prose(.20 + .09 * i)]
    for row in rows[12:15]:  # Worn print can look smaller, and dark paper look like a line.
        row.box = (*row.box[:3], row.box[1] + .018)
    scan = Image.new('L', (1000, 1400), 120)
    assert {line.kind for line in reading.layout(rows, scan)} == {'text'}


def test_every_note_begins_a_paragraph_at_its_indent():
    rows = [row for i in range(4) for row in prose(.33 + .09 * i)]
    notes = [printed(text, .735 + .025 * i, right=right, height=.017) for i, (text, right) in enumerate((
        ('מן הספר הקודם עמוד ראשון', .82), ('ושם נזכר גם שם ההר', .87), ('כתב יד שבידי המחבר', .82), ('וכן בדפוס השני', .868)))]
    with ruled([(.69, .87, .712)]) as scan:
        out = reading.layout([*rows, *notes], scan)
    assert [line.kind for line in out[12:]] == ['footnote'] * 4
    first, second, third, fourth = (line.paragraph for line in out[12:])
    assert first == second < third == fourth


def test_short_speeches_one_below_the_other_are_paragraphs_of_their_own():
    rows = [row for i in range(3) for row in prose(.20 + .09 * i)]
    speeches = [printed('"לאן אתה?"', .47, left=.62, right=.83), printed('"אל החוף."', .50, left=.64, right=.83),
                printed('"חכה לי שם עד שאשוב מן ההר ואביא"', .53, right=.83), printed('"את הפנס."', .56, left=.70)]
    with Image.new('L', (500, 700), 'white') as scan:
        out = reading.layout([*rows, *speeches], scan)
    assert {line.kind for line in out} == {'text'}
    assert len({line.paragraph for line in out[:9]}) == 1
    body, one, two, three, end = (out[i].paragraph for i in (8, 9, 10, 11, 12))
    assert body < one < two < three == end


def test_a_row_read_too_long_does_not_take_a_stanza_out_of_a_page_of_verse():
    page, top = [], .20
    for stanza in range(3):
        for i, left in enumerate((.42, .50, .38, .55)):
            page.append(printed('הרוח נושבת אל החוף', top, left=left, right=.78 if i % 2 == 0 else .74))
            top += .030
        top += .030
    page[1].box = (.15, *page[1].box[1:])  # A speck far to the left was taken into the row.
    page[6].box = (*page[6].box[:2], .84, page[6].box[3])
    source = printed('(שירי חוף א)', top - .029, left=.36, right=.48, height=.017)
    assert kinds([*page, source]) == ['verse'] * 12 + ['text']


def test_dirt_and_small_drawings_are_no_rows_but_letters_and_signs_stay():
    rows = [row for i in range(4) for row in prose(.20 + .10 * i)]
    chapter = printed('ב.', .17, left=.49, right=.52, height=.020)
    stop = printed('.', rows[2].box[1] + .012, left=.135, right=.145, height=.005)
    asterisk = printed('*', .62, left=.49, right=.51, height=.012)
    junk = [printed('ה', .281, left=.40, right=.42, height=.005), printed('.', .64, left=.30, right=.31, height=.005),
            Line(box=(.30, .655, .60, .660)), printed('ל 2', .98, left=.60, right=.70, height=.018),
            printed('ו', .30, left=.93, right=.945, height=.20), printed('ג', .70, left=.45, right=.53, height=.036)]
    with Image.new('L', (1000, 1400), 236) as scan:
        draw = ImageDraw.Draw(scan)
        draw.rectangle((605, 1378, 615, 1399), fill=20)
        for x in range(452, 528, 11):  # Leaves on a stalk.
            for y in (982, 993, 1004, 1015):
                draw.ellipse((x, y, x + 7, y + 6), outline=20, width=2)
        out = reading.layout([chapter, *rows, stop, asterisk, *junk], scan)
    assert not any(line is bad for line in out for bad in junk)
    assert all(any(line is good for line in out) for good in (chapter, stop, asterisk, *rows))


def test_paragraphs_of_a_tilted_page_and_of_one_with_dirt_at_the_side():
    def page(tilt, far=.87):
        rows = [row for i in range(8) for row in prose(.15 + .09 * i)]
        for i, row in enumerate(rows):
            left, top, right, bottom = row.box
            shift = tilt * top
            indent = .04 if i in (5, 14) else 0
            row.box = (left + shift, top, (far if i == 9 else right) + shift - indent, bottom)
        with Image.new('L', (500, 700), 'white') as scan:
            out = reading.layout(rows, scan)
        return [i for i in range(1, 24) if out[i].paragraph != out[i-1].paragraph]

    assert page(0) == page(-.14) == page(.12) == page(0, far=.93) == [5, 14]


def test_marks_in_large_type_are_never_dropped():
    """Chapter marks and initials of 1.2 to 4 times the size of the text, with a point, a bracket, a geresh or dashes."""
    def glyph(draw, x, y, height, shape):
        """Strokes of a letter-like form in a box of height by height."""
        pen = max(4, round(height / 7))
        for line in {'א': ((0, 0, 1, 1), (.55, .5, 1, 0), (0, 1, .4, .4)), 'ש': ((0, 0, .1, 1), (.5, 0, .5, 1), (1, 0, .9, 1), (0, 1, 1, 1)),
                     'ו': ((.4, 0, .6, 0), (.6, 0, .6, 1)), 'ם': ((0, 0, 1, 0), (1, 0, 1, 1), (1, 1, .1, 1), (.1, 1, .1, 0))}[shape]:
            draw.line([(x + a * height * 1.15, y + b * height) for a, b in (line[:2], line[2:])], fill=20, width=pen)

    for size in (1.2, 2, 3, 4):
        height = round(30 * size)
        for mark in ('א', 'א.', 'ש׳', 'ם)', '(ש)', '—א—', 'ו.', '8.', '(5)', 'I.', '— V —', '* 3 *'):
            rows = [row for i in range(3) for row in prose(.12 + .09 * i)]
            y = 620
            with Image.new('L', (1000, 1400), 236) as scan:
                draw = ImageDraw.Draw(scan)
                if hebrew := next((char for char in mark if 'א' <= char <= 'ת'), ''):
                    glyph(draw, 500 - height // 2, y, height, hebrew)
                    left, right = 500 - height // 2, 500 + round(.65 * height)
                    if '—' in mark:
                        for x in (left - height - 12, right + 12):
                            draw.rectangle((x, y + height // 2, x + height, y + height // 2 + height // 9), fill=20)
                        left, right = left - height - 12, right + height + 12
                    elif len(mark) > 1:
                        left, right = left - height // 2, right + (height // 2 if '(' in mark else 0)
                        draw.line((left + 4, y, left + 4, y + height), fill=20, width=3)
                else:
                    font = ImageFont.load_default(round(1.35 * height))
                    draw.text((500, y), mark, font=font, fill=20, anchor='mt')
                    left, top, right, bottom = draw.textbbox((500, y), mark, font=font, anchor='mt')
                    y, height = top, bottom - top
                line = printed(mark, (y - 4) / 1400, left=left / 1000 - .004, right=right / 1000 + .004, height=(height + 8) / 1400)
                after = [row for i in range(2) for row in prose(.60 + .09 * i)]
                out = reading.layout([*rows, line, *after], scan)
            assert any(row is line for row in out), (mark, size)


def test_a_large_initial_is_the_first_letter_of_its_paragraph():
    for right in (.79, .84):
        rows = prose(.12)
        initial = printed('ו', .30, left=right + .008, right=.87, height=.085)
        beside = [printed('הרוח נושבת אל החוף והסירה', .30 + .03 * i, right=right) for i in range(3)]
        with Image.new('L', (1000, 1400), 236) as scan:
            ImageDraw.Draw(scan).rectangle((855, 425, 866, 535), fill=20)
            out = reading.layout([*rows, initial, *beside, *prose(.42)], scan)
        assert [row.text for row in out].count('והרוח נושבת אל החוף והסירה') == 1 and not any(row is initial for row in out)
        assert len({row.paragraph for row in out if row.text.endswith('הרוח נושבת אל החוף והסירה') and .29 < row.box[1] < .4}) == 1
