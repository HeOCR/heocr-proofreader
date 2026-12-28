"""The pages the typist started in the Word file go on the images of the scan: a folder of images, a cover too many, an image
missing, an image nobody can read, a PDF of single pages."""

import sys
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import intake, typed_pages, typed_word
from heocr_proofreader.model import Line, Reading, Word
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import Settings
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session
from support import parts, wait_for
from typed_fixture import XML, NS, run

TEXT = [["בבוקר יצאה הסירה מן המפרץ והים היה שקט", "על הסיפון עמדו שלושה דייגים וחיכו לרוח"],
        ["בצהריים הגיעו אל האי ומצאו באר עמוקה", "הנער ירד בסולם והעלה דלי מלא מים"],
        ["בערב חזרו הביתה כשהפנסים כבר דלקו ברחוב", "אמא פתחה את הדלת ושאלה מה ראו"]]
COVER = ["סיפורי המפרץ"]


def docx(pages, how="break", empty_after=()):
    """A Word file with these pages, started in one of the ways Word has."""
    import io
    import zipfile

    body = ""
    for i, page in enumerate(pages):
        for j, text in enumerate(page):
            first = i and not j
            before = "<w:pageBreakBefore/>" if first and how == "before" else ""
            lead = '<w:r><w:br w:type="page"/></w:r>' * (1 + (i - 1 in empty_after)) if first and how == "break" else ""
            words = (text.split(" ", 2) + ["", ""])[:3]  # a page number is one word
            blue = f'<w:r><w:rPr><w:highlight w:val="cyan"/></w:rPr><w:t xml:space="preserve">{words[0]} {words[1]} </w:t></w:r>'
            inside = blue + run(words[2]) if how == "blue" and not j and len(words) > 2 else run(text)
            body += f"<w:p><w:pPr>{before}<w:bidi/></w:pPr>{lead}{inside}</w:p>"
        if how == "section" and i < len(pages) - 1:
            body += "<w:p><w:pPr><w:sectPr/></w:pPr></w:p>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", XML + f"<w:document {NS}><w:body>{body}<w:sectPr/></w:body></w:document>")
    return out.getvalue()


class ByImage:
    """A reader that knows what is on each image by its place in the scan; None is an image it can't read."""

    id, family, paid = "heocr", "heocr", False

    def __init__(self, images):
        self.images = images

    def ready(self):
        return ""

    def estimate(self, job):
        return 0.0

    def read(self, job, cancel):
        number = int(job.page[1:5]) - 1
        lines = self.images[number]
        if lines is None:
            return Reading(self.id, self.family, "empty")
        return Reading(self.id, self.family, lines=[
            Line([Word(w, (.1 * k, .1 * n, .1 * k + .08, .1 * n + .05)) for k, w in enumerate(line.split())], box=(0, .1 * n, 1, .1 * n + .05))
            for n, line in enumerate(lines)])


def scans(folder, count):
    folder.mkdir()
    for n in range(1, count + 1):  # 1, 2, … 10: in the order of the numbers, not of the letters
        page = Image.new("RGB", (600, 900), "white")
        ImageDraw.Draw(page).rectangle((60, 60, 60 + 30 * n, 90), fill="black")
        page.save(folder / f"{n}.png")
    return folder


def window(tmp_path, monkeypatch, images, *answers):
    monkeypatch.setenv("HEOCR_PROOFREADER_HOME", str(tmp_path / "home"))
    used = parts(services=False, reading=SimpleNamespace(local_readers=lambda: [ByImage(images)]))
    monkeypatch.setattr("heocr_proofreader.window.Session", lambda store, settings, notify: Session(store, settings, notify, used))
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(OPEN=10, FOLDER=20, SAVE=30)))
    queue = list(answers)
    api = Api(Settings(library=str(tmp_path / "books")))
    api._window = SimpleNamespace(create_file_dialog=lambda mode, **_kwargs: queue.pop(0))
    return api


@pytest.fixture
def review(tmp_path, monkeypatch):
    """Opens a folder of images with a typed file, and gives the window once the text is laid."""
    opened = []

    def start(images, data, source="folder"):
        typed = tmp_path / "מוקלד.docx"
        typed.write_bytes(data)
        folder = scans(tmp_path / "תמונות", len(images))
        if source == "pdf":
            pages = [Image.open(p) for p in sorted(folder.iterdir(), key=lambda p: int(p.stem))]
            pages[0].save(tmp_path / "scan.pdf", save_all=True, append_images=pages[1:])
        chosen = {"folder": str(folder), "files": tuple(map(str, folder.iterdir())), "pdf": (str(tmp_path / "scan.pdf"),)}[source]
        api = window(tmp_path, monkeypatch, images, chosen, str(typed))
        opened.append(api)
        assert "error" not in api.new_review("folder" if source == "folder" else "files")
        wait_for(lambda: api.call("book_view")["review"]["state"] == "laid")
        return api

    yield start
    for api in opened:
        api._session.close()


