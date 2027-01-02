import pytest

from heocr_proofreader.export._paragraphs import continues_page
from heocr_proofreader.model import TextLine, Token


def prose(text, top, *, left=.12, right=.90, paragraph=0, starts=None):
    return TextLine(str(top), [Token(str(top), text)], box=(left, top, right, top+.025),
                    paragraph=paragraph, starts=starts)


@pytest.mark.parametrize('last, joins', [('מילה', True), ('מילה,', True), ('מילה.', False), ('מילה."', False), ('מילה:', False), ('מילה;', False)])
def test_without_a_type_measure_a_sentence_that_has_not_ended_goes_on(last, joins):
    previous = [prose(last, .71)]
    current = [prose('פתיחה חדשה', .11), prose('והלאה', .15)]
    assert continues_page(previous, current) == joins


@pytest.mark.parametrize('opening', ['2. בחצר', 'ב) בחדר', '(3) בכניסה', '—שלום לך', '-- שלום לך'])
def test_a_list_or_new_turn_of_dialogue_starts_its_own_paragraph(opening):
    previous = [prose('הלכנו בדרך אל הבית', .65), prose('בחוץ ירד הערב', .69)]
    current = [prose(opening, .11), prose('נעצרנו ליד השער', .15)]
    assert not continues_page(previous, current)


@pytest.mark.parametrize('indent', [False, True])
def test_only_a_known_indented_style_joins_after_a_sentence(indent):
    previous = [prose('השמש עלתה בשקט', .58),
                prose('הרוח עברה בגינה', .62, right=.84 if indent else .90, paragraph=1),
                prose('אחר כך חזרו הציפורים.', .66, paragraph=1)]
    current = [prose('נערה קראה להן שוב', .13), prose('שמעו אותה מן החלון', .17)]
    assert continues_page(previous, current) is indent
    current[0].box = (.12, .13, .86, .155)
    assert not continues_page(previous, current)


@pytest.mark.parametrize('kind', ['heading', 'verse'])
def test_another_text_kind_cannot_continue_the_prose(kind):
    previous = [prose('הלכנו אל הבית', .65), prose('בחוץ ירד הערב', .69)]
    current = [prose('שיר קטן', .11), prose('נשמע ליד השער', .15)]
    current[0].kind = kind
    assert not continues_page(previous, current)


def test_measure_the_column_that_reaches_the_boundary():
    previous = [prose('בצד הימני של העמוד', .60, left=.55, right=.91),
                prose('הסיפור התקדם', .65, left=.55, right=.91),
                prose('משם פנינו אל השער', .60, left=.09, right=.43),
                prose('והשומר קרא אחרינו', .64, left=.09, right=.43)]
    current = [prose('מן החצר פנימה', .10, left=.55, right=.91),
               prose('עצרנו להקשיב', .14, left=.55, right=.91),
               prose('בצד השני של העמוד', .10, left=.08, right=.42)]
    assert continues_page(previous, current)


def test_frequent_stanza_gaps_prevent_automatic_joins_even_if_ocr_calls_them_text():
    previous = [prose('שרו על פני המים', top)
                for top in (.38, .41, .47, .50, .56, .59, .65, .68, .74)]
    current = [prose('מתוך דממה ארוכה', .12), prose('יצא קול מן ההר', .15)]
    assert not continues_page(previous, current)
    current[0].starts = False
    assert continues_page(previous, current)


def test_a_paired_dash_is_different_from_a_dialogue_ending():
    previous = [prose('סיפרנו זאת בחצר', .62), prose('והמכתב כתב על השולחן —', .66)]
    current = [prose('תחת האור הצהוב — תשובה קצרה', .12), prose('והחזיר אותו לכיסו', .16)]
    assert continues_page(previous, current)
    previous[-1].tokens[0].text = 'כך נגמר הדבר. —'
    assert not continues_page(previous, current)


@pytest.mark.parametrize('last_left, first_right', [(.40, .85), (.12, .85), (.40, .90)])
def test_a_short_last_row_or_an_indented_first_one_opens_a_paragraph(last_left, first_right):
    """One sign is enough: even a comma at the end of the page does not join the two."""
    previous = [prose('הלכנו בדרך אל הבית', .61), prose('ובחוץ ירד הערב לאט', .65), prose('ישבו שם,', .69, left=last_left)]
    current = [prose('מאז חזרו אליו', .11, right=first_right), prose('נעצרנו ליד השער', .15), prose('והלכנו משם', .19)]
    assert not continues_page(previous, current)
