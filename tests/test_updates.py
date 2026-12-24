"""The check for a newer version: only on yes, at most once a day, newest published release only."""

import json
import re
import shutil
import subprocess
from datetime import datetime

import pytest

from heocr_proofreader import updates
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api, UI


def releases(*tags, draft=False):
    return [{"tag_name": tag, "draft": draft} for tag in tags]


def test_versions_order_betas_before_the_release():
    keys = [updates.version_key(v) for v in ("0.1.0-beta.9", "v0.1.0-beta.10", "0.1.0-rc.1", "0.1.0", "0.2.0-alpha.1")]
    assert keys == sorted(keys)
    assert updates.version_key("latest") is None and updates.version_key(None) is None


def test_newest_is_the_highest_published_release_after_this_one():
    found = updates.newest(releases("v0.1.0-beta.8", "v0.1.0-beta.11", "v0.1.0-beta.10", "nightly"), "0.1.0-beta.9")
    assert found == {"version": "0.1.0-beta.11", "url": updates.DOWNLOAD_PAGE}
    assert updates.newest(releases("v0.1.0-beta.12", draft=True), "0.1.0-beta.9") is None
    assert updates.newest(releases("v0.1.0-beta.9"), "0.1.0-beta.9") is None
    assert updates.newest({"message": "rate limited"}, "0.1.0-beta.9") is None


def test_github_is_asked_at_most_once_a_day(tmp_path):
    state, clock, asked = tmp_path / "check.json", [1000.0], []

    def get():
        asked.append(1)
        return releases("v0.1.0-beta.10")

    found = updates.check(state, "0.1.0-beta.9", now=lambda: clock[0], get=get)
    assert found["version"] == "0.1.0-beta.10" and len(asked) == 1
    clock[0] += 3600
    assert updates.check(state, "0.1.0-beta.9", now=lambda: clock[0], get=get) == found and len(asked) == 1
    assert updates.check(state, "0.1.0-beta.10", now=lambda: clock[0], get=get) is None  # installed meanwhile
    clock[0] += updates.DAY
    updates.check(state, "0.1.0-beta.9", now=lambda: clock[0], get=get)
    assert len(asked) == 2 and json.loads(state.read_text())["checked"] == clock[0]


def test_a_version_that_came_out_in_the_evening_is_told_of_the_next_morning(tmp_path):
    """The day is a day of the calendar, not the 24 hours since the last question."""
    state, out = tmp_path / "check.json", releases("v0.1.0-beta.9")

    def opened(*when):
        return updates.check(state, "0.1.0-beta.9", now=datetime(2030, 5, *when).timestamp, get=lambda: out)

    assert opened(6, 20, 0) is None
    out += releases("v0.1.0-beta.10")  # an hour later
    assert opened(6, 23, 30) is None  # asked already today
    assert opened(7, 9, 50)["version"] == "0.1.0-beta.10"


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_a_closed_notice_stays_closed_until_the_next_version():
    code = (UI / "proofreader.js").read_text("utf-8")
    check = re.search(r"function checkForUpdate\(\) \{.*?\n\}\n", code, re.S)[0]
    close = re.search(r'\$\("update-dismiss"\)\.onclick = .*\n', code)[0]
    script = """
const nodes = {}, $ = id => nodes[id] ??= {hidden: true}, state = {updates: "yes"}, t = (key, found) => found.version;
let out = null;
const request = async () => out;
""" + check + close + """
const seen = [];
const look = async version => { out = version && {version}; checkForUpdate(); await new Promise(setImmediate); seen.push(!$("update-banner").hidden); };
(async () => {
  await look(null); await look("10");
  $("update-dismiss").onclick(); seen.push(!$("update-banner").hidden);
  await look("10"); await look("11");
  console.log(JSON.stringify(seen));
})();
"""
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert json.loads(done.stdout) == [False, True, False, False, True], done.stderr


def test_an_answer_kept_by_an_older_app_opens_the_download_page_too(tmp_path):
    state = tmp_path / "check.json"
    state.write_text(json.dumps({"checked": 1000.0, "found": {"version": "0.1.0-beta.10", "url": "https://github.com/HeOCR/heocr-proofreader/releases/tag/v0.1.0-beta.10"}}), "utf-8")
    found = updates.check(state, "0.1.0-beta.9", now=lambda: 1001.0, get=lambda: None)
    assert found == {"version": "0.1.0-beta.10", "url": "https://heocr.org/proofreader.html"}


def test_the_guide_opens_in_the_browser(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url, new=0: opened.append(url) or True)
    assert Api(Settings(), position_file=tmp_path / "where.json").open_updates("guide") is None
    assert opened == ["https://heocr.org/proofreader-guide.html"]


def test_no_answer_is_no_notice_and_is_asked_again(tmp_path):
    state = tmp_path / "check.json"
    assert updates.check(state, "0.1.0-beta.9", get=lambda: None) is None
    assert not state.exists()


def test_without_network_there_is_no_answer(monkeypatch):
    def refused(*args, **kwargs):
        raise OSError("refused")
    monkeypatch.setattr(updates.http.client, "HTTPSConnection", refused)
    assert updates.fetch() is None


def test_the_window_asks_only_after_yes(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "check", lambda *a, **k: {"version": "9.9.9", "url": updates.DOWNLOAD_PAGE})
    api = Api(Settings(), position_file=tmp_path / "where.json")
    assert api.preferences()["updates"] == "unasked" and api.new_version() is None
    assert api.preference("updates", "maybe") == {"error": "bad_change"}
    assert api.preference("updates", "yes")["updates"] == "yes"
    assert api.new_version()["version"] == "9.9.9"
    assert api.open_updates("anything") == {"error": "bad_change"}
    opened = []
    monkeypatch.setattr(updates, "EMAIL_SIGNUP", "")
    monkeypatch.setattr("webbrowser.open", lambda url, new=0: opened.append(url) or True)
    assert api.open_updates("release") is None and api.open_updates("email") is None
    assert opened == [updates.DOWNLOAD_PAGE, updates.DOWNLOAD_PAGE]
    assert api.preference("updates", "no")["updates"] == "no" and api.new_version() is None