def shown(api):
    """The text on each image, as the window has it."""
    store = api._session.store
    return [store.text(p).text.split("\n") if store.text(p) else None for p in store.book().pages]


def marks(api):
    store = api._session.store
    return [sum(t.mark == "strong" for t in store.text(p).tokens()) if store.text(p) else 0 for p in store.book().pages]


@pytest.mark.parametrize("source", ["folder", "files", "pdf"])
@pytest.mark.parametrize("how", ["break", "section", "before"])
def test_page_n_of_the_file_is_on_image_n(review, source, how):
    api = review(TEXT, docx(TEXT, how), source)
    assert shown(api) == TEXT and marks(api) == [0, 0, 0]
    match = api.call("book_view")["typed_match"]
    assert (match["how"], match["look"], match["empty"], match["left"]) == ("breaks", False, 0, 0)


@pytest.mark.parametrize("how", ["break", "section", "before", "blue"])
def test_an_image_that_cant_be_read_gets_its_page_and_the_next_one_keeps_its_own(review, how):
    api = review([TEXT[0], None, TEXT[2]], docx(TEXT, how))
    assert shown(api) == TEXT
    assert marks(api) == [0, 1, 0]  # one place that asks to look at the whole page
    page = api._session.store.book().pages[1]
    first = next(api._session.store.text(page).tokens())
    assert first.why == "transcription_unread"
    assert api._session.store.page(page).state == "ready"


def test_a_page_the_scan_reads_quite_differently_is_still_on_its_image(review):
    other = ["לגמרי טקסט אחר שאיש לא הקליד", "ועוד שורה כזאת"]
    api = review([TEXT[0], other, TEXT[2]], docx(TEXT))
    store = api._session.store
    assert [store.transcription(p)[0].split() for p in store.book().pages] == [" ".join(page).split() for page in TEXT]


def test_a_cover_in_the_scan_is_told_and_gets_no_text(review):
    api = review([COVER, *TEXT], docx(TEXT))
    assert shown(api) == [COVER, *TEXT] and marks(api) == [0, 0, 0, 0]
    table = api.match_typed()
    assert (table["how"], table["look"], table["parts"], table["images"], table["empty"], table["left"]) == ("breaks", True, 3, 4, 1, 0)
    assert [row["typed"][:6] for row in table["rows"]] == ["", *(page[0][:6] for page in TEXT)]
    assert table["rows"][0]["read"] == COVER[0]
    assert api.match_typed("right")["look"] is False
    assert api.call("book_view")["typed_match"]["look"] is False


def test_an_image_missing_from_the_scan_leaves_its_page_out_and_says_which(review):
    api = review([TEXT[0], TEXT[2]], docx(TEXT))
    assert shown(api) == [TEXT[0], TEXT[2]] and marks(api) == [0, 0]
    table = api.match_typed()
    assert table["look"] and table["left"] == 1 and table["left_out"][0].startswith("בצהריים הגיעו")


def test_the_proofreader_moves_the_text_by_one_image_and_back(review):
    api = review([None, None, None, None], docx(TEXT))  # nothing to go by: the text starts at the first image
    pages = api._session.store.book().pages
    assert [bool(row["typed"]) for row in api.match_typed()["rows"]] == [True, True, True, False]
    table = api.match_typed("later", pages[0])
    assert [row["typed"][:6] for row in table["rows"]] == ["", *(page[0][:6] for page in TEXT)]
    assert shown(api)[1:] == TEXT and not shown(api)[0][0]
    table = api.match_typed("later", pages[2])  # a blank image in the middle
    assert [row["typed"][:6] for row in table["rows"]] == ["", TEXT[0][0][:6], "", TEXT[1][0][:6]] and table["left"] == 1
    api.match_typed("earlier", pages[2])
    table = api.match_typed("earlier", pages[0])
    assert shown(api)[:3] == TEXT and table["left"] == 0


