"""A page somebody already worked on is cut, joined, and cut elsewhere: nothing of their work is lost, and one step takes it back."""

import json
from copy import deepcopy

import pytest
import support

from heocr_proofreader import recut
from heocr_proofreader.model import Line, Note, Page, PageText, Picture, Reading, TextLine, Token, Word
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Sheet

R, L = "p0001r", "p0001l"


def row(n, text, left, right, top, **more):
    """A line whose words stand from right to left between two places."""
    words, step = text.split(), (right - left) / len(text.split())
    tokens = [Token(f"{n}t{i}", word, box=(right - (i + 1) * step, top, right - i * step, top + .02)) for i, word in enumerate(words)]
    return TextLine(n, tokens, box=(left, top, right, top + .02), **more)


def spread(*lines, **more):
    return Sheet(Page("p0001", state="open"), PageText("p0001", list(lines), **more))


def texts(sheet):
    return [line.text for line in sheet.text.lines]


def marked(sheet):
    return [line.text for line in sheet.text.lines if any(token.why == recut.WHY and token.mark for token in line.tokens)]


def test_every_row_goes_to_its_page_in_its_order():
    whole = spread(row("a", "שורה ראשונה בימין", .55, .95, .1), row("b", "שורה ראשונה בשמאל", .05, .45, .1),
                   row("c", "שורה שנייה בימין", .55, .95, .2, kind="heading", by="user"), row("d", "שורה שנייה בשמאל", .05, .45, .2))
    right, left = recut.cut(whole, .5)
    assert texts(right) == ["שורה ראשונה בימין", "שורה שנייה בימין"] and texts(left) == ["שורה ראשונה בשמאל", "שורה שנייה בשמאל"]
    assert (right.page.id, right.page.side, left.page.id, left.page.side) == (R, "right", L, "left")
    assert right.text.lines[0].box == pytest.approx((.1, .1, .9, .12)) and left.text.lines[0].box == pytest.approx((.1, .1, .9, .12))
    assert (right.text.lines[1].kind, right.text.lines[1].by) == ("heading", "user")
    assert not marked(right) + marked(left)


def test_a_row_read_across_both_pages_is_divided_between_its_words_and_marked():
    line = row("a", "אחת שתיים שלוש ארבע", .1, .9, .1)
    line.tokens[0].by = "user"
    right, left = recut.cut(spread(line), .5)
    assert texts(right) == ["אחת שתיים"] and texts(left) == ["שלוש ארבע"]
    assert marked(right) == ["אחת שתיים"] and marked(left) == ["שלוש ארבע"]
    assert right.text.lines[0].tokens[0].by == "user"  # a settled word keeps its letters and its say
    assert right.text.lines[0].box[2] == pytest.approx(.8) and left.text.lines[0].box[0] == pytest.approx(.2)


def test_a_row_without_a_place_goes_where_its_neighbour_is_and_is_marked():
    bare = TextLine("x", [Token("xt", "תוספת", by="user")])
    right, left = recut.cut(spread(row("a", "בימין", .6, .9, .1), row("b", "בשמאל", .1, .4, .1), bare), .5)
    assert texts(right) == ["בימין"] and texts(left) == ["בשמאל", "תוספת"] and marked(left) == ["תוספת"]
    right, left = recut.cut(spread(bare, row("b", "בשמאל", .1, .4, .1)), .5)
    assert texts(right) == [] and texts(left) == ["תוספת", "בשמאל"]


def test_a_row_a_little_over_the_cut_stays_whole_and_is_marked():
    right, left = recut.cut(spread(row("a", "שלוש מילים כאן", .48, .9, .1)), .5)
    assert texts(right) == ["שלוש מילים כאן"] == marked(right) and texts(left) == []
    assert right.text.lines[0].box[0] == 0


