"""One warning for a typed page that lost its place, with every difference left intact."""

from copy import deepcopy

from heocr_proofreader import imported
from heocr_proofreader.model import PageText, TextLine, Token


def compare(typed):
    tokens = [Token(str(i), word) for i, word in enumerate("בשוק נמכרו תפוחים ירוקים".split())]
    return imported.apply(PageText("p", lines=[TextLine("a", tokens)]), typed)


def test_fewer_than_half_the_words_match_in_place():
    assert not imported.lost_place(compare("בשוק נמכרו מחר פרחים"))
    lost = compare("בשוק עדיין מחכים לאורחים")
    before = deepcopy(lost)
    assert imported.lost_place(lost)
    assert before == lost
    assert sum(bool(t.mark) for t in lost.tokens()) == 3


def test_count_words_without_points_or_punctuation():
    assert not imported.lost_place(compare("בַּשּׁוּק נמכרו, – תפוחים ירוקים!"))
    assert not imported.lost_place(PageText("p"))
    assert imported.lost_place(imported.apply(PageText("p"), "היום יום חדש"))
