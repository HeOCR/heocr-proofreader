"""The quiet line on a page that a newer version saved: once on the page, shown and hidden with it, and it stops nothing."""

from window.test_differences_only import UI, function, run

VIEW = {"page": {"id": "p1", "state": "open"}, "text": {"lines": []}, "readings": [], "busy": [], "reader_family_count": 2}


def test_the_line_follows_the_page():
    run(VIEW, function("successfulReadings") + function("drawReaderStatus") + """
      const nodes = {}; globalThis.$ = id => nodes[id] ??= {id, hidden: false, textContent: "", classList: {toggle() {}}, replaceChildren() {}};
      globalThis.tokens = () => []; globalThis.readerNotice = () => null; globalThis.t = key => key;
      globalThis.icon = globalThis.el = () => ({}); globalThis.reviewFromStart = () => {}; state.overCap = new Map();
      for (const left of [undefined, true, true, false]) {
        state.view.reading_left_out = left;
        drawReaderStatus();
        assert.equal($("reading-left-out").hidden, !left);
      }
    """)


def test_there_is_one_line_and_it_asks_for_nothing():
    html = (UI / "index.html").read_text("utf-8")
    assert html.count('id="reading-left-out"') == 1
    assert '<p id="reading-left-out" class="quiet" role="status" data-t="readingLeftOut" hidden></p>' in html
