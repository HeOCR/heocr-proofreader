"""While a typed file is compared with its scan, the text side says how far it is and does not show our own reading."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from heocr_proofreader.window import page_html

UI = Path(__file__).parents[2] / "src/heocr_proofreader/window/ui"
PAGE = (UI / "proofreader.js").read_text(encoding="utf-8")
STRINGS = json.loads((UI / "strings.json").read_text(encoding="utf-8"))
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node runs the page's script")


def function(name):
    return re.search(rf"^(?:async )?function {name}\(.*?^}}\n", PAGE, re.S | re.M)[0]


def run(body, *names):
    steps = re.search(r"^const TYPED_STEPS = .*\n", PAGE, re.M)[0]
    script = "\n".join(['const assert = require("node:assert/strict"); const state = {}; const done = [];', steps,
                        *(function(name) for name in names),
                        f"(async () => {{ {body} }})().catch(error => {{ console.error(error); process.exit(1); }});"])
    result = subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


@needs_node
def test_the_steps_only_go_forward():
    run("""
      const start = {step: 0, done: 0, total: 4};
      const reading = {read: 2, pages: 4}, read = {read: 4, pages: 4};
      assert.deepEqual(typedStep(start, reading, null), {step: 0, done: 2, total: 4});
      assert.deepEqual(typedStep(start, read, null), {step: 1, done: 0, total: 0});
      assert.deepEqual(typedStep(start, read, {read: 0, pages: 0}), {step: 1, done: 0, total: 0});
      const marking = typedStep(start, read, {read: 3, pages: 4});
      assert.deepEqual(marking, {step: 2, done: 3, total: 4});
      assert.equal(typedStep(marking, read, null), marking);            // between the last page and the "laid" that follows
      assert.equal(typedStep(marking, read, {read: 1, pages: 4}), marking);
      // the last page's count can come after the laying has begun
      assert.deepEqual(typedStep(start, {read: 3, pages: 4}, {read: 1, pages: 4}), {step: 2, done: 1, total: 4});
    """, "typedStep")


@needs_node
def test_our_own_reading_comes_back_only_when_the_comparison_is_over_or_failed():
    run("""
      const nodes = {};
      const node = () => ({classList: {on: new Set(), toggle(name, on) { on ? this.on.add(name) : this.on.delete(name); }}, style: {},
        children: [], append(...all) { this.children.push(...all); }, replaceChildren(...all) { this.children = all; }, setAttribute() {}});
      globalThis.$ = id => nodes[id] ??= node();
      globalThis.document = {body: node()};
      globalThis.el = (tag, text, name) => Object.assign(node(), {text, name});
      globalThis.icon = name => ({icon: name});
      globalThis.t = key => key;
      globalThis.drawReviewBanner = drawTypedLoading;
      globalThis.differencesShown = () => true;
      globalThis.startDifferences = () => done.push("differences");
      globalThis.focusText = () => done.push("text");
      const shown = () => !$("typed-loading").hidden && document.body.classList.on.has("typed-loading");
      state.book = {review: {state: "reading", read: 1, pages: 3}};
      state.typedLoading = {step: 0, done: 0, total: 3};
      drawTypedLoading();
      assert(shown());
      assert.deepEqual($("typed-loading-steps").children.map(row => row.children[0].icon), ["spinner", "info", "info"]);
      endTypedLoading();                      // not yet
      assert(shown());
      state.book.review = {state: "laid", read: 3, pages: 3};
      drawTypedLoading();                     // laid, and the page on the screen is still the old one
      assert(shown());
      endTypedLoading();
      assert(!shown());
      assert.deepEqual(done, ["differences"]);
      state.book.review = {state: "reading", read: 0, pages: 3};
      state.typedLoading = {step: 0, done: 0, total: 3};
      drawTypedLoading();
      state.book.review = {state: "failed", read: 0, pages: 3, error: "unreadable"};
      drawTypedLoading();                     // the message tells why, and the text that was read can be worked on
      assert(!shown());
      state.book = {review: null};
      drawTypedLoading();                     // a scan without a typed file
      assert(!shown());
    """, "typedStep", "drawTypedLoading", "endTypedLoading")


@needs_node
def test_a_new_comparison_opens_at_the_first_difference_or_at_the_first_page_with_typed_text():
    run("""
      globalThis.document = {querySelector: () => null};
      globalThis.showPage = async id => { done.push(id); };
      globalThis.differencesShown = () => true;
      globalThis.startDifferences = () => done.push("here");
      const open = async (...pages) => {
        state.book = {pages: pages.map(([compared, strong], n) => ({id: `p${n + 1}`, compared, strong, soft: 0}))};
        state.page = "p1";
        await startReview();
      };
      await open([false, 0], [true, 0], [true, 2]);   // a cover, a page without a difference, one with two
      await open([false, 0], [true, 0]);              // no difference at all
      await open([true, 1]);
      await open([false, 0]);
      assert.deepEqual(done, ["p3", "p2", "here", "here"]);
    """, "startReview")


def test_the_window_has_the_loading_view_in_both_languages():
    html = page_html()
    pane = html.split('id="text-pane"', 1)[1].split('id="find-dialog"', 1)[0]
    assert 'id="typed-loading"' in pane and 'id="typed-loading-now" class="visually-hidden" role="status"' in pane
    for language in ("he", "en"):
        for key in ("typedLoadingTitle", "typedLoadingNext", "typedStepRead", "typedStepMatch", "typedStepMark", "typedStepPages"):
            assert STRINGS[language][key]
        assert "{done}" in STRINGS[language]["typedStepPages"] and "{total}" in STRINGS[language]["typedStepPages"]
