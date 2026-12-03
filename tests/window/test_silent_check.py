import json
import threading
from types import SimpleNamespace

import pytest

from heocr_proofreader.window import check


@pytest.mark.parametrize(("shown", "code"), [("פתיחת ספר", 0), ("", 1)])
def test_the_silent_check_says_whether_the_page_works(tmp_path, monkeypatch, shown, code):
    ended, loaded = threading.Event(), threading.Event()
    codes = []
    loaded.set()
    monkeypatch.setattr(check, "SECONDS", .6)
    monkeypatch.setattr(check.os, "_exit", lambda value: (codes.append(value), ended.set()))
    check.watch(SimpleNamespace(events=SimpleNamespace(loaded=loaded), evaluate_js=lambda code: json.dumps({"open": shown})), tmp_path / "w.json")
    assert ended.wait(5) and codes == [code]
    assert json.loads((tmp_path / "w.json").read_text("utf-8"))["ok"] is (code == 0)


def test_the_app_behind_never_comes_to_the_front():
    asked = []
    app = SimpleNamespace(isRunning=lambda: True, activateIgnoringOtherApps_=asked.append)
    quiet = check._Quiet(app)
    quiet.activateIgnoringOtherApps_(True)
    assert quiet.isRunning() and asked == []