def test_moving_the_text_leaves_the_other_pages_and_finished_ones_alone(review):
    api = review([COVER, *TEXT], docx(TEXT))
    session = api._session
    pages = session.store.book().pages
    token = next(session.store.text(pages[1]).tokens())
    api.call("edit", pages[1], {"do": "type", "token": token.id, "text": "בלילה"})
    api.match_typed("later", pages[2])
    assert session.store.text(pages[1]).text.startswith("בלילה יצאה")  # its part did not change
    api.match_typed("earlier", pages[2])
    assert shown(api)[2:] == TEXT[1:]
    session.store.change_page(pages[3], state="done")
    assert api.match_typed("later", pages[2]) == {"error": "typed_finished"}
    assert shown(api)[2:] == TEXT[1:]


def test_a_correction_stays_on_its_image_when_the_text_is_moved_there_and_back(review):
    api = review([COVER, *TEXT], docx(TEXT))
    session = api._session
    page = session.store.book().pages[2]
    token = next(t for t in session.store.text(page).tokens() if t.text == "עמוקה")
    api.call("edit", page, {"do": "type", "token": token.id, "text": "עמוקה,"})
    fixed = session.store.text(page).text
    api.match_typed("later", page)
    assert "עמוקה," in session.store.text(page).text
    api.match_typed("earlier", page)
    assert session.store.text(page).text == fixed


def test_the_file_given_back_has_the_correction_in_its_own_page(review, tmp_path):
    api = review([TEXT[0], None, TEXT[2]], docx([TEXT[0], TEXT[0], TEXT[2]]))  # a page typed twice: the same words
    session = api._session
    page = session.store.book().pages[1]
    token = next(session.store.text(page).tokens())
    api.call("edit", page, {"do": "type", "token": token.id, "text": "בלילה"})
    session.export_typed(tmp_path / "out.docx", None)
    text = typed_word.read((tmp_path / "out.docx").read_bytes()).text
    assert [part.split()[0] for part in text.split("\f")] == ["בבוקר", "בלילה", "בערב"]


def test_a_few_breaks_are_of_chapters_and_the_window_says_that_the_words_were_used(review):
    six = [[f"{line} {w}" for line in page] for w in ("אחת", "שתיים") for page in TEXT]
    api = review(six, docx([sum(six[:3], []), sum(six[3:], [])]))
    match = api.call("book_view")["typed_match"]
    assert (match["how"], match["few"], match["look"], match["ways"]) == ("text", 2, True, ["breaks"])
    assert shown(api) == six
    assert api.match_typed("breaks")["how"] == "breaks"  # still theirs to choose
    assert api.match_typed("text")["how"] == "text" and shown(api) == six


@pytest.mark.parametrize("how", ["break", "blue"])
def test_a_break_that_was_left_out_does_not_put_two_pages_on_one_image(review, how):
    five = [[f"{line} {w}" for line in page] for w in ("אחת", "שתיים") for page in TEXT][:5]
    api = review(five, docx([five[0], five[1] + five[2], *five[3:]], how))
    match = api.call("book_view")["typed_match"]
    assert (match["how"], match["few"], match["look"]) == ("text", 4, True)
    assert shown(api) == five


def test_a_file_without_breaks_is_cut_by_the_marks_and_then_by_the_words(review):
    api = review(TEXT, docx(TEXT, "blue"))
    assert api.call("book_view")["typed_match"]["how"] == "marks" and shown(api) == TEXT


def test_a_file_without_breaks_or_marks_is_cut_by_the_words(review):
    api = review(TEXT, docx(TEXT, "none"))
    match = api.call("book_view")["typed_match"]
    assert (match["how"], match["look"]) == ("text", False) and shown(api) == TEXT


def test_an_image_nobody_could_read_gets_the_text_between_its_neighbours_and_is_named(review):
    api = review([TEXT[0], None, TEXT[2]], docx(TEXT, "none"))
    match = api.call("book_view")["typed_match"]
    assert (match["how"], match["look"], match["empty"], match["unsure"]) == ("text", True, 0, [2, 3])
    assert shown(api) == TEXT


def test_an_image_with_text_that_nobody_typed_is_told_and_a_blank_one_is_not(review):
    extra = ["הקדמה שלא הוקלדה כי היא איננה חלק מן הסיפור", "ועוד שורה שלמה שאין לה זכר בקובץ"]
    api = review([TEXT[0], extra, TEXT[1], TEXT[2]], docx(TEXT, "none"))
    match = api.call("book_view")["typed_match"]
    assert (match["look"], match["empty"], match["unsure"]) == (True, 1, [])
    assert shown(api) == [TEXT[0], extra, TEXT[1], TEXT[2]]


def test_a_blank_image_in_a_continuous_text_asks_for_nothing(review):
    api = review([TEXT[0], None, TEXT[1], TEXT[2]], docx(TEXT, "none"))
    match = api.call("book_view")["typed_match"]
    assert (match["look"], match["empty"], match["unsure"]) == (False, 1, [])
    assert [shown(api)[k] for k in (0, 2, 3)] == TEXT