def test_notes_pictures_and_frames_go_along():
    lines = [row("a", "כותרת במסגרת", .6, .9, .1, frame="f", frame_align="center"), row("b", "מול המסגרת", .1, .4, .1, frame="f")]
    whole = spread(*lines, notes=[Note("n1", "לבדוק", "bt0"), Note("n2", "על כל העמוד")],
                   pictures=[Picture("p1", (.2, .5, .8, .7)), Picture("p2", (.1, .8, .505, .9)), Picture("p3", (.6, .8, .7, .9), "none")])
    right, left = recut.cut(whole, .5)
    assert [n.id for n in right.text.notes] == ["n2"] and [n.id for n in left.text.notes] == ["n1"]
    assert [p.box for p in right.text.pictures] == [pytest.approx((0, .5, .6, .7)), pytest.approx((.2, .8, .4, .9))]
    assert [p.box for p in left.text.pictures] == [pytest.approx((.4, .5, 1, .7)), pytest.approx((.2, .8, 1, .9))]
    assert right.text.lines[0].frame and left.text.lines[0].frame and right.text.lines[0].frame_align == "center"
    joined = recut.join(right, left)
    assert [p.box for p in joined.text.pictures][0] == pytest.approx((.2, .5, .8, .7)) and len(joined.text.pictures) == 3
    assert {n.id for n in joined.text.notes} == {"n1", "n2"}


def test_joining_makes_one_row_again_of_a_divided_one():
    whole = spread(row("a", "אחת שתיים שלוש ארבע", .1, .9, .1), row("b", "בימין", .6, .9, .2), row("c", "בשמאל", .1, .4, .2))
    before = deepcopy(whole)
    joined = recut.join(*recut.cut(whole, .5))
    assert texts(joined) == texts(before) and not marked(joined) and joined.page.id == "p0001"
    for a, b in zip(joined.text.tokens(), before.text.tokens(), strict=True):
        assert (a.id, a.text) == (b.id, b.text) and a.box == pytest.approx(b.box)


def test_halves_with_the_same_names_are_told_apart_when_joined():
    """Each half was read by itself: both have a first line of the same id."""
    right, left = (Sheet(Page(f"p0001{side}", 0, name, crop, state=state), PageText(f"p0001{side}", [row("a", text, .1, .9, .1)],
                   notes=[Note("n", "הערה", "at0")]), log=[{"at": at, "do": "note", "token": "at0"}])
                   for side, name, crop, state, text, at in (("r", "right", (.5, 0, 1, 1), "done", "עמוד ימני", "2"), ("l", "left", (0, 0, .5, 1), "open", "עמוד שמאלי", "1")))
    joined = recut.join(right, left)
    ids = [t.id for t in joined.text.tokens()] + [line.id for line in joined.text.lines] + [n.id for n in joined.text.notes]
    assert len(set(ids)) == len(ids) == 8 and joined.page.state == "open"
    other = joined.text.lines[1].tokens[0].id
    assert joined.text.notes[1].token == other and [r["token"] for r in joined.log] == [other, "at0"]
    assert [line.paragraph for line in joined.text.lines] == [0, 1]


def test_another_cut_puts_a_row_at_its_height_on_the_other_page():
    halves = recut.cut(spread(row("a", "ראש", .6, .9, .1), row("b", "סוף", .6, .9, .3), row("m", "באמצע", .42, .48, .2), row("c", "שמאל", .1, .3, .2)), .5)
    right, left = recut.again(halves, .4)
    assert texts(right) == ["ראש", "באמצע", "סוף"] and texts(left) == ["שמאל"] and marked(right) == ["באמצע"]
    assert texts(halves[0]) == ["ראש", "סוף"]  # what was given stays as it was


def test_readings_are_shared_too_also_those_without_places():
    whole = spread(row("a", "עמוד ימני", .6, .9, .1), row("b", "עמוד שמאלי", .1, .4, .1))
    whole.readings = {"heocr": Reading("heocr", "heocr", lines=[Line([Word("ימני", (.6, .1, .7, .12)), Word("שמאלי", (.1, .1, .2, .12))], box=(.1, .1, .7, .12))]),
                      "gemini": Reading("gemini", "gemini", cost_usd=.5, lines=[Line([Word("שמאלי")]), Line([Word("ימני")])])}
    right, left = recut.cut(whole, .5)
    for reader in ("heocr", "gemini"):
        assert [half.readings[reader].text for half in (right, left)] == ["ימני", "שמאלי"]
    assert right.readings["gemini"].cost_usd + left.readings["gemini"].cost_usd == .5
    joined = recut.join(right, left)
    assert sorted(joined.readings) == ["gemini", "heocr"] and joined.readings["gemini"].cost_usd == .5


def test_a_finished_page_is_open_again_only_where_there_is_something_to_look_at():
    whole = spread(row("a", "בימין", .6, .9, .1), row("b", "בשמאל", .1, .4, .1), TextLine("x", [Token("xt", "בלי מקום")]))
    whole.page.state, whole.done = "done", deepcopy(whole.text)
    right, left = recut.cut(whole, .5)
    assert (right.page.state, left.page.state) == ("done", "open")
    assert texts(Sheet(left.page, left.done)) == ["בשמאל", "בלי מקום"] and not any(t.mark for t in left.done.tokens())


