"""The help topics name only buttons that are there, in both languages."""
import json
import re
import shutil
import subprocess

import pytest

from heocr_proofreader.window import UI

TOPICS = json.loads((UI / "help.json").read_text(encoding="utf-8"))
STRINGS = json.loads((UI / "strings.json").read_text(encoding="utf-8"))
HTML = (UI / "index.html").read_text(encoding="utf-8")
SCRIPT = "".join(path.read_text(encoding="utf-8") for path in sorted(UI.glob("*.js")))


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
            assert re.search(rf'<(button|summary|option|label|legend)\b[^>]*data-(t|title)="{key}"|<(button|summary|label)\b[^\n]*<span data-t="{key}"', HTML) or f'"{key}"' in SCRIPT, key
    assert named(topic, "he") == named(topic, "en")


def test_a_link_to_the_help_opens_a_topic_that_exists():
    ids = [topic["id"] for topic in TOPICS]
    assert len(ids) == len(set(ids))
    links = re.findall(r'data-help="([\w-]+)"', HTML)
    assert links and set(links) <= set(ids)
    chosen = re.search(r'const topic = \{([^}]*)\}\[kind\]', SCRIPT)[1]  # by the kind of the line
    assert set(re.findall(r': "([\w-]+)"', chosen)) <= set(ids)


def test_the_help_has_the_topics_people_asked_for():
    assert [topic["id"] for topic in TOPICS] == [
        "two-pages", "frames", "pictures", "ben-yehuda", "footnotes", "stains", "split-word", "verse", "search", "second-pass", "problem"]
    for topic in TOPICS:
        assert not re.search(r" ,", topic["he"]["lead"] + " ".join(topic["he"]["steps"]) + topic["he"]["more"])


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
    subprocess.run([shutil.which("node"), "-"], input=source + script, text=True, encoding="utf-8", check=True)
