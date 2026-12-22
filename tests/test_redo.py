"""Redo puts back what undo took back, until the page changes in another way."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from heocr_proofreader.intake import create_book
from heocr_proofreader.model import PageText, TextLine, Token
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import SCANS, parts

SOURCE = (Path(__file__).parents[1] / "src/heocr_proofreader/window/ui/proofreader.js").read_text(encoding="utf-8")


@pytest.fixture
def opened(tmp_path):
    store = create_book(SCANS, tmp_path, "ספר לדוגמה")
    page = store.book().pages[0]
    store.save_text(PageText(page, [TextLine(f"line-{i}", [Token(f"word-{i}", "סירה")]) for i in range(4)]))
    settings = Settings()
    session = Session(store, settings, parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: [])))
    api = Api(settings)
    api._session = session
    try:
        yield session, api, page
    finally:
        session.close()


def first_words(view) -> list[str]:
    return [line["tokens"][0]["text"] for line in view["text"]["lines"]]


def test_undo_then_redo_puts_each_change_back_in_order(opened):
    session, _, page = opened
    session.edit(page, {"do": "type", "token": "word-0", "text": "אחת"})
    session.edit(page, {"do": "type", "token": "word-1", "text": "שתיים"})
    assert session.page_view(page)["redo"] is False
    session.edit(page, {"do": "undo"})
    view = session.edit(page, {"do": "undo"})
    assert first_words(view) == ["סירה"] * 4 and view["undo"] is False and view["redo"] is True
    view = session.edit(page, {"do": "redo"})
    assert first_words(view)[:2] == ["אחת", "סירה"] and view["undo"] and view["redo"]
    view = session.edit(page, {"do": "redo"})
    assert first_words(view)[:2] == ["אחת", "שתיים"] and view["redo"] is False
    assert session.edit(page, {"do": "redo"}) == session.page_view(page)  # nothing left: no change
    view = session.edit(page, {"do": "undo"})
    assert first_words(view)[:2] == ["אחת", "סירה"]  # a redo is undone like any change
    log = (session.store.page_folder(page) / "log.jsonl").read_text("utf-8").splitlines()
    assert [json.loads(row)["do"] for row in log] == ["type", "type", "undo", "undo", "redo", "redo", "undo"]


def test_a_new_change_ends_what_redo_can_put_back(opened):
    session, _, page = opened
    session.edit(page, {"do": "type", "token": "word-0", "text": "אחת"})
    session.edit(page, {"do": "undo"})
    view = session.edit(page, {"do": "type", "token": "word-2", "text": "שלוש"})
    assert view["redo"] is False
    assert first_words(session.edit(page, {"do": "redo"})) == ["סירה", "סירה", "שלוש", "סירה"]


def test_a_change_from_another_window_ends_redo(opened, tmp_path):
    session, _, page = opened
    session.edit(page, {"do": "type", "token": "word-0", "text": "אחת"})
    session.edit(page, {"do": "undo"})
    other = Session(session.store, Settings(), parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: [])))
    try:
        other.edit(page, {"do": "type", "token": "word-3", "text": "ארבע"})
    finally:
        other.close()
    with pytest.raises(PartError, match="undo_changed"):
        session.edit(page, {"do": "redo"})
    assert session.page_view(page)["redo"] is False
    assert first_words(session.page_view(page))[3] == "ארבע"


def test_visits_between_undo_and_redo_keep_redo(opened):
    session, _, page = opened
    session.edit(page, {"do": "type", "token": "word-0", "text": "אחת"})
    view = session.edit(page, {"do": "undo"})
    session.looked(page, ["word-2"], view["text"]["revision"])
    view = session.edit(page, {"do": "redo"})
    assert first_words(view)[0] == "אחת"
    assert next(t for t in session.store.text(page).tokens() if t.id == "word-2").looked


def test_the_window_redoes_a_group_as_one_step(opened):
    _, api, page = opened
    ids = [f"line-{i}" for i in range(3)]
    api.call("edit", page, {"do": "kind", "lines": ids, "kind": "verse"})
    undone = api.call("edit", page, {"do": "undo"})
    assert [line["kind"] for line in undone["text"]["lines"][:3]] == ["text"] * 3 and undone["redo"]
    redone = api.call("edit", page, {"do": "redo"})
    assert [line["kind"] for line in redone["text"]["lines"][:3]] == ["verse"] * 3 and not redone["redo"]
    again = api.call("edit", page, {"do": "undo"})  # the redone group is one undo step again
    assert [line["kind"] for line in again["text"]["lines"][:3]] == ["text"] * 3
    api.call("edit", page, {"do": "type", "token": "word-3", "text": "חדש"})
    assert api.call("page_view", page)["redo"] is False and api._redo_groups.get(page) is None


def test_redo_button_and_help_are_in_the_window():
    html = (Path(__file__).parents[1] / "src/heocr_proofreader/window/ui/index.html").read_text(encoding="utf-8")
    strings = json.loads((Path(__file__).parents[1] / "src/heocr_proofreader/window/ui/strings.json").read_text(encoding="utf-8"))
    assert 'id="redo"' in html and '$("redo").disabled = !view.redo' in SOURCE
    assert all("redo" in strings[lang] and "helpRedo" in strings[lang] for lang in ("he", "en"))
    keyboard = SOURCE[SOURCE.index("function keyboard(event)"):SOURCE.index("const bookMenu")]
    assert keyboard.index("isRedo(event)") < keyboard.index('changeText({do: "undo"})')  # Ctrl+Shift+Z is not undo


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the key rule")
def test_redo_keys_with_any_layout():
    rule = (SOURCE[SOURCE.index("function shortcut("):SOURCE.index("function zoom(")]
            + SOURCE[SOURCE.index("function isRedo("):SOURCE.index("function keyboard(")])
    cases = [
        ({"ctrlKey": True, "key": "y", "code": "KeyY"}, True),
        ({"ctrlKey": True, "key": "ט", "code": "KeyY"}, True),      # Hebrew layout
        ({"metaKey": True, "shiftKey": True, "key": "Z", "code": "KeyZ"}, True),
        ({"metaKey": True, "shiftKey": True, "key": "ז", "code": "KeyZ"}, True),
        ({"ctrlKey": True, "key": "z", "code": "KeyZ"}, False),     # undo
        ({"ctrlKey": True, "altKey": True, "key": "y", "code": "KeyY"}, False),
        ({"key": "y", "code": "KeyY"}, False),
    ]
    script = rule + f"""
const cases = {json.dumps(cases, ensure_ascii=False)};
const wrong = cases.filter(([event, want]) => isRedo({{ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...event}}) !== want);
if (wrong.length) {{ console.error(JSON.stringify(wrong)); process.exitCode = 1; }}
"""
    subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", check=True, timeout=10)
