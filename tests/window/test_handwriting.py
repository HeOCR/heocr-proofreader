"""A drawn two-page notebook and an offline stand-in for the optional engine."""

from dataclasses import dataclass
from types import SimpleNamespace

from PIL import Image, ImageDraw

from heocr_proofreader.model import Choice, Page, PageText, TextLine, Token
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api, handwriting


def notebook(root):
    store = Store.create(root / "books", "מחברת הגן")
    book = store.book()
    book.pages = ["p1", "p2"]
    store.save_book(book)
    for page in book.pages:
        scan = Image.new("RGB", (600, 720), "#fffdf4")
        pen = ImageDraw.Draw(scan)
        lines = []
        for i, words in enumerate(["אור היום", "מעל הים", "ירח עולה", "עץ ליד הבית", "רוח קלה", "על החול"]):
            edited = page == "p1" and i < 5
            # Different pen strokes for each invented line, no external font or scan.
            for j in range(9):
                x, y = 465 - 39*j, 35 + i*110
                h = 27 + (i + j*2) % 8
                pen.line([(x-19, y), (x, y+3), (x+3, y+h), (x-10, y+h-3*i)], "#273c66", 3)
            box = (.1, i*110/720, .9, (i*110+96)/720)
            token = Token(str(i), words, [Choice(words + "ו" if edited else words)], by="user" if edited else "draft")
            lines.append(TextLine("l" + str(i), [token], box=box))
        store.save_page(Page(page, state="open", width=600, height=720))
        store.save_text(PageText(page, lines))
        scan.save(store.scan(page))
    return store


class Adapter:
    @dataclass
    class Correction:
        image: Image.Image
        text: str
        page: str

    def __init__(self, verdict="personal"):
        self.verdict = verdict
        self.taught = []

    def teach(self, examples):
        self.taught.append(examples)
        return SimpleNamespace(verdict=self.verdict, worse=(2,), doubtful=(0,), warnings=("few_held_lines",),
                               save=lambda path: path.write_bytes(b"local adjustment"))

    def open_reader(self, update=None):
        if update:
            assert update.read_bytes() == b"local adjustment"
        return SimpleNamespace(read=lambda image: ("רוח קלה" if update else "דוח קלה", .7))


def test_absent_or_incomplete_engine_has_no_entry_point(tmp_path, monkeypatch):
    import heocr

    monkeypatch.setattr(heocr, "handwriting_adaptation", SimpleNamespace(teach=lambda: None), raising=False)
    api = Api(Settings(), position_file=tmp_path / "positions")
    try:
        assert "hand" not in api._open(notebook(tmp_path))
        assert api.hand_reading("", "watch") == {"error": "bad_change"}
    finally:
        api._stop()


def test_one_offer_then_explicit_comparison_and_private_reversible_suggestions(tmp_path, monkeypatch):
    store = notebook(tmp_path)
    adapter = Adapter()
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "local"))
    monkeypatch.setattr(handwriting, "engine", lambda: adapter)
    api = Api(Settings())
    try:
        key = api._open(store)["hand"]["key"]
        run = lambda action, value=None: api.hand_reading(key, action, value)
        assert run("upload") == {"error": "bad_change"}
        assert run("hints", "p2") == {"error": "bad_change"}
        assert "offer" not in run("check")  # print, until the person identifies the book
        page = store.text("p1")
        word = page.lines[4].tokens[0]
        word.settled_by = "page"
        store.save_text(page)
        assert run("watch")["mode"] == "waiting"
        word.settled_by = "word"
        store.save_text(page)
        assert run("check")["offer"]
        assert "offer" not in run("check")
        assert len(run("review")["examples"]) == 5
        assert run("compare", [0, 1, 2, 3, 3])["notice"] == "handFive"
        assert not adapter.taught
        trial = run("compare", list(range(5)))
        assert trial["number"] == 2 and len(trial["comparisons"]) == 3
        assert trial["worse"] == [3] and trial["doubtful"] == [1] and trial["few"]
        assert {row.page for row in adapter.taught[0]} == {"p1"}
        assert not trial["saved"] and not api._hand.update.exists()
        before = [store.text(p) for p in ("p1", "p2")]
        assert run("use")["mode"] == "active"
        assert not api._hand.update.is_relative_to(store.folder)
        api.call("show", "p1")
        assert run("hints", "p1")["hints"] == [{"line": "l5", "text": "רוח קלה"}]
        assert run("standard")["mode"] == "standard"
        assert "hints" not in run("hints", "p1")
        assert run("active")["mode"] == "active"
        reopened = api._open(store)["hand"]
        assert reopened["mode"] == "active" and reopened["key"] != key
        assert run("forget") == {"error": "bad_change"}
        key = reopened["key"]
        assert not run("forget")["saved"]
        assert not api._hand.update.exists()
        assert before == [store.text(p) for p in ("p1", "p2")]
    finally:
        api._stop()