def test_what_a_newer_version_saved_goes_along():
    line = row("a", "אחת שתיים שלוש ארבע", .1, .9, .1)
    line.newer, line.tokens[0].newer, line.tokens[3].newer = {"tint": 1}, {"glow": 2}, {"glow": 3}
    whole = spread(line, newer={"sky": "כחול"})
    halves = recut.cut(whole, .5)
    assert all(half.text.newer == {"sky": "כחול"} and half.text.lines[0].newer == {"tint": 1} for half in halves)
    text = recut.join(*halves).text
    assert (text.newer, text.lines[0].newer, [t.newer for t in text.tokens()]) == ({"sky": "כחול"}, {"tint": 1}, [{"glow": 2}, {}, {}, {"glow": 3}])


def test_the_other_edition_is_divided_where_the_left_page_begins():
    whole = spread(row("a", "אחת שתיים שלוש", .6, .9, .1), row("b", "ארבע חמש שש", .1, .4, .1))
    whole.reference = "אחת שתים שלוש\nארבע חמש שש"
    assert [half.reference for half in recut.cut(whole, .5)] == ["אחת שתים שלוש\n", "ארבע חמש שש"]


# -- in a book ---------------------------------------------------------------------------------


@pytest.fixture
def session(tmp_path):
    session = support.open_madeup(tmp_path, services=False)
    support.wait_for(lambda: support.all_read(session, 2) and all(session.store.text(p) for p in support.PAGES))
    yield session
    session.close()


def typed(session, page, n, word):
    token = [t for t in session.store.text(page).tokens() if t.text][n]
    session.edit(page, {"do": "type", "token": token.id, "text": word})


def words(session, *pages):
    return sorted(t.text for page in pages for t in session.store.text(page).tokens() if t.text)


def files(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file() and p.name != "scan.jpg"}


def test_join_cut_and_take_both_back(session):
    store = session.store
    typed(session, R, 0, "מימין")
    typed(session, L, 1, "משמאל")
    at, had = store.page(R).crop[0], words(session, R, L)
    before = {p: files(store.page_folder(p)) for p in (R, L)}
    whole, = session.set_split(0, None)
    assert store.book().pages == [whole, "p0002"] and words(session, whole) == had
    assert store.page(whole).state == "open" and len(store.readings(whole)) == 2
    right, left = session.set_split(0, at)
    assert len({R, L, whole, right, left}) == 5  # no page takes the name of another
    assert words(session, right, left) == had and "מימין" in words(session, right) and "משמאל" in words(session, left)
    assert session.page_view(right)["undo_cut"] and not session.page_view(right)["undo"]
    assert session.undo_split(right) == [whole] and session.undo_split(whole) == [R, L] and store.book().pages == [R, L, "p0002"]
    assert {p: files(store.page_folder(p)) for p in (R, L)} == before
    assert "undo_cut" not in session.page_view(R)
    assert session.page_view(R)["undo"]  # the page's own step back is there again
    session.edit(R, {"do": "undo"})
    assert "מימין" not in words(session, R)


def test_work_after_the_cut_is_not_taken_back_with_it(session):
    typed(session, R, 0, "מימין")
    whole, = session.set_split(0, None)
    right, left = session.set_split(0, .5)
    typed(session, left, 0, "אחרי")
    with pytest.raises(PartError, match="cut_changed"):
        session.undo_split(right)
    session.edit(left, {"do": "undo"})  # taken back by itself: now nothing stands in the way
    assert session.undo_split(right) == [whole]
    right, left = session.set_split(0, .5)
    typed(session, left, 0, "אחרי")
    joined, = session.set_split(0, None)  # joining keeps it
    assert {"מימין", "אחרי"} <= set(words(session, joined))


def test_a_marked_row_is_settled_by_itself_or_with_the_page(session):
    typed(session, R, 0, "מימין")
    text = session.store.text(R)
    for line in text.lines[:2]:
        line.box = None
        for token in line.tokens:
            token.box, token.by, token.mark = None, "user", ""
    session.store.save_text(text)
    session.set_split(0, None)
    right, _ = session.set_split(0, .5)

    def places():
        return [t for t in session.store.text(right).tokens() if t.why == recut.WHY and t.mark]
    first, second = places()
    session.edit(right, {"do": "confirm", "token": first.id})
    assert [t.id for t in places()] == [second.id]
    session.edit(right, {"do": "read_page", "revision": session.store.text(right).revision})
    assert session.store.page(right).state == "done" and not places()


