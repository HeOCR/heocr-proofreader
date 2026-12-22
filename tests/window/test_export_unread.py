"""A Word file has nothing of a page that was never read, so the export says which pages those are before it is saved."""

import shutil
import subprocess

import pytest

from heocr_proofreader.window import UI


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the window's script")
def test_the_pages_no_reader_has_read_are_named_within_the_chosen_range():
    script = """
const assert = require("node:assert/strict");
const page = (state, families = 0) => ({state, reader_family_count: families});
const book = [page("done", 1), page("new"), page("ready", 1), page("reading", 1), page("reading"), page("new"), page("new"), page("open", 1)];
assert.equal(unreadPages(book, 1, 8), "2, 5–7");
assert.equal(unreadPages(book, 3, 6), "5–6");
assert.equal(unreadPages(book, 3, 4), "");
assert.equal(unreadPages([page("done"), {...page("reading"), empty: true}, page("new")], 1, 3), "3");  // a blank page was read
"""
    subprocess.run([shutil.which("node"), "-"], input=(UI / "reader-notice.js").read_text(encoding="utf-8") + script, text=True,
                   encoding="utf-8", check=True)


def test_the_export_window_shows_them():
    page = (UI / "index.html").read_text(encoding="utf-8")
    script = (UI / "proofreader.js").read_text(encoding="utf-8")
    assert page.index('id="export-unread"') < page.index('id="save-export"')
    opened = script[script.index("async function showExport()"):]
    assert opened.index("drawUnread();") < opened.index('$("export-dialog").showModal();')
