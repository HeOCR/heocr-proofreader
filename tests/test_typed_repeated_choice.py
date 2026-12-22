"""A choice made once counts for the same doubtful word on every page: also in the typed file given back, and its list of changes."""

from copy import deepcopy

from heocr_proofreader import typed_word
from heocr_proofreader.imported import SKIP_KINDS
from support import open_madeup
from test_typed_word import review
from typed_fixture import typed_file


def test_a_choice_repeated_from_another_page_is_in_the_file_and_the_list_as_the_window_shows_it(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        review(session, typed_file())
        first = next(t for t in session.store.text("p0001r").tokens() if t.text == "הסלעים.")
        text = session.store.text("p0002")  # the same doubtful word on another page, not done yet
        again = next(t for line in text.lines if line.kind not in SKIP_KINDS for t in line.tokens if t.text and t.by != "user" and not t.mark)
        again.text, again.choices, again.mark, again.why = first.text, deepcopy(first.choices), first.mark, first.why
        session.store.save_text(text)
        session.show("p0001r")
        session.edit("p0001r", {"do": "choose", "token": first.id, "choice": 1})
        shown = next(t["text"] for line in session.page_view("p0002")["text"]["lines"] for t in line["tokens"] if t["id"] == again.id)
        assert shown == "הסלעיס."
        assert shown in [row["text"] for row in session.review_changes()["rows"] if row["page"] == 3]
        session.export_typed(tmp_path / "מתוקן.docx", None)
    finally:
        session.close()
    assert typed_word.read((tmp_path / "מתוקן.docx").read_bytes()).text.count(shown) == 2  # both pages
