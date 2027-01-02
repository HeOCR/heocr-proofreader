"""A typed file is checked by a list of its differences from what was read: the list's own script, on invented words."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from support import open_madeup
from test_typed_word import review
from typed_fixture import typed_file

UI = Path(__file__).parents[2] / "src/heocr_proofreader/window/ui"
SCRIPT = (UI / "differences.js").read_text(encoding="utf-8")
PAGE = (UI / "proofreader.js").read_text(encoding="utf-8")
STRINGS = json.loads((UI / "strings.json").read_text(encoding="utf-8"))


def function(name, source=PAGE):
    return re.search(rf"^(?:async )?function {name}\(.*?^}}\n", source, re.S | re.M)[0]


def run(view, body, **state):
    shared = {"book": {"review": {"state": "laid"}, "pages": []}, "page": "p1", "view": view, "selected": None, **state}
    script = "\n".join([
        'const assert = require("node:assert/strict");', f"const state = {json.dumps(shared)};",
        "const lines = () => state.view.text.lines;", 'const segments = new Intl.Segmenter("he", {granularity: "grapheme"});',
        *(function(name) for name in ("isUnread", "settledEmpty", "differenceFlags")), SCRIPT, f"(async () => {{ {body} }})().catch(error => {{ console.error(error); process.exit(1); }});"])
    result = subprocess.run([shutil.which("node"), "-"], input=script, text=True, encoding="utf-8", capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr


def word(ident, text, typed=None, read=None, **more):
    choices = [] if typed is None else [{"text": typed, "readers": ["transcript"]}]
    if read is not None:
        choices.append({"text": read, "readers": ["heocr"]})
    return {"id": ident, "text": text, "mark": "", "choices": choices, **more}


VIEW = {"compared": True, "page": {"id": "p1", "state": "open"}, "in_picture": [], "review": {"places": [
    {"token": t, "kind": "strong", "line": "l1"} for t in ("letter", "word", "extra", "missing")]}, "text": {"lines": [{"id": "l1", "tokens": [
        word("same", "ים", "ים"), word("letter", "ספינח", "ספינח", "ספינה", mark="strong", why="transcription"),
        word("word", "הר", "הר", "גשר", mark="strong", why="transcription"),
        word("extra", "מאוד", "מאוד", "", mark="strong", why="transcription_extra"),
        word("missing", "", "", "עוד", mark="strong", why="transcription_missing"),
        word("kept", "דג", "דג", "דק", by="user", settled_by="word"),
        word("fixed", "נמל", "נחל", "נמל", by="user", settled_by="word"),
        word("wrote", "חוף", "חול", "חוט", by="user", settled_by="word"),
        word("repeated", "אור", "אור", "עור", review_source="p2"),
        word("page", "לב", "לב", "לך", by="user", settled_by="page"),
        word("hidden", "קול", "קול", "קל")]}]}}


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_the_list_has_what_is_open_and_what_a_person_answered():
    run(VIEW, """
      const found = differences();
      assert.deepEqual(found.map(d => d.token.id), ["letter", "word", "extra", "missing", "kept", "fixed", "wrote", "repeated"]);
      assert.deepEqual(found.map(differenceAnswer), ["", "", "", "", "typed", "read", "other", "typed"]);
      assert.deepEqual(found.slice(0, 4).map(differenceKind), ["diffLetter", "diffWord", "diffNotRead", "diffNotTyped"]);
      state.view.in_picture = ["l1"];
      assert.deepEqual(differences(), []);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_only_a_compared_page_of_a_typed_file_is_shown_so():
    run(VIEW, """
      assert.equal(differencesShown(), true);
      state.fullText = true; assert.equal(differencesShown(), false); assert.equal(comparedPage(), true); state.fullText = false;
      state.view.compared = false; assert.equal(differencesShown(), false); state.view.compared = true;  // the image was not read
      state.book.review = null; assert.equal(differencesShown(), false);  // a book of scans, as ever
      state.book.review = {state: "laid"};
      const page = {state: "ready", strong: 0, soft: 0, compared: true};
      assert.equal(comparedOnly(page), true);
      for (const other of [{state: "done"}, {strong: 1}, {soft: 1}, {compared: false}]) assert.equal(comparedOnly({...page, ...other}), false);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_next_goes_to_the_pages_that_have_differences_and_then_to_the_export():
    run({**VIEW, "review": {"places": []}}, """
      const went = [];
      globalThis.showPage = async page => { went.push(page); };
      globalThis.showExport = async () => { went.push("export"); };
      globalThis.drawStrip = globalThis.drawPrimary = () => {};
      globalThis.status = key => { went.push(key); };
      const answers = {p3: {page: "p4", token: "t"}, p1: {page: "p1", token: "u"}};
      globalThis.call = async (name, page) => name === "next_place" ? answers[page] ?? null : {pages: []};
      const pages = ["p1", "p2", "p3", "p4"].map(id => ({id, strong: 0, soft: 0}));
      state.book.pages = pages; state.page = "p2";
      await nextDifference();
      pages[3].strong = 1;
      await nextDifference();          // a later page first
      delete answers.p3;
      await nextDifference();          // then an earlier one
      delete answers.p1;
      await nextDifference();          // the count was old: an answer settled it from another page
      assert.deepEqual(went, ["export", "p4", "p1", "diffAllDone"]);
    """)


def small(ident, typed, read, kind, mark="soft"):
    return word(ident, typed, typed, read, mark=mark, why="transcription_small", difference=kind)


KINDS = {**VIEW, "pointed": False, "review": {"places": [
    {"token": t, "kind": k, "line": "l1"} for t, k in (("dot", "soft"), ("point", "soft"), ("letter", "strong"))]},
    "text": {"lines": [{"id": "l1", "tokens": [
        small("dot", "טוב", "טוב,", "punctuation"), small("point", "יֶלֶד", "ילד", "niqqud"),
        word("letter", "ספינח", "ספינח", "ספינה", mark="strong", why="transcription"),
        small("off", "קָטָן", "קטן", "niqqud", ""), small("off2", "גן", "גן.", "punctuation", ""),
        small("star", "", "*", "punctuation", "")]}]}}


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_letters_come_first_and_niqqud_last():
    run(KINDS, """
      assert.deepEqual(differences().map(d => d.token.id), ["letter", "dot", "point"]);
      assert.deepEqual(differences().map(differenceKind), ["diffLetter", "diffPunctuation", "diffNiqqud"]);
      assert.equal(nextDifferenceAfter("letter").token.id, "dot");
      assert.equal(nextDifferenceAfter("point").token.id, "letter");
      assert.deepEqual([notListed("niqqud"), notListed("punctuation")], [1, 2]);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_each_small_kind_has_a_switch_and_niqqud_goes_by_the_page():
    run(KINDS, """
      const asked = [];
      globalThis.keepUnsavedEdit = () => false;
      globalThis.drawDifferences = drawDifferences = () => {};
      globalThis.request = async (_, name, value) => {
        asked.push([name, value]);
        return {review_small: state.reviewSmall, review_niqqud: state.reviewNiqqud, [name]: value};
      };
      state.reviewSmall = "after"; state.reviewNiqqud = "auto";
      const shown = () => [kindShown("punctuation"), kindShown("niqqud")];
      assert.deepEqual(shown(), [true, false]);
      await toggleKind("niqqud"); assert.deepEqual(shown(), [true, true]);
      await toggleKind("niqqud"); assert.deepEqual(shown(), [true, false]);
      state.view.pointed = true; assert.deepEqual(shown(), [true, true]);
      await toggleKind("niqqud"); assert.deepEqual(shown(), [true, false]);
      await toggleKind("niqqud"); await toggleKind("punctuation"); assert.deepEqual(shown(), [false, true]);
      assert.deepEqual(asked.map(([, value]) => value), ["show", "auto", "hide", "auto", "hide"]);
    """)


def test_every_text_of_the_list_is_there():
    used = set(re.findall(r'"(diff[A-Z]\w*|comparedOnly|dismissUnread)"', SCRIPT))
    assert len(used) > 20
    for lang in ("he", "en"):
        assert used <= set(STRINGS[lang])


def test_a_page_says_that_it_was_compared_only_when_its_image_was_read(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        assert not any(page.get("compared") for page in session.book_view()["pages"])
        review(session, typed_file())
        assert all(page["compared"] for page in session.book_view()["pages"])
        for page in session.book_view()["pages"]:  # the window gets a page both ways
            kinds = [{word["id"]: word["difference"] for line in session.page_view(page["id"], compact)["text"]["lines"]
                      for word in line["tokens"] if "difference" in word} for compact in (True, False)]
            assert kinds[0] == kinds[1]
        assert "niqqud" in kinds[0].values()  # the last page is the poem
        view = session.page_view("p0001r", True)
        assert view["compared"]
        text = session.store.text("p0001r")
        text.readings = []
        assert not session._page_view(session.store.page("p0001r"), text, True)["compared"]
    finally:
        session.close()


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_the_buttons_name_the_exact_change_including_missing_words_and_punctuation():
    run(VIEW, 'globalThis.STRINGS = ' + json.dumps(STRINGS) + '; globalThis.t = ' + function('t') + r"""
      state.language = "he";
      const plain = (a, b) => differenceChoices(a, b).map(s => s.replace(/[\u2068\u2069]/gu, ""));
      assert.deepEqual(plain("הגג", "הגן"), ["לתקן ל״הגן״", "להשאיר ״הגג״"]);
      assert.deepEqual(plain("מאוד", ""), ["למחוק ״מאוד״", "להשאיר ״מאוד״"]);
      assert.deepEqual(plain("", "עוד"), ["להוסיף ״עוד״", "לא להוסיף"]);
      assert.deepEqual(plain("יֶלֶד", "ילד"), ["לתקן ל״ילד״", "להשאיר ״יֶלֶד״"]);
      assert.ok(differenceChoices("ABC", "ABC!")[0].includes("\u2068ABC!\u2069"));
      state.language = "en";
      assert.deepEqual(plain("A?", "A!"), ["Change to “A!”", "Keep “A?”"]);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_toolbar_counts_the_whole_book_without_signing_off_any_page():
    run({**VIEW, "review": {"places": []}}, "globalThis.comparisonCounts = " + function("comparisonCounts") + """
      const nodes = {};
      globalThis.$ = id => nodes[id] ??= {classList:{toggle(){}, add(){}, remove(){}}, querySelector(){return {};}};
      globalThis.t = (key, opts) => [key, opts?.n];
      state.book.typed_file = true;
      const pages = state.book.pages = ["p1","p2"].map(id => ({id, state:"open", compared:true, strong:0, soft:0}));
      pages[1].soft = 2;
      drawDifferencePrimary();
      assert.deepEqual($("marks").textContent, ["bookDiffLeft", 2]);
      assert.equal($("next-label").textContent[0], "diffNext");
      pages[1].counted = false;
      drawDifferencePrimary();
      assert.equal($("marks").textContent[0], "diffCounting");
      pages[1].counted = true;
      pages[1].soft = 0;
      drawDifferencePrimary();
      assert.equal($("next-label").textContent[0], "saveCopy");
      assert.ok(pages.every(page => page.state === "open"));
      pages[1].compared = false;
      drawDifferencePrimary();
      assert.deepEqual($("marks").textContent, ["notCompared", 1]);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_unread_word_has_no_guessed_line_number_or_duplicate_ocr_fragment():
    run(VIEW, 'globalThis.STRINGS = ' + json.dumps(STRINGS) + '; globalThis.t = ' + function('t') + r"""
      state.language = "he";
      globalThis.tokens = () => lines()[0].tokens;
      globalThis.el = (tag, text, name) => ({
        text, name, dataset: {}, children: [], classList: {toggle() {}},
        setAttribute() {}, append(...children) {this.children.push(...children);}, prepend() {},
      });
      globalThis.bidiText = (_, text) => text;
      globalThis.textDir = () => "rtl";
      globalThis.button = text => el("button", text);
      const extra = differences()[2];
      tokens().splice(3, 0, {id: "fragment", text: "כפל", choices: [{readers: ["heocr"]}]});
      const card = differenceCard(extra, 2);
      assert.ok(card.children[0].text.includes("משוער"));
      assert.ok(!card.children[0].text.includes("שורה 1"));
      assert.ok(!card.children[1].children.join("").includes("כפל"));
      assert.ok(card.children[1].children.join("").includes("מאוד"));
      const ordinary = differenceCard(differences()[0], 0);
      assert.ok(ordinary.children[0].text.includes("שורה 1"));
      assert.ok(ordinary.children[1].children.join("").includes("כפל"));
      assert.equal(t("diffSkipLine"), "לא להוסיף שורה");
      assert.equal(t("diffAnswerTyped"), "נשאר כמו בקובץ");
      state.language = "en";
      assert.equal(t("diffAnswerTyped"), "Kept as typed");
      assert.ok(t("diffNotRead").includes("approximate"));
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_copy_note_at_first_fix_and_last_answer_only():
    run(VIEW, """
        state.book.typed_file = true;
        const hint = {hidden: true};
        globalThis.$ = id => id === "copy-hint" ? hint : {focus() {}};
        globalThis.changeWord = async change => {
          const review = state.view.review;
          review.places = review.places.filter(p => p.token !== change.token);
        };
        globalThis.paintSelection = globalThis.rememberPosition = () => {};
        drawDifferences = selectDifference = () => {};
        const choose = (token, choice_text) => answerDifference(token, {do:"choose", token, choice_text});
        await choose("letter", "ספינח");
        assert.equal(hint.hidden, true);
        await choose("word", "גשר");
        assert.equal(hint.hidden, false);
        assert.equal(state.copyExplained, true);
        await choose("extra", "");
        assert.equal(hint.hidden, true);
        await choose("missing", "");
        assert.equal(hint.hidden, false);
    """)


# -- words in a row that only the typed file has, or only the scan: one row in the list

MISSING = [word(f"m{n}", "", "", text, mark="strong", why="transcription_missing") for n, text in enumerate("ודגל ירוק – בראש".split())]
MISSING[2] = word("m2", "", "", "–", why="transcription_small", difference="punctuation")
LINES = [{"id": "l1", "tokens": [word("a", "ספינה", "ספינה"), *MISSING[:2]]},
         {"id": "l2", "tokens": [*MISSING[2:], word("b", "תרנה", "תרנה"), word("c", "הר", "הר", "גשר", mark="strong", why="transcription")]}]
IDS = [token["id"] for token in MISSING]
RUNS = {**VIEW, "runs": [IDS], "text": {"lines": LINES}, "review": {"places": [
    {"token": t, "kind": "strong", "line": "l1"} for t in ("m0", "m1", "m3", "c")]}}


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_a_run_is_one_row_until_its_words_are_asked_for():
    run(RUNS, """
      const ids = () => differences().map(d => d.token.id);
      assert.deepEqual(ids(), ["m0", "c"]);
      assert.deepEqual(differences()[0].run.map(w => [w.token.id, w.number]), [["m0", 1], ["m1", 1], ["m2", 2], ["m3", 2]]);
      assert.equal(differenceOf("m3").token.id, "m0");  // a place inside it, opened from the page or a saved position
      assert.equal(nextDifferenceAfter("m0").token.id, "c");
      assert.equal(notListed("punctuation"), 0);  // its dash is not one more hidden difference
      const chosen = [];
      globalThis.keepUnsavedEdit = () => false;
      selectDifference = id => chosen.push(id);
      showWordByWord(state.view.runs[0], true);
      assert.deepEqual(ids(), ["m0", "m1", "m3", "c"]);
      state.page = "p2"; assert.deepEqual(ids(), ["m0", "c"]); state.page = "p1";  // only on this page
      showWordByWord(state.view.runs[0], false);
      assert.deepEqual(ids(), ["m0", "c"]);
      assert.deepEqual(chosen, ["m0", "m0"]);
      state.otherWord = {id: "m3", value: "ברא", was: "בראש"};  // read again while one of its words is being typed
      assert(ids().includes("m3"));
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_one_answer_goes_for_all_of_it_and_the_next_difference_follows():
    run(RUNS, """
      const sent = [], went = [];
      Object.assign(state.book, {typed_file: true});
      globalThis.$ = () => ({hidden: true});
      globalThis.changeText = async change => { sent.push(change); };
      selectDifference = id => went.push(id);
      const texts = side => differences()[0].run.map(w => w.token.choices[side].text);
      await answerDifference("m0", {do: "choose_run", tokens: state.view.runs[0], texts: texts(1)});
      assert.deepEqual(sent[0].texts, ["ודגל", "ירוק", "–", "בראש"]);
      assert.equal(state.copyExplained, true);  // the file changed: say once where the corrections go
      assert.deepEqual(went, ["c"]);
    """)


@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_the_page_counts_a_run_once_in_the_full_text_too():
    run(RUNS, function("runFollowers") + function("trackedPlaces") + """
      globalThis.tokens = () => lines().flatMap(line => line.tokens);
      state.track = new Map(state.view.review.places.map(place => [place.token, place.kind]));
      assert.deepEqual(trackedPlaces().map(place => place.token), ["m0", "c"]);
      assert.equal(runFollowers().get("m3"), "m0");
    """)


def test_the_texts_of_a_run_are_in_both_languages():
    for name in ("diffRunInsert", "diffRunDelete", "diffRunKeep", "diffRunWords", "diffRunTogether", "diffRunNotTyped", "diffRunNotRead",
                 "diffRunLines"):
        assert STRINGS["he"][name] and STRINGS["en"][name]
@pytest.mark.skipif(not shutil.which("node"), reason="Node runs the list's script")
def test_a_word_corrected_in_word_after_it_was_settled_here_is_shown_with_both():
    settled = {"text": "ספינח", "readers": ["settled"]}
    token = {"id": "s", "text": "ספינה", "mark": "strong", "why": "transcription_changed",
             "choices": [{"text": "ספינה", "readers": ["transcript"]}, settled]}
    run({**VIEW, "text": {"lines": [{"id": "l1", "tokens": [token]}]}, "review": {"places": [{"token": "s", "kind": "strong", "line": "l1"}]}}, """
      const [difference] = differences();
      assert.equal(differenceKind(difference), "diffChangedInFile");
      assert.deepEqual([difference.typed.text, difference.read.text, difference.open], ["ספינה", "ספינח", true]);
      assert(!settledBefore({choices: [{text: "א", readers: ["transcript"]}, {text: "ב", readers: ["heocr"]}]}));
    """)
    for language in ("he", "en"):
        for name in ("diffChangedInFile", "diffSettled", "diffAnswerSettled", "settledChoice", "transcription_changed", "transcriptionChanged"):
            assert STRINGS[language][name]


def test_the_button_to_load_the_corrected_file_is_only_for_a_book_with_a_word_file():
    page = (UI / "index.html").read_text(encoding="utf-8")
    assert 'id="load-typed-again"' in page and 'id="typed-again-report"' in page
    script = (UI / "differences.js").read_text(encoding="utf-8")
    assert '$("load-typed-again").hidden = !state.book.typed_file;' in script
    for language in ("he", "en"):
        for name in ("typedAgain", "typedAgainHelp", "typedAgainSame", "typedAgainNone", "typedAgainOne", "typedAgainMany",
                     "typedAgainLeftNone", "typedAgainLeftOne", "typedAgainLeft", "typed_file_open", "typed_other_file"):
            assert STRINGS[language][name]
