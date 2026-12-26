"""Pictures marked by hand on the scan: saved with the page, undone like any change, and before what the export finds by itself."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import editing, pictures
from heocr_proofreader.deciding._refresh import merge_current
from heocr_proofreader.export import export_docx, export_text
from heocr_proofreader.export._benyehuda import BEN_YEHUDA, found_on, pages_of
from heocr_proofreader.export._ready import READY
from heocr_proofreader.intake import create_book
from heocr_proofreader.model import PageText, Picture, TextLine, Token, dump, load
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api, page_html
from heocr_proofreader.workflow import Session
from support import SCANS, parts

UI = Path(__file__).parents[1] / "src/heocr_proofreader/window/ui"
PHOTO, MAP = (.2, .3, .7, .5), (.3, .6, .8, .8)  # drawn on the scan


def row(ident, text, y, x=(.1, .9), **more):
    words = [Token(f"{ident}-{n}", word, **more) for n, word in enumerate(text.split())]
    return TextLine(ident, words, box=(x[0], y, x[1], y + .02), paragraph=int(y * 100))


@pytest.fixture
def opened(tmp_path):
    store = create_book(SCANS, tmp_path / "library", "ספר לדוגמה")
    page = store.book().pages[0]
    scan = Image.new("L", (1000, 1400), 245)
    draw = ImageDraw.Draw(scan)
    for x0, y0, x1, y1 in (PHOTO, MAP):
        draw.rectangle((x0 * 1000, y0 * 1400, x1 * 1000, y1 * 1400), fill=90)
    scan.save(store.scan(page), format="JPEG")
    store.save_text(PageText(page, [
        row("a", "השורה הראשונה של העמוד נמשכת כאן .", .1), row("b", "מילים שנקראו מתוך התמונה", .4, (.3, .6), mark="strong"),
        row("c", "השורה האחרונה של העמוד נגמרת כאן .", .9)]))
    session = Session(store, Settings(), parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: [])))
    api = Api(Settings())
    api._session = session
    try:
        yield session, api, page
    finally:
        session.close()


def boxes(view):
    return [(own["kind"], tuple(round(v, 2) for v in own["box"])) for own in view["text"]["pictures"]]


def places(store):
    blocks = pages_of(store)[0][0]
    return [(round(block.x[0], 1), round(block.y, 1)) if block.kind == "figure" else block.text.split()[1] for block in blocks]


def test_draw_move_take_away_undo_and_redo(opened):
    session, api, page = opened
    view = api.call("edit", page, {"do": "picture", "box": [.1, .2, .5, .4]})
    ident = view["text"]["pictures"][0]["id"]
    view = api.call("edit", page, {"do": "picture", "picture": ident, "box": [.2, .2, .6, .4]})
    assert boxes(view) == [("picture", (.2, .2, .6, .4))]
    view = api.call("edit", page, {"do": "no_picture", "picture": ident})
    assert boxes(view) == [("none", (.2, .2, .6, .4))]
    assert boxes(api.call("edit", page, {"do": "undo"})) == [("picture", (.2, .2, .6, .4))]
    assert boxes(api.call("edit", page, {"do": "undo"})) == [("picture", (.1, .2, .5, .4))]
    assert boxes(api.call("edit", page, {"do": "undo"})) == []
    assert boxes(api.call("edit", page, {"do": "redo"})) == [("picture", (.1, .2, .5, .4))]
    assert session.store.text(page).pictures == [Picture(ident, (.1, .2, .5, .4))]  # and it is there when the book is opened again


@pytest.mark.parametrize("change", [{"box": None}, {"box": [0, 0, 1]}, {"box": [.5, .5, .4, .9]}, {"box": [0, 0, "1", 1]},
                                    {"box": [0, 0, float("nan"), 1]}, {"box": [.1, .1, .105, .9]}, {}])
def test_no_box_is_no_change(opened, change):
    session, api, page = opened
    assert api.call("edit", page, {"do": "picture", **change}) == {"error": "bad_change"}
    assert api.call("edit", page, {"do": "picture", "picture": "p1", "box": [0, 0, 1, 1]}) == {"error": "no_such_place"}
    assert session.store.text(page).revision == 1


def test_a_page_that_is_not_read_yet_waits(opened):
    session, api, _ = opened
    assert api.call("edit", session.store.book().pages[1], {"do": "picture", "box": [.1, .1, .5, .5]}) == {"error": "not_read_yet"}


def test_a_box_by_hand_goes_before_the_one_that_was_found(opened):
    session, api, page = opened
    assert places(session.store) == ["הראשונה", "שנקראו", (.2, .3), (.3, .6)]  # "האחרונה" goes on from the row read in the photo
    assert [[round(v, 1) for v in found["box"]] for found in api.call("found_pictures", page)] == [[.2, .3, .7, .5], [.3, .6, .8, .8]]
    # A little larger than the one that was found: one picture, not two.
    api.call("edit", page, {"do": "picture", "box": [.1, .25, .75, .55]})
    assert places(session.store) == ["הראשונה", (.1, .2), (.3, .6), "האחרונה"]
    assert len(api.call("found_pictures", page)) == 1
    # Not a picture; and a box that was found, moved to another place.
    api.call("edit", page, {"do": "no_picture", "box": list(MAP)})
    assert places(session.store) == ["הראשונה", (.1, .2), "האחרונה"] and not api.call("found_pictures", page)
    api.call("edit", page, {"do": "undo"})
    view = api.call("edit", page, {"do": "picture", "box": [.1, .82, .3, .88], "instead": list(MAP)})
    assert [kind for kind, _ in boxes(view)] == ["picture", "none", "picture"]
    assert places(session.store) == ["הראשונה", (.1, .2), (.1, .8), "האחרונה"]


def test_rows_inside_a_picture_are_kept_but_not_exported_or_asked_about(opened, tmp_path):
    session, api, page = opened
    before = api.call("page_view", page)
    assert len(before["review_groups"]["strong"]) == 4 and before["in_picture"] == []
    view = api.call("edit", page, {"do": "picture", "box": list(PHOTO)})
    assert view["in_picture"] == ["b"] and len(view["text"]["lines"]) == 3
    assert view["review_groups"]["strong"] == [] and view["review"]["places"] == [] and view["stats"]["left"] == 0
    for preset in ("", READY, BEN_YEHUDA):
        options = {"preset": preset} if preset else {}
        export_text(session.store, tmp_path / "out.txt", **options)
        export_docx(session.store, tmp_path / "out.docx", **options)
        with ZipFile(tmp_path / "out.docx") as file:
            word = file.read("word/document.xml").decode("utf-8")
        for text in ((tmp_path / "out.txt").read_text("utf-8"), word):
            assert "הראשונה" in text and "שנקראו" not in text, preset
    api.call("edit", page, {"do": "undo"})
    export_text(session.store, tmp_path / "out.txt")
    assert "שנקראו" in (tmp_path / "out.txt").read_text("utf-8")


def test_an_unread_row_inside_a_picture_does_not_hold_the_page():
    unread = TextLine("u", [Token("t", "", why="unread_line", mark="strong")], box=(.3, .4, .6, .42))
    text = PageText("p1", [unread, row("a", "שורה", .1)])
    with pytest.raises(PartError):
        editing.read_page(text)
    done = editing.read_page(editing.apply(text, {"do": "picture", "box": list(PHOTO)}))
    assert done.lines[1].tokens[0].by == "user" and done.lines[0].tokens[0].by == "draft"  # nobody checked that one


def test_the_boxes_stay_when_the_page_is_read_again():
    current = PageText("p1", [row("a", "שורה אחת", .1)], pictures=[Picture("p", PHOTO)])
    for shaped in (False, True):
        current.shaped = shaped
        assert merge_current(PageText("p1", [row("x", "שורה אחרת", .1)]), current).pictures == current.pictures
    assert load(PageText, json.loads(json.dumps(dump(current)))).pictures == current.pictures


def test_what_was_found_is_told_apart_from_an_unread_table(tmp_path):
    scan = Image.new("L", (1000, 1400), 245)
    draw = ImageDraw.Draw(scan)
    for y in (500, 560, 620, 680):
        draw.line((100, y, 900, y), fill=20, width=3)
    for x in (100, 300, 600, 900):
        draw.line((x, 500, x, 680), fill=20, width=3)
    scan.save(tmp_path / "scan.jpg")
    text = PageText("p1", [row("a", "שורה אחת של טקסט", .1)])
    assert [found["table"] for found in found_on(tmp_path / "scan.jpg", text)] == [True]
    pictures.unmark(text, "p", (.1, .35, .9, .49))
    assert found_on(tmp_path / "scan.jpg", text) == []


def test_the_window_has_the_layer_and_its_words():
    page = page_html()
    for ident in ("mark-pictures", "picture-bar", "add-picture", "pictures-ready", "picture-layer"):
        assert f'id="{ident}"' in page
    words = json.loads((UI / "strings.json").read_text("utf-8"))
    script = (UI / "pictures.js").read_text("utf-8")
    for name in ("pictureMarked", "pictureFound", "tableFound", "notPicture", "pictureKeys", "pictureRemoved"):
        assert name in script and all(words[language][name] for language in ("he", "en"))


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_a_box_stays_on_the_page_when_it_is_moved_or_sized():
    script = (UI / "pictures.js").read_text("utf-8")
    moved = script[script.index("function movedPicture"):script.index("function startPictures")]
    test = moved + """
const near = (a, b) => { if (a.some((v, i) => Math.abs(v - b[i]) > 1e-9)) throw Error(`${a} is not ${b}`); };
near(movedPicture([.1, .1, .3, .4], .2, .1, "move"), [.3, .2, .5, .5]);
near(movedPicture([.1, .1, .3, .4], -1, 1, "move"), [0, .7, .2, 1]);
near(movedPicture([.1, .1, .3, .4], -.05, .1, "top-left"), [.05, .2, .3, .4]);
near(movedPicture([.1, .1, .3, .4], 2, 2, "bottom-right"), [.1, .1, 1, 1]);
near(movedPicture([.1, .1, .3, .4], 1, 1, "top-left"), [.28, .38, .3, .4]);
"""
    result = subprocess.run([shutil.which("node"), "-"], input=test, text=True, encoding="utf-8", capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
