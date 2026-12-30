"""The proofreading-ready export, on invented pages only."""

from xml.etree import ElementTree as ET
from zipfile import ZipFile

from heocr_proofreader.export import export_docx, export_text
from heocr_proofreader.export import _ready
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def line(ident, text, kind='text', paragraph=1):
    return TextLine(ident, [Token(f'{ident}-{i}', word) for i, word in enumerate(text.split())], kind=kind, paragraph=paragraph)


def book(tmp_path, *pages):
    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=[f'p{i}' for i in range(1, len(pages) + 1)])
    for number, lines in enumerate(pages, 1):
        store.save_page(Page(f'p{number}', state='done'))
        store.save_text(PageText(f'p{number}', lines))
    return store


def paragraphs(target):
    with ZipFile(target) as archive:
        document = ET.fromstring(archive.read('word/document.xml'))
    return [''.join(t.text or '' for t in p.iter(W + 't')) for p in document.iter(W + 'p')], document


def test_a_word_that_the_line_broke_is_made_whole_although_its_halves_could_be_words():
    broken = 'הרא־שונה למר־חקים להת־נפח במש־חקים'.split()
    for word in broken:
        left, right = word.split('־')
        assert _ready.join(f'אז {left}־', f'{right}, אמר') == f'אז {left}־{right}, אמר'  # only when asked
        for dash in '־-':
            assert _ready.join(f'אז {left}{dash}', f'{right}, אמר', broken=True) == f'אז {left}{right}, אמר'
    for word in 'על־ידי שעל־ידי בית־ספר אי־אפשר בין־לאומי קול־נוע כדור־סל כל־כך בן־אדם יום־טוב תל־אביב אנשי־שרת'.split():
        left, right = word.split('־')
        assert _ready.join(f'אז {left}־', right, broken=True) == f'אז {word}'
    assert _ready.join('בוא על-', 'ידי חבר', broken=True) == 'בוא על-ידי חבר'


def test_a_short_word_after_a_maqaf_is_not_drawn_into_the_word_before_it():
    """Without its maqaf each of these spells another word."""
    for word in 'שודד־ים אחרי־כן כמו־כן שש־עשרה בוא־נא גלי־ים שְׁהוּת־מָה'.split():
        left, right = word.split('־')
        for dash in '־-':
            for broken in (True, False):
                assert _ready.join(f'אז {left}{dash}', f'{right}, אמר', broken=broken) == f'אז {left}{dash}{right}, אמר'
    assert _ready.join('אז ישר־', 'אל', broken=True) == 'אז ישראל'


def test_the_rest_of_the_book_tells_whether_a_line_broke_a_word():
    book = _ready.BookWords(['אמר זלמנבורג, ובא', 'הוא וגרינדלשטיין באו אל בר־כוכבון', 'ראה את שמש־הקהילה ואת קרו־'])
    for left, right, joined in (('זלמנ', 'בורג', True), ('גרינדל', 'שטיין', True), ('לזלמנ', 'בורג', True), ('בר', 'כוכבון', False),
                                ('שמש', 'הקהילה', False), ('קרו', 'בצקי', False)):
        for dash in '־-':
            assert _ready.join(f'אז {left}{dash}', f'{right}. אמר', broken=book) == f'אז {left}{"" if joined else dash}{right}. אמר'
        assert _ready.join(f'אז {left}־', right, broken=True) == f'אז {left}־{right}' or (left, right) == ('שמש', 'הקהילה')


def test_a_second_maqaf_does_not_keep_a_broken_word_apart():
    assert _ready.join('אז חשי־', 'בות־רבה לו', broken=True) == 'אז חשיבות־רבה לו'


