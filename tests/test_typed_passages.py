"""A local second look at a gap in an invented transcription."""

from copy import deepcopy
from threading import Event, RLock
from types import SimpleNamespace

import pytest
from PIL import Image

from heocr_proofreader import imported, reading
from heocr_proofreader.model import PageText, Reading, TextLine, Token, Word
from heocr_proofreader.parts import PageJob
from heocr_proofreader.workflow import Session

FIRST = "בשוק נמכרו תפוחים ירוקים"
LAST = "המחיר נכתב על הלוח"
GAP = "גם אגסים היו שם."


def row(name, text, y):
    tokens = [Token(f"{name}-{i}", word, box=(.8-.2*i, y, .95-.2*i, y+.04), exact=True)
              for i, word in enumerate(text.split())]
    return TextLine(name, tokens, box=(.2, y, .95, y+.04))


def comparison(gap=GAP):
    draft = PageText("p", lines=[row("a", FIRST, .2), row("b", LAST, .32)])
    return imported.apply(draft, f"{FIRST} {gap} {LAST}")


def answer(gap=GAP):
    return [Word(t.text, t.box, exact=True) for line in (row("a", FIRST, .2), row("g", gap, .26), row("b", LAST, .32))
            for t in line.tokens]


def test_only_the_complete_passage_in_its_place():
    text = comparison()
    check, = imported.passages(text)
    assert .15 < check.strip[1] < .2 and .36 < check.strip[3] < .4
    before = deepcopy(text)
    wrong_place = answer()
    wrong_place[3].box = (.2, .1, .35, .14)
    for words in ([], answer("גם אגסים היו"), answer("גם אגסים היו שם"), answer("גם אגסים היו פה."),
                  answer("גם אגסים הָיו שם."), wrong_place, answer()[4:], answer() * 2):
        assert not check.confirm(words)
        assert text == before
    assert check.confirm(answer())
    assert [t.text for t in text.tokens()] == [t.text for t in before.tokens()]
    assert all(not t.mark and not t.why and t.exact for t in text.tokens())
    assert [t.box for t in check.missing] == [w.box for w in answer()[4:8]]
    assert not imported.passages(imported.remark(text, "show"))


def test_half_is_enough_but_a_lost_page_keeps_all_marks():
    half = comparison(GAP + " קונים רבים הגיעו היום")
    assert not imported.lost_place(half) and imported.passages(half)
    lost = comparison(GAP + " קונים רבים הגיעו היום לשוק")
    before = deepcopy(lost)
    assert imported.lost_place(lost) and not imported.passages(lost)
    assert before == lost
    assert not imported.lost_place(PageText("p"))
    assert imported.lost_place(imported.apply(PageText("p"), FIRST))
    assert not imported.lost_place(imported.apply(PageText("p", lines=[row("a", FIRST, .2)]),
                                                  "בַּשּׁוּק נמכרו תפוחים, ירוקים!"))


def test_small_gaps_and_decisions_stay_alone():
    assert not imported.passages(comparison(""))
    assert not imported.passages(comparison("גם היו שם."))
    assert not imported.passages(comparison("גם — היו שם."))
    text = comparison()
    check, = imported.passages(text)
    check.missing[1].by = "user"
    assert not imported.passages(text)
    text = comparison()
    text.lines[0].box = None
    assert not imported.passages(text)


@pytest.mark.parametrize("when", ["ok", "edited", "done", "failed", "closing"])
def test_one_attempt_outside_lock_and_only_for_the_same_draft(when):
    session = Session.__new__(Session)
    session._lock, session._closing = RLock(), Event()
    session._strip_checks = {"p": (1,)}
    session._local = []
    page = SimpleNamespace(state="ready", print="old")
    source = comparison()
    stamp = [1]
    session.store = SimpleNamespace(page=lambda p: page, text_stamp=lambda p: tuple(stamp),
                                    readings=lambda p: {"heocr": Reading("heocr", "heocr")},
                                    scan=lambda p: "scan.jpg", text=lambda p: deepcopy(source))
    calls, saved = [], []
    session._save_with_undo_revision = saved.append

    def read(job, strips, cancel):
        assert job == PageJob("p", "scan.jpg", "old")
        assert len(strips) == 1
        calls.append(1)
        if when == "edited":
            stamp[0] += 1
        if when == "done":
            page.state = "done"
        if when == "failed":
            raise OSError
        if when == "closing":
            cancel.set()
        return [answer()]

    session.parts = SimpleNamespace(reading=SimpleNamespace(read_strips=read))
    assert session._check_strips("p") == (when == "ok")
    assert not session._check_strips("p")
    assert calls == [1] and len(saved) == int(when == "ok")
    assert len([t for t in source.tokens() if t.mark]) == 4


