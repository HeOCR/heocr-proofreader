"""A page beside its reference text: line by line, letters decide, niqqud and punctuation are minor."""

from heocr_proofreader import deciding
from heocr_proofreader.model import PageText, TextLine, Token


def page(*rows, kinds=None):
    kinds = kinds or {}
    return PageText('p', [TextLine(f'l{i}', [Token(f'l{i}w{j}', w) for j, w in enumerate(row.split())], kinds.get(i, 'text'))
                          for i, row in enumerate(rows)])


def flags(words):
    return [(w, f) for w, f in words if f]


def test_the_same_words_with_other_line_breaks_show_nothing():
    assert deciding.reference_diff(page('בבוקר יום החמישי', 'נכנסה ספינה קטנה.'),
                                   'בבוקר יום\nהחמישי נכנסה ספינה\nקטנה.') == {'lines': [], 'compared': 2}


def test_letters_are_major_niqqud_punctuation_and_full_spelling_minor():
    found = deciding.reference_diff(page('בבוקר יום החמישי', 'נכנסה ספינה קטנה', 'אל הנמל הישן'),
                                     'בַּבֹּקֶר יום החמישי, נכנסה ספינה גדולה אל הנמל הישן')
    first, second = found['lines']
    assert (first['line'], first['major']) == ('l0', False)
    assert flags(first['text']) == [('בבוקר', 'minor'), ('החמישי', 'minor')]
    assert flags(first['reference']) == [('בַּבֹּקֶר', 'minor'), ('החמישי,', 'minor')]
    assert (second['line'], second['major']) == ('l1', True)
    assert flags(second['text']) == [('קטנה', 'major')] and flags(second['reference']) == [('גדולה', 'major')]
    assert found['compared'] == 3


def test_words_only_one_side_has_stay_on_their_line():
    found = deciding.reference_diff(page('שומר המגדלור ירד', 'והפנס דולק בידו'),
                                    'שומר המגדלור הזקן ירד והפנס עוד דולק בידו')
    assert [(line['line'], flags(line['reference'])) for line in found['lines']] == [
        ('l0', [('הזקן', 'major')]), ('l1', [('עוד', 'major')])]
    assert all(flags(line['text']) == [] for line in found['lines'])
    # A word only the page has is major on the page side.
    extra = deciding.reference_diff(page('שומר המגדלור ירד מהר'), 'שומר המגדלור ירד')
    assert flags(extra['lines'][0]['text']) == [('מהר', 'major')]


def test_running_heads_and_page_numbers_are_never_listed():
    lines = page('סיפורי הנמל', 'בבוקר יום החמישי', '12', kinds={0: 'running_head', 2: 'page_number'})
    # Whether the reference keeps them or drops them.
    assert deciding.reference_diff(lines, 'בבוקר יום החמישי') == {'lines': [], 'compared': 1}
    assert deciding.reference_diff(lines, 'סיפורי הנמל בבוקר יום החמישי 12') == {'lines': [], 'compared': 1}
    found = deciding.reference_diff(lines, 'סיפורי הנמל בבוקר יום השישי 12')
    assert [(line['line'], flags(line['reference'])) for line in found['lines']] == [('l1', [('השישי', 'major')])]
    assert deciding.reference_diff(page(), 'משהו') == {'lines': [], 'compared': 0}
