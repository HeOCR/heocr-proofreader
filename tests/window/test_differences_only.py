"""A typed file is checked by a list of its differences from what was read: the list's own script, on invented words."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from support import open_madeup
from test_typed_word import review
from typed_fixture import typed_file

UI = Path(__file__).parents[2] / "src/heocr_proofreader/window/ui"
SCRIPT = (UI / "differences.js").read_text(encoding="utf-8")
PAGE = (UI / "proofreader.js").read_text(encoding="utf-8")
STRINGS = json.loads((UI / "strings.json").read_text(encoding="utf-8"))


def function(name, source=PAGE):
    return re.search(rf"^(?:async )?function {name}\(.*?^}}\n", source, re.S | re.M)[0]


def run(view, body, **state):
    shared = {"book": {"review": {"state": "laid"}, "pages": []}, "page": "p1", "view": view, "selected": None, **state}
    script = "\n".join([
        'const assert = require("node:assert/strict");', f"const state = {json.dumps(shared)};",
        "const lines = () => state.view.text.lines;", 'const segments = new Intl.Segmenter("he", {granularity: "grapheme"});',
        *(function(name) for name in ("isUnread", "settledEmpty", "differenceFlags")), SCRIPT, f"(async () => {{ {body} }})().catch(error => {{ console.error(error); process.exit(1); }});"])
    result = subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


def word(ident, text, typed=None, read=None, **more):
    choices = [] if typed is None else [{"text": typed, "readers": ["transcript"]}]
    if read is not None:
        choices.append({"text": read, "readers": ["heocr"]})
    return {"id": ident, "text": text, "mark": "", "choices": choices, **more}


VIEW = {"compared": True, "page": {"id": "p1", "state": "open"}, "in_picture": [], "review": {"places": [
    {"token": t, "kind": "strong", "line": "l1"} for t in ("letter", "word", "extra", "missing")]}, "text": {"lines": [{"id": "l1", "tokens": [
        word("same", "ים", "ים"), word("letter", "ספינח", "ספינח", "ספינה", mark="strong", why="transcription"),
        word("word", "הר", "הר", "גשר", mark="strong", why="transcription"),
        word("extra", "מאוד", "מאוד", "", mark="strong", why="transcription_extra"),
        word("missing", "", "", "עוד", mark="strong", why="transcription_missing"),
        word("kept", "דג", "דג", "דק", by="user", settled_by="word"),
        word("fixed", "נמל", "נחל", "נמל", by="user", settled_by="word"),
        word("wrote", "חוף", "חול", "חוט", by="user", settled_by="word"),
        word("repeated", "אור", "אור", "עור", review_source="p2"),
        word("page", "לב", "לב", "לך", by="user", settled_by="page"),
        word("hidden", "קול", "קול", "קל")]}]}}


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_the_list_has_what_is_open_and_what_a_person_answered():
    run(VIEW, """
      const found = differences();
      assert.deepEqual(found.map(d => d.token.id), ["letter", "word", "extra", "missing", "kept", "fixed", "wrote", "repeated"]);
      assert.deepEqual(found.map(differenceAnswer), ["", "", "", "", "typed", "read", "other", "typed"]);
      assert.deepEqual(found.slice(0, 4).map(differenceKind), ["diffLetter", "diffWord", "diffNotRead", "diffNotTyped"]);
      state.view.in_picture = ["l1"];
      assert.deepEqual(differences(), []);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_only_a_compared_page_of_a_typed_file_is_shown_so():
    run(VIEW, """
      assert.equal(differencesShown(), true);
      state.fullText = true; assert.equal(differencesShown(), false); assert.equal(comparedPage(), true); state.fullText = false;
      state.view.compared = false; assert.equal(differencesShown(), false); state.view.compared = true;  // the image was not read
      state.book.review = null; assert.equal(differencesShown(), false);  // a book of scans, as ever
      state.book.review = {state: "laid"};
      const page = {state: "ready", strong: 0, soft: 0, compared: true};
      assert.equal(comparedOnly(page), true);
      for (const other of [{state: "done"}, {strong: 1}, {soft: 1}, {compared: false}]) assert.equal(comparedOnly({...page, ...other}), false);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_next_goes_to_the_pages_that_have_differences_and_then_to_the_export():
    run({**VIEW, "review": {"places": []}}, """
      const went = [];
      globalThis.showPage = async (page, token) => { went.push([page, token]); };
      globalThis.showExport = async () => { went.push("export"); };
      globalThis.drawStrip = globalThis.drawPrimary = () => {};
      globalThis.status = key => { went.push(key); };
      const answers = {p3: {page: "p4", token: "t"}, p1: {page: "p1", token: "u"}};
      globalThis.call = async (name, page) => name === "next_place" ? answers[page] ?? null : {pages: []};
      const pages = ["p1", "p2", "p3", "p4"].map(id => ({id, strong: 0, soft: 0}));
      state.book.pages = pages; state.page = "p2";
      await nextDifference();
      pages[3].strong = 1;
      await nextDifference();          // a later page first
      delete answers.p3;
      await nextDifference();          // then an earlier one
      delete answers.p1;
      await nextDifference();          // the count was old: an answer settled it from another page
      assert.deepEqual(went, ["export", ["p4", "t"], ["p1", "u"], "diffAllDone"]);
    """)


def test_every_text_of_the_list_is_there():
    used = set(re.findall(r'"(diff[A-Z]\w*|comparedOnly|dismissUnread)"', SCRIPT))
    assert len(used) > 20
    for lang in ("he", "en"):
        assert used <= set(STRINGS[lang])


def test_a_page_says_that_it_was_compared_only_when_its_image_was_read(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        assert not any(page.get("compared") for page in session.book_view()["pages"])
        review(session, typed_file())
        assert all(page["compared"] for page in session.book_view()["pages"])
        view = session.page_view("p0001r", True)
        assert view["compared"]
        text = session.store.text("p0001r")
        text.readings = []
        assert not session._page_view(session.store.page("p0001r"), text, True)["compared"]
    finally:
        session.close()