def test_what_is_refused(session):
    typed(session, R, 0, "מימין")
    store = session.store
    with pytest.raises(PartError, match="cut_turn"):
        session.set_split(0, .5, 90)
    (store.page_folder(R) / "text 2.json").write_text(json.dumps({"page": R, "lines": [{"id": "z", "tokens": [{"id": "zt", "text": "אחר"}]}]}), "utf-8")
    with pytest.raises(PartError, match="cut_other_text"):
        session.set_split(0, None)
    (store.page_folder(R) / "text 2.json").unlink()
    path = store.page_folder(R) / "text.json"
    kept = path.read_text("utf-8")
    path.write_text(json.dumps({**json.loads(kept), "schema": 999}), "utf-8")
    with pytest.raises(PartError, match="newer_page"):
        session.set_split(0, None)
    path.write_text(kept, "utf-8")
    store.save_transcription("טקסט", {R: "טקסט"})
    with pytest.raises(PartError, match="cut_typed"):
        session.set_split(0, None)
    assert "מימין" in words(session, R) and session.set_split(0, store.page(R).crop[0]) == [R, L]  # the cut it has


def test_a_half_that_was_not_read_yet_is_not_joined(session):
    typed(session, R, 0, "מימין")
    for name in ("text.json", "log.jsonl"):
        (session.store.page_folder(L) / name).unlink(missing_ok=True)
    with pytest.raises(PartError, match="not_read_yet"):
        session.set_split(0, None)


def test_a_finished_book_keeps_its_progress_and_the_reference(session):
    store = session.store
    store.save_reference("ימין שמאל", {R: "ימין", L: "שמאל"})
    for page in (R, L):
        session.edit(page, {"do": "read_page", "revision": store.text(page).revision})
    whole, = session.set_split(0, None)
    assert store.page(whole).state == "done" and store.book().progress.done == 1 and store.reference(whole) == "ימין\nשמאל"
    session.undo_split(whole)
    assert store.book().progress.done == 2 and [store.reference(p) for p in (R, L)] == ["ימין", "שמאל"]


def test_the_window_cuts_and_takes_it_back(session):
    from heocr_proofreader.window import Api
    api = Api(Settings())
    api._session = session
    api.call("show", R)
    token = next(t for t in session.store.text(R).tokens() if t.text)
    api.call("edit", R, {"do": "type", "token": token.id, "text": "מימין"})
    assert api.call("set_split", 0, None, 90) == {"error": "cut_turn"}
    whole, = api.call("set_split", 0, None, 0)
    view = api.call("show", whole)
    assert view["undo_cut"] and not view["undo"] and [p["id"] for p in api.call("book_view")["pages"]] == [whole, "p0002"]
    assert api.call("undo_split", whole) == [R, L]
    view = api.call("show", R)
    assert view["undo"] and "undo_cut" not in view
    assert "מימין" not in [t["text"] for line in api.call("edit", R, {"do": "undo"})["text"]["lines"] for t in line["tokens"]]


@pytest.mark.parametrize("during_publication", [True, False])
def test_undo_protects_a_save_before_history_is_available(session, monkeypatch, during_publication):
    from heocr_proofreader.store import Store

    typed(session, R, 0, "מימין")
    other = Store(session.store.folder)

    def save(page):
        text = other.text(page)
        token = next(t for t in text.tokens() if t.text)
        token.text, token.by = "אחרכך", "user"
        other.save_text(text, {"do": "type", "token": token.id, "text": token.text})

    if during_publication:
        publish = session.store.replace_pages

        def publish_and_edit(old, sheets):
            result = publish(old, sheets)
            save(result["new"][0])
            return result

        monkeypatch.setattr(session.store, "replace_pages", publish_and_edit)
    whole, = session.set_split(0, None)
    if not during_publication:
        def full(*args, **kwargs):
            raise OSError(28, "full")

        monkeypatch.setattr(other, "_append", full)
        with pytest.raises(OSError):
            save(whole)
    with pytest.raises(PartError, match="cut_changed"):
        session.undo_split(whole)
    assert "אחרכך" in words(session, whole)
