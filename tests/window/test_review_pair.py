"""The two-file route keeps native paths inside the window and never treats a comparison as reading a page."""

import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from heocr_proofreader.settings import Settings
from heocr_proofreader.window import UI, Api, page_html
from typed_fixture import typed_file


def test_choose_in_either_order_replace_cancel_and_compare_once(tmp_path, monkeypatch):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "home"))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10)))
    scan = tmp_path / "טיול.pdf"
    word = tmp_path / "הקלדה.DOCX"
    word.write_bytes(typed_file())
    answers = iter([str(word), ("first.pdf",), (str(scan),), None, "wrong.txt"])
    api = Api(Settings(library=str(tmp_path / "books")))
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **kwargs: next(answers))
    opened = []
    monkeypatch.setattr(api, "_add_book", lambda files, pending: opened.append((files, pending)) or {"added": "book"})
    assert api.new_review("pick-typed") == {"name": word.name}
    assert api.new_review("pair") == {"error": "bad_change"}
    assert api.new_review("pick-scan") == {"name": "first.pdf"}
    assert api.new_review("pick-scan") == {"name": scan.name}
    assert api.new_review("pick-scan") is None
    assert api.new_review("pick-typed") == {"error": "unreadable"}
    assert api.new_review(str(scan)) == {"error": "bad_change"}
    assert not opened
    assert api.new_review("pair") == {"added": "book"}
    assert opened == [([scan], {"data": word.read_bytes()})]
    assert api.new_review("pair") == {"error": "bad_change"}


def test_scan_alone_and_both_pickers_are_outside_more_options():
    panel = page_html().split('id="open-panel"', 1)[1].split('<details id="more-open"', 1)[0]
    for name in ("welcome-open", "pair-typed", "pair-scan", "pair-compare"):
        assert f'id="{name}"' in panel
    for slot in ("scan", "typed"):
        assert f'<bdi id="{slot}-name" dir="auto"' in panel


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_open_differences_skipped_unknown_and_signed_off_are_independent():
    script = (UI / "proofreader.js").read_text(encoding="utf-8")
    counts = re.search(r"^function comparisonCounts\(.*?^}\n", script, re.S | re.M)[0]
    subprocess.run(["node", "-"], input=counts + """
const assert = require("node:assert/strict");
const checked = {compared:true, strong:0, soft:0, state:"ready"};
assert.deepEqual(comparisonCounts([checked, checked]), {left:0, skipped:0, done:0, pending:false});
assert.deepEqual(comparisonCounts([{...checked, state:"done"}, {...checked, soft:2, strong:1},
  {compared:false, strong:4}, {counted:false}]), {left:3, skipped:1, done:1, pending:true});
""", check=True, text=True, timeout=20)
