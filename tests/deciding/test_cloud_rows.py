import pytest

from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Line, Reading, Weights, Word, reading_from_text


def boxed(value, left, right, top):
    return Line([Word(word) for word in value.split()], box=(left, top, right, top + .023))


def compare(local, cloud):
    reading = Reading('heocr', 'heocr', lines=local)
    return decide('p', {'heocr': reading, 'gemini': cloud}, 'old', Weights())


def test_cloud_columns_match_the_boxed_order_including_a_row_spanning_the_gutter():
    opening = boxed('העננים הכבדים כיסו את הרי הצפון בעמק הרחוק מן העיר', .10, .94, .10)
    right = [
        'הילדים הקטנים שיחקו בחצר במשך כל שעות הבוקר',
        'אחד השכנים יצא לשוחח עמם על המסיבה החגיגית',
        'טיפות ראשונות נחתו פתאום על השבילים הלבנים',
    ]
    left = [
        'העצים הגבוהים עמדו דוממים ליד הגדר הישנה',
        'בצד השביל הרחב צמחו שיחים עם פרחים כחולים',
        'הדוכנים בכיכר נסגרו עם רדת הגשם הסוער',
    ]
    local = [opening]
    for index, (r, l) in enumerate(zip(right, left)):
        top = .14 + index * .04
        local.extend((boxed(r, .53, .92, top), boxed(l, .10, .47, top)))
    first, second = opening.text.split(' בעמק ')
    second = 'בעמק ' + second
    cloud = reading_from_text('\n'.join([first, *right, second, *left]), 'gemini', 'gemini')

    result = compare(local, cloud)
    assert [line.text for line in result.lines] == [line.text for line in local]
    assert [line.box for line in result.lines] == [line.box for line in local]
    assert all(not token.mark for token in result.tokens())
    assert len(cloud.lines) == 8


@pytest.mark.parametrize(('one', 'two'), [
    ('כוכבים קטנים זרחו בשמים מעל הגבעה', 'מעבר לעמק נראו חלונות מוארים רבים'),
    ('גשר קטן מואר', 'מפרש כחול רחוק'),
])
def test_repeat_is_removed_only_when_the_cloud_maps_to_a_unique_printed_row(one, two):
    local = [boxed(one, .18, .88, .2), boxed(two, .23, .88, .25)]
    before = reading_from_text(f'{one}\n{one}\n{two} {two}', 'gemini', 'gemini')
    result = compare(local, before)
    assert result.text.split() == f'{one} {two}'.split()
    assert [line.text for line in before.lines] == [one, one, f'{two} {two}']

    local.insert(1, boxed(one, .18, .88, .225))
    printed_twice = reading_from_text(f'{one}\n{one}\n{two}', 'gemini', 'gemini')
    assert compare(local, printed_twice).text.split() == f'{one} {one} {two}'.split()
