"""A request to skip vowel checks is never an answer about a sign or a letter."""

from types import SimpleNamespace

import pytest

from heocr_proofreader import imported
from heocr_proofreader.model import Choice, Line, PageText, Reading, TextLine, Token, Word
from heocr_proofreader.workflow import Session

BOX = (.2, .1, .4, .15)


def example(sign=","):
    def pair(i, typed, scan):
        return Token(i, typed, [Choice(typed, ["transcript"]), Choice(scan, ["heocr"])],
                     "soft", "transcription_small", box=BOX if i == "b" else None)

    tokens = [pair("a", "עלה", "עָלָה"), pair("b", "אור" + sign, "אוֹר" + sign), pair("c", "חדש", "חָדָשׁ")]
    readings = {name: Reading(name, "heocr", lines=[Line([Word("אוֹר" + sign, BOX)])], page="p")
                for name in ("heocr", "heocr-n2")}
    text = PageText("p", [TextLine("v", tokens, kind="verse")], readings=list(readings))
    return text, readings


@pytest.mark.parametrize("sign", list(".,!?:;"))
def test_view_only_after_opting_in(sign):
    text, readings = example(sign)
    record = SimpleNamespace(state="ready")
    store = SimpleNamespace(transcription=lambda _: ("עלה אור" + sign + " חדש", True), readings=lambda _: readings)
    session = SimpleNamespace(store=store, keep_unpointed=False)
    assert Session._points_view(session, record, text) == (text, True)
    session.keep_unpointed = True
    assert imported.skippable_points(text) == {"a", "c"}
    view, offer = Session._points_view(session, record, text)
    assert offer and not any(t.mark for t in view.tokens())
    assert all(t.mark == "soft" for t in text.tokens())
    assert [t.text for t in view.tokens()] == [t.text for t in text.tokens()]
    store.transcription = lambda _: ("עָלה אור" + sign + " חדש", True)
    assert Session._points_view(session, record, text) == (text, False)
    record.state = "done"
    assert Session._points_view(session, record, text) == (text, False)


@pytest.mark.parametrize("other", ["אוֹר", "אוֹר.", "אוֹר,,", "אוֹר ,", "עוֹר,", "אוֹר־", "אוֹר,\u200e"])
def test_both_local_words_must_agree_literally_except_for_points(other):
    text, readings = example()
    readings["heocr-n2"].lines[0].words[0].text = other
    assert not imported.confirmed_endings(text, readings)
    readings["heocr-n2"].lines.append(Line([Word("אוֹר,", (.6, .1, .8, .15))]))
    assert not imported.confirmed_endings(text, readings)


def test_no_substitutes_for_a_second_reading_here():
    text, readings = example()
    second = readings.pop("heocr-n2")
    assert not imported.confirmed_endings(text, readings)
    readings["heocr-n2"] = second
    second.reason = "model_fallback"
    assert not imported.confirmed_endings(text, readings)
    second.reason = ""
    second.page = "earlier"
    assert not imported.confirmed_endings(text, readings)
    second.page = "p"
    assert imported.confirmed_endings(text, readings) == {"b"}
    for box in (None, (.2, .1, .21, .15)):
        text.lines[0].tokens[1].box = box
        for reading in readings.values():
            reading.lines[0].words[0].box = box
        assert not imported.confirmed_endings(text, readings)


@pytest.mark.parametrize("neighbour", [",", "", "אור"])
def test_no_shortcut_next_to_detached_sign_gap_or_repeat(neighbour):
    text, readings = example()
    text.lines[0].tokens[2].text = neighbour
    assert not imported.confirmed_endings(text, readings)


@pytest.mark.parametrize("changed", ["אור", "אור?", "אור,,", "עור,"])
def test_no_shortcut_for_a_typing_error(changed):
    text, readings = example()
    token = text.lines[0].tokens[1]
    token.text = token.choices[0].text = changed
    assert not imported.confirmed_endings(text, readings)


def test_leave_strong_marks_answers_and_complex_endings_alone():
    for ending in ("…", "?!", "־", "״", "׳"):
        text, readings = example(ending)
        assert not imported.confirmed_endings(text, readings)
    text, readings = example()
    token = text.lines[0].tokens[1]
    token.mark = "strong"
    assert not imported.confirmed_endings(text, readings)
    token.mark, token.by = "soft", "user"
    assert not imported.confirmed_endings(text, readings)