def test_the_proofreader_says_with_which_word_an_image_starts(review):
    api = review([TEXT[0], [TEXT[1][0]], TEXT[2]], docx(TEXT, "none"))  # the second half of image 2 was not read
    session = api._session
    pages = session.store.book().pages
    table = api.match_typed()
    assert table["look"] and table["unsure"] == [3] and [row["unsure"] for row in table["rows"]] == [False, False, True]
    assert [row["pick"] for row in table["rows"]] == [False, True, True]
    around = api.match_typed("around", pages[2])
    assert not around["before"] and not around["after"]
    at = next(place for place, word in around["words"] if word == "בערב")
    table = api.match_typed("start", pages[2], at)
    assert (table["unsure"], table["look"]) == ([], False)
    assert shown(api)[2] == TEXT[2]
    assert session.store.transcription(pages[1])[0].split() == " ".join(TEXT[1]).split()
    assert api.match_typed("start", pages[2], at + 1) == {"error": "bad_change"}  # in the middle of a word
    assert api.match_typed("start", pages[1], at) == {"error": "bad_change"}  # the next image starts there
    assert api.match_typed("around", "p9999") == {"error": "bad_change"}


def test_the_proofreader_says_that_an_image_has_no_typed_text_and_takes_it_back(review):
    api = review(TEXT, docx(TEXT, "none"))
    session = api._session
    pages = session.store.book().pages
    at = api.match_typed("around", pages[1])["start"]
    table = api.match_typed("none", pages[1])
    assert table["rows"][1]["typed"] == "" and session.store.transcription(pages[1]) is None
    assert session.store.transcription(pages[0])[0].split() == " ".join(TEXT[0] + TEXT[1]).split()
    api.match_typed("start", pages[1], at)
    assert [session.store.transcription(p)[0].split() for p in pages] == [" ".join(page).split() for page in TEXT]
    api.match_typed("none", pages[0])  # the text has to start somewhere: on the next image
    assert session.store.transcription(pages[1])[0].startswith(TEXT[0][0])
    api.match_typed("start", pages[1], at)
    assert [session.store.transcription(p)[0].split() for p in pages] == [" ".join(page).split() for page in TEXT]


def test_a_start_is_not_moved_on_a_finished_page(review):
    api = review(TEXT, docx(TEXT, "none"))
    session = api._session
    pages = session.store.book().pages
    session.store.change_page(pages[1], state="done")
    assert api.match_typed("none", pages[2]) == {"error": "typed_finished"}
    assert [session.store.transcription(p)[0].split() for p in pages] == [" ".join(page).split() for page in TEXT]


def test_endnotes_are_on_the_image_that_prints_them_and_a_correction_there_goes_into_the_note(review, tmp_path):
    import io
    import zipfile

    notes = ["ראו בספר המפות הישן של הנמל", "כך נהגו הדייגים בכל ערב חג"]
    refer = "".join(f'<w:p><w:pPr><w:bidi/></w:pPr>{"".join(run(line + " ") for line in page)}'
                    + (f'<w:r><w:footnoteReference w:id="{n}"/></w:r>' if n < 3 else "") + "</w:p>" for n, page in enumerate(TEXT, 1))
    foot = "".join(f'<w:footnote w:id="{n}"><w:p>{run(note)}</w:p></w:footnote>' for n, note in enumerate(notes, 1))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", XML + f"<w:document {NS}><w:body>{refer}<w:sectPr/></w:body></w:document>")
        archive.writestr("word/footnotes.xml", XML + f"<w:footnotes {NS}>{foot}</w:footnotes>")
    api = review([*TEXT, notes], out.getvalue())
    session = api._session
    pages = session.store.book().pages
    assert shown(api) == [*TEXT, notes] and marks(api) == [0, 0, 0, 0]
    assert not api.call("book_view")["typed_match"]["look"]
    token = next(t for t in session.store.text(pages[3]).tokens() if t.text == "הדייגים")
    api.call("edit", pages[3], {"do": "type", "token": token.id, "text": "המלחים"})
    session.export_typed(tmp_path / "out.docx", None)
    given = typed_word.read((tmp_path / "out.docx").read_bytes())
    assert [note.text.strip() for note in given.notes] == [notes[0], notes[1].replace("הדייגים", "המלחים")]