def test_never_use_confirmations_stale_examples_same_page_or_losing_adjustments(tmp_path):
    store = notebook(tmp_path)
    adapter = Adapter("tie")
    hand = handwriting.Hand(store, store.book().id, tmp_path / "local", adapter)
    hand.run("review")
    page = store.text("p1")
    page.lines[4].tokens[0].text = "עוד מילה"
    store.save_text(page)
    assert hand.run("compare", list(range(5)))["notice"] == "handChanged"
    hand.run("review")
    other = store.page("p2")
    other.state = "done"
    store.save_page(other)
    assert hand.run("compare", list(range(5)))["notice"] == "handAnother"
    assert not adapter.taught
    other.state = "open"
    store.save_page(other)
    assert hand.run("compare", list(range(5)))["notice"] == "handNoGain"
    assert not hand.run("use")["saved"]
    adapter.verdict = "personal"
    hand.run("compare", list(range(5)))
    hand.run("discard")
    assert not hand.run("use")["saved"]
    page.lines[4].tokens[0].text = page.lines[4].tokens[0].choices[0].text
    assert not handwriting.corrected(page.lines[4])


def test_failed_retry_keeps_the_old_choice_and_leaves_no_trial_or_private_error(tmp_path):
    store = notebook(tmp_path)
    adapter = Adapter()
    home = tmp_path / "local"
    hand = handwriting.Hand(store, store.book().id, home, adapter)
    hand.run("watch")
    hand.run("review")
    hand.run("compare", list(range(5)))
    hand.run("use")
    previous = hand.update.read_bytes()

    def incompatible(update=None):
        if update:
            raise ValueError("private line and model location")
        return Adapter().open_reader()

    adapter.open_reader = incompatible
    hand.run("review")
    result = hand.run("compare", list(range(5)))
    assert result == {"mode": "active", "notice": "handFailed", "saved": True}
    assert hand.update.read_bytes() == previous
    assert set(hand.folder.iterdir()) == {hand.choice, hand.update}
    assert not (home / "donation").exists()
    assert hand.run("standard")["mode"] == "standard"
    assert hand.run("forget")["saved"] is False


def test_correcting_a_line_removes_its_suggestion_even_with_cached_readings(tmp_path):
    store = notebook(tmp_path)
    hand = handwriting.Hand(store, store.book().id, tmp_path / "local", Adapter())
    hand.run("watch")
    hand.run("review")
    hand.run("compare", list(range(5)))
    hand.run("use")
    assert len(hand.run("hints", "p2")["hints"]) == 6
    page = store.text("p2")
    page.lines[1].tokens[0].by = "user"
    page.lines[1].tokens[0].text = "מילה שלי"
    store.save_text(page)
    assert [row["line"] for row in hand.run("hints", "p2")["hints"]] == ["l0", "l2", "l3", "l4", "l5"]
    other = handwriting.Hand(store, "another-book", tmp_path / "local", Adapter())
    assert other.mode == "new" and not other.update.exists()


def test_dismissed_offer_stays_quiet_across_reopening(tmp_path):
    store = notebook(tmp_path)
    hand = handwriting.Hand(store, store.book().id, tmp_path / "local", Adapter())
    assert hand.run("watch")["offer"]
    assert hand.run("dismiss")["mode"] == "quiet"
    reopened = handwriting.Hand(store, store.book().id, tmp_path / "local", Adapter())
    assert "offer" not in reopened.run("check")
    assert len(reopened.run("review")["examples"]) == 5
