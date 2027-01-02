import shutil
import subprocess

import pytest

from heocr_proofreader.window import UI
from support import PAGES, open_madeup


@pytest.mark.skipif(not shutil.which("node"), reason="Node is needed to run the browser’s status selector")
def test_page_shows_one_actionable_reading_status():
    selector = (UI / "reader-notice.js").read_text(encoding="utf-8")
    script = """
const assert = require("node:assert/strict");
const reader = {id: "gemini", family: "gemini", paid: true};
const book = {readers: [reader], families: ["gemini"]};
const view = {page: {state: "open"}, text: {}, busy: [], readings: []};
assert.deepEqual(readerNotice(book, {...view, busy: ["gemini"]}), {key:"noticeReading", reader:"gemini"});
assert.deepEqual(readerNotice(book, view, new Set(["gemini"])), {key:"noticeCap", reader:"gemini"});
assert.deepEqual(readerNotice(book, {...view, readings: [{status:"failed", reason:"slow", reader:"gemini"}]}),
  {key:"noticeSlow", reader:"gemini"});
assert.deepEqual(readerNotice(book, {...view, readings: [{status:"failed", reason:"output_limit", reader:"gemini"}]}),
  {key:"noticeOutputLimit", reader:"gemini"});
assert.deepEqual(readerNotice({...book, readers:[{...reader, ready:"no_key"}]}, view),
  {key:"noticeKey", reader:"gemini"});
const disabled = {...book, families:[]};
assert.equal(readerNotice(disabled, view), null);
assert.equal(readerNotice(disabled, {...view, busy: ["gemini"]}), null);
assert.equal(readerNotice(disabled, {...view, readings: [{status:"failed", reason:"slow", reader:"gemini"}]}), null);
assert.equal(readerNotice(book, {...view, page:{state:"done"}}, new Set(["gemini"])), null);
"""
    subprocess.run([shutil.which("node"), "-"], input=selector + script, text=True, check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="Node is needed to run the browser’s status selector")
def test_a_wide_scan_that_was_kept_whole_may_be_two_pages():
    script = """
const assert = require("node:assert/strict");
const page = {side: "whole", width: 2900, height: 2260, state: "ready"};
assert.equal(mayBeTwoPages(page), true);
assert.equal(mayBeTwoPages({...page, width: 1600}), false);
assert.equal(mayBeTwoPages({...page, side: "right"}), false);
assert.equal(mayBeTwoPages({...page, one_page: true}), false);
assert.equal(mayBeTwoPages({...page, width: 0, height: 0}), false);
for (const state of ["open", "done"]) assert.equal(mayBeTwoPages({...page, state}), false);
const said = ids => ids.map(id => ({id, one_page: true}));
assert.equal(onePageAnswers([...said(["a", "b"]), {id: "c", one_page: false}, {id: "d"}], {id: "c"}), 2);
assert.equal(onePageAnswers(said(["a", "b", "c"]), {id: "c"}), 2);  // its own answer does not count
assert.ok(onePageAnswers(said(["a", "b", "c"]), {id: "d"}) >= ONE_PAGE_ANSWERS);
"""
    subprocess.run([shutil.which("node"), "-"], input=(UI / "reader-notice.js").read_text(encoding="utf-8") + script, text=True, check=True)


def test_one_page_is_remembered_and_keeps_its_reading(tmp_path):
    session = open_madeup(tmp_path, services=False, local=False)
    try:
        page = PAGES[2]
        before = session.store.page(page)
        assert before.one_page is False
        session.keep_whole(page)
        after = session.page_view(page)["page"]
        assert after["one_page"] is True and after["state"] == before.state and after["side"] == "whole"
        assert [p["one_page"] for p in session.book_view()["pages"]] == [False, False, True]
        cut = session.set_split(1, 0.5)
        assert not any(session.store.page(p).one_page for p in cut)
    finally:
        session.close()
