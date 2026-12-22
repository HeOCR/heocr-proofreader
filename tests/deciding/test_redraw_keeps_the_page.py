"""A page drawn again (a late reading, a neighbour's page number) keeps what the proofreader wrote and took out."""

from heocr_proofreader import deciding, editing
from heocr_proofreader.deciding._refresh import merge_current
from heocr_proofreader.model import Choice, PageText, TextLine, Token


def page(*rows):
    return PageText('p0001', [TextLine(f'l{n}', [Token(f't{n}-{i}', word, [Choice(word, ['heocr'])]) for i, word in enumerate(row.split())])
                              for n, row in enumerate(rows)])


def shown(text):
    return [token.text for token in text.tokens() if token.text]


def change(text, **what):
    text = editing.apply(text, what)
    text.shaped = True  # as workflow.edit marks a change of the words
    return text


def test_a_word_written_beside_its_twin_does_not_take_its_place():
    rows = 'הוא הלך לאט אל הים', 'ושם ישב'
    for after in ('t0-2', 't0-1'):  # "לאט לאט" was read as one: the second is added after it, or before it
        current = change(page(*rows), do='insert', after=after, text='לאט')
        assert shown(merge_current(page(*rows), current)) == 'הוא הלך לאט לאט אל הים ושם ישב'.split()


def test_a_line_typed_by_hand_still_goes_with_its_late_reading():
    current = change(page('הוא הלך אל הים', 'ושם ישב'), do='insert_line', line='l0', where='below', text='לאט לאט ובשקט')
    late = page('הוא הלך אל הים', 'לאט לאט ובשקט', 'ושם ישב')
    assert shown(merge_current(late, current)) == 'הוא הלך אל הים לאט לאט ובשקט ושם ישב'.split()


def test_a_word_removed_before_its_line_was_typed_again_does_not_come_back():
    rows = 'הוא הלך לאט אל הים', 'ושם ישב'
    current = change(page(*rows), do='delete', token='t0-1')
    current = deciding.replace_line(current, 'l0', 'הוא לאט אל החוף')
    assert [token.id for token in current.lines[0].tokens] == [f't0-{n}' for n in range(5)]  # the removed word kept its place
    assert shown(merge_current(page(*rows), current)) == 'הוא לאט אל החוף ושם ישב'.split()
