"""Continue in reading order from a selected search result. Navigation cannot edit a book."""

import shutil
import subprocess
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import UI, Api


def test_next_match_survives_a_correction_and_crosses_result_batches(tmp_path):
    api = Api(Settings(), position_file=tmp_path / "positions.json")
    api._session = Mock()
    api._page_ids = tuple(f"p{i}" for i in range(60))
    page_words = {"p49": ["גן", "גן"], "p50": ["גַּן־ירוק"], "p51": ["עמד", "כאן"]}

    def view(page):
        words = page_words.get(page, ["גן"])
        return {"text": {"lines": [{"tokens": [{"id": str(i), "text": word} for i, word in enumerate(words)]}]}}

    api._session.search_view.side_effect = view
    api._session.searching = nullcontext

    def following(page, token="0", scope=None, query="גן"):
        return api.search(query, scope, True, after=[page, token])

    first = api.search("גן", whole_words=True)
    assert len(first["matches"]) == 50
    assert first["matches"][-1]["page"] == "p49"
    assert following("p49") == {"page": "p49", "token": "1"}
    page_words["p49"][1] = "שביל"
    api._event(api._generation, "page", {"page": "p49"})
    assert following("p49", "1", "p49") == {}
    assert following("p49", "1") == {"page": "p50", "token": "0"}
    assert following("p50", query="עמד כאן") == {"page": "p51", "token": "0"}
    assert following("p59") == {}
    assert following("p3", "gone") == {"error": "no_such_place"}
    assert following("missing") == {"error": "no_such_place"}
    assert api.search("גן", whole_words=True, after=["p3"]) == {"error": "bad_change"}
    assert api.search("גן", whole_words=True, after="xy") == {"error": "bad_change"}
    api._session.edit.assert_not_called()


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's keyboard action")
def test_next_match_checks_the_editor_before_and_after_search():
    source = (UI / "proofreader.js").read_text(encoding="utf-8")
    functions = source[source.index("let lastMatch ="):source.index("let currentFind =")]
    script = r"""
const assert = require("node:assert/strict");
const state = {}, menu = {}, $ = () => menu, act = work => work();
let dirty = true, result, opened, notice;
const keepUnsavedEdit = () => dirty;
const request = (...args) => {
  assert.deepEqual(args, ["search", "גן", null, true, 0, ["p1", "a"]]);
  return new Promise(resolve => { result = resolve; });
};
const showPage = (...args) => { opened = args; };
const status = key => { notice = key; };
(async () => {
  const start = {query: "גן", scope: null, page: "p1", token: "a"};
  rememberMatch(start);
  await nextMatch();
  assert.equal(result, undefined);
  dirty = false;
  let finish;
  state.correction = new Promise(resolve => { finish = resolve; });
  const waiting = nextMatch();
  assert.equal(result, undefined);
  finish();
  await state.correction;
  state.correction = null;
  dirty = true;
  result({page: "p2", token: "b"});
  await waiting;
  assert.equal(opened, undefined);
  assert.equal(lastMatch, start);
  dirty = false;
  const advance = nextMatch();
  result({page: "p2", token: "b"});
  await advance;
  assert.deepEqual(opened, ["p2", "b", false]);
  assert.equal(lastMatch.token, "b");
  rememberMatch(start);
  const end = nextMatch();
  result({});
  await end;
  assert.equal(notice, "noMoreMatches");
  assert.equal(menu.hidden, true);
  assert.equal(lastMatch, null);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([shutil.which("node"), "-"], input=functions + script, text=True, encoding="utf-8",
                   check=True, timeout=10)
