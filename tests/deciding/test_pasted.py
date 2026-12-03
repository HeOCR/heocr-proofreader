from heocr_proofreader.deciding import split_pasted
from heocr_proofreader.model import reading_from_text
from support import MADEUP, PAGES, canned


def test_madeup_book_cuts_pages():
    source = (MADEUP / 'pasted-book.txt').read_text(encoding='utf-8')
    result = split_pasted(source, [(p, canned('heocr-n2', p)) for p in PAGES])
    assert set(result.pages) == set(PAGES)
    assert 'הספינה' in result.pages[PAGES[0]]
    assert 'המסחר' in result.pages[PAGES[1]]
    assert 'מַנְעוּל' in result.pages[PAGES[2]]


def test_missing_duplicate_and_introduction():
    contents = ['אחד שני שלישי רביעי חמישי', 'תפוח בננה אגס אפרסק שזיף', 'שולחן כיסא מנורה שטיח חלון']
    pages = [(str(i), reading_from_text(s, 'heocr', 'heocr')) for i, s in enumerate(contents)]
    result = split_pasted('הנה התשובה\n' + contents[0] + '\n' + contents[0] + '\n' + contents[2], pages)
    assert '0' in result.pages and '1' not in result.pages and '2' in result.pages
    assert '1' in result.unsure
    assert any('הנה התשובה' in piece for piece in result.left)
    assert any(contents[0] in piece for piece in result.left)