def test_a_typed_page_number_stays_on_the_image_that_has_it(review, monkeypatch):
    read = ByImage.read

    def with_number(self, job, cancel):
        found = read(self, job, cancel)
        found.lines[-1].kind = "page_number"
        return found

    monkeypatch.setattr(ByImage, "read", with_number)
    numbered = [[*page, str(470 + n)] for n, page in enumerate(TEXT)]
    api = review(numbered, docx(numbered, "none"))
    store = api._session.store
    assert [store.transcription(p)[0].split() for p in store.book().pages] == [" ".join(page).split() for page in numbered]


def test_an_image_read_after_the_text_was_laid_is_compared_then(review):
    images = [TEXT[0], None, TEXT[2]]
    api = review(images, docx(TEXT))
    images[1] = ["בצהריים הגיעו אל האי ומצאו אבן עמוקה", TEXT[1][1]]
    page = api._session.store.book().pages[1]
    api.call("read_again", page, "heocr")
    wait_for(lambda: any(r.status == "ok" for r in api._session.store.readings(page).values()))
    wait_for(lambda: api._session.store.text(page).readings)
    marked = [(t.text, t.why) for t in api._session.store.text(page).tokens() if t.mark == "strong"]
    assert shown(api) == TEXT and marked == [("באר", "transcription")]


def test_breaks_are_read_where_word_has_them_and_nowhere_else():
    assert typed_word.read(docx(TEXT, "none")).text.count("\f") == 0
    for how in ("break", "section", "before"):
        assert typed_word.read(docx(TEXT, how)).text.count("\f") == 2, how
    xml = ('<w:p><w:pPr><w:pageBreakBefore w:val="0"/></w:pPr><w:r><w:lastRenderedPageBreak/><w:t>אחת</w:t></w:r></w:p>'
           '<w:p><w:pPr><w:sectPr/></w:pPr></w:p><w:p><w:r><w:t>שתיים</w:t></w:r></w:p>'
           '<w:sectPr><w:type w:val="continuous"/></w:sectPr>')
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", XML + f"<w:document {NS}><w:body>{xml}</w:body></w:document>")
    assert "\f" not in typed_word.read(out.getvalue()).text


def test_a_blank_page_in_the_file_is_kept_only_when_it_makes_the_number_right():
    text = "א ב\n\n\f\f\n\nג ד\n\f"
    assert [text[a:b] for a, b in typed_pages.cut(text, None, 3)] == ["א ב", "", "ג ד"]
    assert [text[a:b] for a, b in typed_pages.cut(text, None, 2)] == ["א ב", "ג ד"]


def test_as_many_breaks_as_images_but_the_words_say_otherwise_is_asked_about(review):
    api = review([COVER, *TEXT], docx([*TEXT, ["עוד עמוד שאין לו תמונה"]]))
    assert api.call("book_view")["typed_match"]["look"] is True


def test_a_move_keeps_the_order_and_can_be_undone():
    for match, parts_ in (([0, 1, 2], 3), ([None, 0, 1, 2], 3), ([0, 2], 3), ([0, None, 1, 2], 4)):
        for image in range(len(match)):
            for by in (1, -1):
                there = typed_pages.shift(match, image, by, parts_)
                assert len(there) == len(match)
                assert [p for p in there if p is not None] == sorted({p for p in there if p is not None})
    for image in range(3):
        assert typed_pages.shift(typed_pages.shift([0, 1, 2], image, 1, 3), image, -1, 3) == [0, 1, 2]
    assert typed_pages.shift([0, 1], 1, -1, 3) == [0, 2]  # the image of the second page is missing
    assert typed_pages.shift([0, 2], 1, 1, 3) == [0, 1]


def test_nothing_is_moved_in_a_book_without_a_typed_file(tmp_path):
    store = intake.create_book([scans(tmp_path / "in", 1) / "1.png"], tmp_path, "ספר")
    session = Session(store, Settings(), parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: [])))
    try:
        assert session.typed_match() is None and session.typed_table() is None
        with pytest.raises(PartError):
            session.match_typed("text")
    finally:
        session.close()


def test_an_image_that_was_read_and_is_empty_is_not_waited_for(review):
    """A blank cover has nothing to match: loading the file again would not help. One that no reader has answered may still match."""
    api = review([None, *TEXT], docx(TEXT, "none"))
    session, pages = api._session, api._session.store.book().pages
    report = session._without_reading(pages, set(pages[1:]))
    assert report == {"unread": [], "blank": [pages[0]]}
    readings, session.store.readings = session.store.readings, lambda page: {} if page == pages[0] else readings(page)
    try:
        assert session._without_reading(pages, set(pages[1:])) == {"unread": [pages[0]], "blank": []}
    finally:
        session.store.readings = readings
