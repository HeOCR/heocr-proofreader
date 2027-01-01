"""The reader returned an interior line in the margin. All pages are invented."""

from dataclasses import replace

import pytest

from heocr_proofreader import imported
from heocr_proofreader.model import PageText, TextLine, Token


def poem(at, *, split=False):
    lines = []
    for n, row in enumerate(("יצאנו מן הבית", "על ענפי עץ התות", "ציפור קטנה", "שרה לנו שיר חדש", "לפני שהאיר היום")):
        words = []
        y = .2 + n * .1
        for j, word in enumerate(row.split()):
            x = .75 - .13 * j
            words.append(Token(f"{n}-{j}", word, exact=True, box=(x, y, x + .1, y + .04)))
        lines.append(TextLine(str(n), words, kind="verse"))
    typed = " ".join(line.text for line in lines)
    moved = lines.pop(2)
    lines[at:at] = ([replace(moved, id=t.id, tokens=[t]) for t in reversed(moved.tokens)] if split else [moved])
    return PageText("p", lines), typed


@pytest.mark.parametrize("at", [0, 1, 3, 4])
@pytest.mark.parametrize("split", [False, True])
def test_local_displacement(at, split):
    page, typed = poem(at, split=split)
    out = imported.apply(page, typed)
    assert out.text.split() == typed.split()
    assert [(t.text, t.why) for t in out.tokens() if t.mark] == [("ציפור", "transcription_moved")]
    assert all(line.kind == "verse" for line in out.lines)
    again = imported.apply(page, typed, before=out)
    assert again.text == out.text
    assert [t.why for t in again.tokens() if t.mark] == ["transcription_moved"]


@pytest.mark.parametrize("reason", ["real_head", "folio", "title", "above", "below", "uncertain", "other_column",
                                    "repeated", "different", "omitted", "user"])
def test_leave_the_heading_alone(reason):
    page, typed = poem(1)
    line = page.lines[1]
    if reason in ("real_head", "folio", "title"):
        line.kind = {"real_head": "running_head", "folio": "page_number", "title": "heading"}[reason]
    elif reason == "user":
        line.by = "user"
    elif reason == "uncertain":
        line.tokens[1].exact = False
    elif reason == "repeated":
        page.lines[-1].tokens.extend(replace(t, id="again-" + t.id) for t in line.tokens)
        typed += " ציפור קטנה"
    elif reason in ("omitted", "different"):
        typed = typed.replace("ציפור קטנה", "" if reason == "omitted" else "ציפור קטנה!")
    else:
        for t in line.tokens:
            x, y, right, bottom = t.box
            dx, dy = {"above": (0, -.3), "below": (0, .4), "other_column": (-.6, 0)}[reason]
            t.box = x + dx, y + dy, right + dx, bottom + dy
    out = imported.apply(page, typed)
    assert not any(t.why == "transcription_moved" for t in out.tokens())
    assert out.lines[1].text == "ציפור קטנה"
    if reason != "omitted":
        assert any(t.why == "transcription_extra" for t in out.tokens())


@pytest.mark.parametrize("split", [False, True])
def test_move_card_links_the_whole_pair_back_to_reader_order(split):
    page, typed = poem(1, split=split)
    out = imported.apply(page, typed)
    words = [t for t in out.tokens() if t.text in ("ציפור", "קטנה")]
    note = words[0].id
    places = {note: {"typed": [t.id for t in words], "read": ["2-1", "2-0"] if split else ["2-0", "2-1"]}}
    assert imported.move_places(out) == places
    # The book-wide heading check may reclassify a line after comparison.
    out.lines[1].kind = "running_head"
    assert imported.move_places(out) == places
    words[0].by, words[0].mark = "user", ""
    assert imported.move_places(out) == places


def test_moved_passage_without_boxes_needs_unique_evidence():
    words = "בבוקר ענן לבן עבר לאט מעל עצי הגן בשקט עד הלילה".split()
    page = PageText("p", [TextLine("line", [Token(str(i), w) for i, w in enumerate(words)])])
    out = imported.apply(page, "בבוקר מעל עצי הגן בשקט עד ענן לבן עבר לאט הלילה")
    note = next(t for t in out.tokens() if t.why == "transcription_moved")
    move = imported.move_places(out)[note.id]
    assert move["read"] == ["1", "2", "3", "4"]
    assert len(move["typed"]) == 4
    old = [t for t in out.tokens() if t.id in move["read"]]
    out.lines.append(TextLine("repeat", [replace(t, id="repeat-" + t.id) for t in old]))
    assert not imported.move_places(out)