def test_join_end_of_line_hyphen_and_maqaf():
    assert _ready.join('הלכנו אל הספ־', 'רייה הגדולה') == 'הלכנו אל הספרייה הגדולה'
    assert _ready.join('הלכנו אל הספ-', 'רייה') == 'הלכנו אל הספרייה'
    # a real maqaf compound keeps its maqaf, with no space
    assert _ready.join('הוא בא על־', 'ידי חבר') == 'הוא בא על־ידי חבר'
    assert _ready.join('הוא בא בית־', 'ספר חדש') == 'הוא בא בית־ספר חדש'
    # a hyphen that does not make a word stays
    assert _ready.join('דו-', 'שיח') == 'דו-שיח'
    # an ordinary line end is a space
    assert _ready.join('בוקר', 'טוב') == 'בוקר טוב'
    # a lone dash is not a split word
    assert _ready.join('בוקר -', 'טוב') == 'בוקר - טוב'


def test_spaces_around_punctuation_and_letter_spaced_emphasis():
    assert _ready.tidy('מה שלומך ? טוב , תודה ! (  שלום )') == 'מה שלומך? טוב, תודה! (שלום)'
    assert _ready.tidy('אמר : כן ; ולא .') == 'אמר: כן; ולא.'
    assert _ready.tidy('וזה מ ו ד ג ש מאוד') == 'וזה **מודגש** מאוד'
    assert _ready.tidy('הם א ב') == 'הם א ב'  # two letters are not emphasis
    assert _ready.tidy('בית-ספר — ועל-ידי צה"ל-נט') == 'בית־ספר – ועל־ידי צה"ל־נט'
    assert _ready.tidy('ב-43 03-555 well-known אבל- לא') == 'ב-43 03-555 well-known אבל- לא'


def test_paragraphs_poems_and_page_marker_at_the_end(tmp_path):
    store = book(tmp_path, [
        line('r1', 'כותרת רצה', 'running_head'),
        line('n1', '17', 'page_number'),
        line('a1', 'השורה הראשונה של הפסקה', paragraph=1),
        line('a2', 'ממשיכה בשורה השנייה .', paragraph=1),
        line('v1', 'שורה ראשונה של שיר', 'verse', 2),
        line('v2', 'שורה שנייה של שיר', 'verse', 2),
        line('b1', 'פסקה חדשה', paragraph=3),
    ], [line('c1', 'עמוד שני', paragraph=1), line('n2', '18', 'page_number')])
    target = tmp_path / 'ready.docx'
    export_docx(store, target, preset='proofreading-ready')
    found, document = paragraphs(target)
    assert found == ['השורה הראשונה של הפסקה ממשיכה בשורה השנייה.', 'שורה ראשונה של שיר', 'שורה שנייה של שיר', 'פסקה חדשה',
                     '[עמ׳ 17]', 'עמוד שני', '[עמ׳ 18]']
    assert not list(document.iter(W + 'br'))
    assert 'כותרת רצה' not in ''.join(found)


def test_text_export_and_default_stays_the_layout(tmp_path):
    store = book(tmp_path, [line('a1', 'הספ־', paragraph=1), line('a2', 'רייה פתוחה ?', paragraph=1),
                            line('e1', 'זה מ ו ד ג ש', paragraph=2), line('n1', '5', 'page_number')])
    target = tmp_path / 'ready.txt'
    export_text(store, target, preset='proofreading-ready')
    assert target.read_text(encoding='utf-8') == 'הספרייה פתוחה?\n\nזה **מודגש**\n\n[עמ׳ 5]\n'
    export_text(store, target, preset='proofreading-ready', keep_marks=False)
    assert 'מודגש' in target.read_text(encoding='utf-8') and '**' not in target.read_text(encoding='utf-8')
    export_text(store, target)  # the library default is still the printed layout
    assert target.read_text(encoding='utf-8').startswith('הספ־\nרייה')


def test_emphasis_becomes_real_bold_in_word(tmp_path):
    store = book(tmp_path, [line('a1', 'וזה מ ו ד ג ש מאוד', paragraph=1)])
    target = tmp_path / 'bold.docx'
    export_docx(store, target, preset='proofreading-ready')
    found, document = paragraphs(target)
    assert found == ['וזה מודגש מאוד']
    assert [''.join(t.text for t in r.iter(W + 't')) for r in document.iter(W + 'r') if r.find(f'{W}rPr/{W}b') is not None] == ['מודגש']
