"""The help topics name only buttons that are there, in both languages, and a scan of two pages says so before the work starts."""
import json
import re
import shutil
import subprocess

import pytest

from heocr_proofreader.window import UI
from support import PAGES, open_madeup

TOPICS = json.loads((UI / "help.json").read_text(encoding="utf-8"))
STRINGS = json.loads((UI / "strings.json").read_text(encoding="utf-8"))
HTML = (UI / "index.html").read_text(encoding="utf-8")
SCRIPT = (UI / "proofreader.js").read_text(encoding="utf-8")


def named(topic, language):
    return set(re.findall(r"\{(\w+)\}", json.dumps(topic[language])))


@pytest.mark.parametrize("topic", TOPICS, ids=lambda topic: topic["id"])
def test_a_topic_is_short_and_names_buttons_that_exist(topic):
    for language in ("he", "en"):
        text = topic[language]
        assert text["title"].strip() and text["lead"].strip() and text["find"].strip()
        assert 2 <= len(text["steps"]) <= 5
        for key in named(topic, language):
            assert key in STRINGS[language]
            assert re.search(rf'<(button|summary|option|label)\b[^>]*data-(t|title)="{key}"|<(button|summary|label)\b[^\n]*<span data-t="{key}"', HTML) or f'"{key}"' in SCRIPT, key
    assert named(topic, "he") == named(topic, "en")


def test_a_link_to_the_help_opens_a_topic_that_exists():
    ids = [topic["id"] for topic in TOPICS]
    assert len(ids) == len(set(ids))
    links = re.findall(r'data-help="([\w-]+)"', HTML)
    assert links and set(links) <= set(ids)


@pytest.mark.skipif(not shutil.which("node"), reason="Node is needed to run the help search")
def test_help_is_found_by_its_words_and_by_the_button_names():
    source = (UI / "help.js").read_text(encoding="utf-8")
    source = source[:source.index("function drawHelp")]
    script = f"""
const assert = require("node:assert/strict");
const strings = {json.dumps(STRINGS)}, topic = {json.dumps(TOPICS[0])};
let language = "he";
const t = key => strings[language][key];
assert.ok(!/[{{}}]/.test(helpText(topic.he.steps.join(" "))));
for (const typed of ["", "כפולה", "לחתוך  סריקה", "קו", strings.he.applyCut]) assert.ok(helpMatches(topic, "he", typed), typed);
assert.ok(!helpMatches(topic, "he", "הערת שוליים"));
language = "en";
for (const typed of ["SPREAD", "two pages", strings.en.keepWhole]) assert.ok(helpMatches(topic, "en", typed), typed);
assert.ok(!helpMatches(topic, "en", "footnote"));
"""
    subprocess.run([shutil.which("node"), "-"], input=source + script, text=True, check=True)


def test_one_page_is_remembered_and_keeps_its_reading(tmp_path):
    session = open_madeup(tmp_path, services=False, local=False)
    try:
        page = PAGES[2]
        before = session.store.page(page)
        assert before.one_page is False
        session.keep_whole(page)
        after = session.page_view(page)["page"]
        assert after["one_page"] is True and after["state"] == before.state and after["side"] == "whole"
    finally:
        session.close()