def test_only_the_strip_reaches_the_local_reader(tmp_path, monkeypatch):
    from heocr.ocr.tesseract import Tesseract

    scan = tmp_path / "scan.jpg"
    Image.new("L", (400, 500), 255).save(scan)
    seen = []

    def recognize(crop, dpi, psm):
        seen.append((crop.size, psm))
        word = SimpleNamespace(text="שוק", bbox=(20, 10, 60, 30))
        return SimpleNamespace(lines=[SimpleNamespace(words=[word])])

    monkeypatch.setattr(reading, "tesseract", lambda: "local")
    monkeypatch.setattr(Tesseract, "find", lambda cmd, model: SimpleNamespace(recognize=recognize))
    result = reading.read_strips(PageJob("p", scan, "old"), [(.1, .2, .9, .4)], Event())
    assert seen == [((320, 100), 6)]
    assert result == [[Word("שוק", (.15, .22, .25, .26), exact=True)]]


def test_import_and_late_local_answer_use_the_same_check(tmp_path, monkeypatch):
    from threading import Thread

    from heocr_proofreader.model import Line, Page
    from heocr_proofreader.parts import Parts
    from heocr_proofreader.settings import Settings
    from heocr_proofreader.store import Store

    monkeypatch.setattr(Thread, "start", lambda self: None)  # supply both local answers synchronously
    source = Store.create(tmp_path, "Example")
    source.save_page(Page("p"))
    book = source.book()
    book.pages = ["p"]
    source.save_book(book)
    lines = [Line([Word(t.text, t.box, True) for t in line.tokens], box=line.box)
             for line in (row("a", FIRST, .2), row("b", LAST, .32))]
    calls = []
    local = SimpleNamespace(local_readers=lambda: [SimpleNamespace(id=r, ready=lambda: "") for r in ("heocr", "heocr-n2")],
                            read_strips=lambda job, strips, cancel: calls.append(strips) or [answer()])
    session = Session(source, Settings(), parts=Parts(reading=local))
    session._save("p", Reading("heocr", "heocr", lines=lines))
    session.import_transcription(f"{FIRST} {GAP} {LAST}")
    assert not calls
    assert sum(t.why == "transcription_extra" for t in source.text("p").tokens()) == 4
    session._save("p", Reading("heocr-n2", "heocr", lines=lines))
    assert len(calls) == 1
    assert not any(t.mark for t in source.text("p").tokens())
    session.remark_transcription()
    assert len(calls) == 1
    assert not any(t.mark for t in source.text("p").tokens())


@pytest.mark.parametrize("at_start", [True, False])
def test_at_page_edge_only_the_end_of_the_strip_counts(at_start):
    draft = PageText("p", lines=[row("a", FIRST, .2), row("b", LAST, .32)])
    if not at_start:
        draft.lines = [row("a", FIRST, .65), row("b", LAST, .76)]
    body = f"{FIRST} {LAST}"
    text = imported.apply(draft, f"{GAP} {body}" if at_start else f"{body} {GAP}")
    gap, = imported.passages(text)
    line = row("g", GAP, .12 if at_start else .87)
    rows = [line, draft.lines[0]] if at_start else [draft.lines[-1], line]
    words = [Word(t.text, t.box, True) for line in rows for t in line.tokens]
    extra = Word("עוד", (.1, .1, .2, .2), True)
    assert not gap.confirm([extra, *words] if at_start else [*words, extra])
    assert gap.confirm(words)
