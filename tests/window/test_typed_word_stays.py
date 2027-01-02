"""A word typed under "another word" in the list of differences is never dropped in silence. The list's own script, invented words."""

import pytest

from window.test_differences_only import STRINGS, VIEW, function, run

PAGE = r"""
  const made = tag => ({tag, hidden: false, value: "", dataset: {}, children: [], style: {}, attributes: {},
    classList: {contains: () => true, toggle() {}, add() {}, remove() {}},
    append(...more) { this.children.push(...more); }, prepend(...more) { this.children.unshift(...more); },
    replaceChildren(...more) { this.children = more; }, setAttribute(name, value) { this.attributes[name] = value; },
    contains: () => false, focus() {}, select() {}, scrollIntoView() {}, showModal() { this.open = true; },
    querySelector(what) { return what === "#difference-input" ? find(this, node => node.id === "difference-input") : made(what); },
    querySelectorAll: () => []});
  const find = (node, want) => node && typeof node === "object" ? want(node) ? node : (node.children ?? []).map(child => find(child, want)).find(Boolean) : undefined;
  const nodes = {}; globalThis.$ = id => nodes[id] ??= made(id);
  globalThis.document = {body: made("body"), activeElement: made("none"), createElement: made};
  globalThis.el = (tag, text = "", kind = "") => Object.assign(made(tag), {textContent: text, className: kind});
  globalThis.button = (text, act, kind = "") => Object.assign(made("button"), {textContent: text, onclick: act, className: kind});
  globalThis.t = key => key; globalThis.textDir = () => "rtl"; globalThis.icon = () => made("icon"); globalThis.bidiText = (node, text) => Object.assign(node, {textContent: text});
  globalThis.tokens = () => lines().flatMap(line => line.tokens); globalThis.tokenById = id => tokens().find(token => token.id === id);
  globalThis.drawReviewBanner = globalThis.tellUnsaved = globalThis.closeEditor = globalThis.paintSelection = () => {};
  globalThis.act = work => work(); let said = null; globalThis.status = key => { said = key; };
  const typed = () => find($("differences-list"), node => node.id === "difference-input");
  state.reviewSmall = "after"; state.reviewNiqqud = "auto"; state.editor = null; state.selected = "letter";
  state.otherWord = {id: "letter", value: "ספינתנו", was: "ספינח"};
"""
GUARD = function("unsavedEdit") + function("keepUnsavedEdit")


def test_it_stays_when_a_new_reading_takes_the_difference_away():
    run(VIEW, PAGE + """
      const token = tokenById("letter");  // the second reader read as the file has it
      Object.assign(token, {mark: "", why: "", choices: [{text: "ספינח", readers: ["transcript"]}]});
      state.view.review.places = state.view.review.places.filter(place => place.token !== "letter");
      drawDifferences();
      assert.equal(typed().value, "ספינתנו");
      assert.ok(!state.otherWord.gone);
      closeOtherWord(); drawDifferences();
      assert.equal(typed(), undefined);
      assert.ok(!differences().some(({token}) => token.id === "letter"));
    """, fullText=False)


def test_it_stays_with_a_plain_message_when_its_word_is_gone_from_the_page():
    run(VIEW, GUARD + PAGE + """
      const line = state.view.text.lines[0];
      line.tokens = line.tokens.filter(token => token.id !== "letter"); state.selected = null;
      state.view.review.places = state.view.review.places.filter(place => place.token !== "letter");
      drawDifferences();
      assert.equal(typed().value, "ספינתנו");
      assert.ok(find($("differences-list"), node => node.textContent === "typedWordGone"));
      assert.equal(keepUnsavedEdit(), true);
      assert.equal(said, "typedWordGone");
      drawDifferences();  // and again
      assert.equal(typed().value, "ספינתנו");
      find($("differences-list"), node => node.textContent === "typedWordClose").onclick();
      assert.equal(state.otherWord, null);
      assert.equal(typed(), undefined);
    """, fullText=False)


def test_a_form_with_nothing_typed_goes_with_its_word():
    run(VIEW, PAGE + """
      state.otherWord.value = state.otherWord.was;
      state.view.text.lines[0].tokens = state.view.text.lines[0].tokens.filter(token => token.id !== "letter");
      drawDifferences();
      assert.equal(state.otherWord, null);
    """, fullText=False)


def test_find_waits_until_it_is_saved_or_cancelled():
    run(VIEW, GUARD + function("showFind") + PAGE + """
      globalThis.pageListRequest = 0; globalThis.currentFind = null; globalThis.currentToken = () => null;
      globalThis.targetWord = text => text; globalThis.rememberMatch = globalThis.revealPage = () => {};
      state.book.pages = [{id: "p1"}, {id: "p2"}];
      showFind();
      assert.ok(!$("find-dialog").open);
      assert.equal(said, "unsavedEdit");
      closeOtherWord(); showFind();
      assert.ok($("find-dialog").open);
    """, fullText=False)


@pytest.mark.parametrize("language", ["he", "en"])
def test_the_message_is_in_both_languages(language):
    assert STRINGS[language]["typedWordGone"] and STRINGS[language]["typedWordClose"]
