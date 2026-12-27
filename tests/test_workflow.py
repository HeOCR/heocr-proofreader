"""The made-up book through all the parts, as a proofreader would go. Every part's PR keeps this file green and unchanged."""

import json
import zipfile

from heocr_proofreader import donation
from heocr_proofreader.parts import PartError
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from support import MADEUP, PAGES, Canned, all_read, open_madeup, parts, truth, wait_for


def words(session, page):
    return [t.text for t in session.store.text(page).tokens() if t.text]


def test_from_scans_to_word(tmp_path):
    session = open_madeup(tmp_path / "books", Settings(consent="yes", consent_version=CONSENT_VERSION), ("heocr", "gemini", "claude"), public_domain="yes", scan_from="ארכיון לדוגמה")
    try:
        assert session.store.book().pages == PAGES  # the spread's right page first
        session.show(PAGES[0])
        wait_for(lambda: all_read(session, 4))
        wait_for(lambda: not session.page_view(PAGES[2])["busy"])

        view = session.page_view(PAGES[1])
        assert {r["reader"]: r["status"] for r in view["readings"]} == {"heocr": "ok", "heocr-n2": "ok", "gemini": "ok", "claude": "refused"}
        assert view["page"]["state"] == "ready" and view["page"]["width"] > 500
        assert session.book_view()["spent_usd"] > 0

        # Gemini "corrected" a printing error: the place is marked, what is printed can be chosen, and the scan shows where
        place = next(t for t in session.store.text(PAGES[1]).tokens() if any(c.text == "והגדןל" for c in t.choices))
        assert place.mark and place.box is not None
        choice = [c.text for c in place.choices].index("והגדןל")
        view = session.edit(PAGES[1], {"do": "choose", "token": place.id, "choice": choice})
        assert "והגדןל" in words(session, PAGES[1]) and view["page"]["state"] == "open" and view["undo"]

        # the proofreader goes from place to place with one key, until nothing is left
        at, seen = {"page": PAGES[0], "token": None}, 0
        while at := session.next_place(at["page"], at["token"]):
            session.edit(at["page"], {"do": "confirm", "token": at["token"]})
            seen += 1
        assert seen and session.next_place(PAGES[0]) is None

        assert session.done(PAGES[0]) == PAGES[1] and session.done(PAGES[1]) == PAGES[2] and session.done(PAGES[2]) is None
        assert donation.waiting() == 3 and session.store.weights().letters

        target = tmp_path / "book.docx"
        report = session.export(target)
        assert report == {"pages": 3, "undone": [], "strong": 0}
        with zipfile.ZipFile(target) as z:
            body = z.read("word/document.xml").decode("utf-8")
        assert "והגדןל" in body and body.index("הספינה") < body.index("המסחר")
    finally:
        session.close()


def test_without_keys_and_without_consent(tmp_path):
    session = open_madeup(tmp_path, families=("heocr",), services=False, public_domain="yes")
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        wait_for(lambda: all(session.store.page(p).state == "ready" for p in PAGES))
        session.done(PAGES[0])
        assert donation.waiting() == 0 and session.store.spent() == 0
        session.export(tmp_path / "a.docx")
    finally:
        session.close()


def test_a_book_that_is_not_free_is_never_donated(tmp_path):
    for state in ("no", "unknown"):
        session = open_madeup(tmp_path / state, Settings(consent="yes", consent_version=CONSENT_VERSION), public_domain=state)
        try:
            session.show(PAGES[0])
            wait_for(lambda: session.store.page(PAGES[0]).state == "ready")
            session.done(PAGES[0])
            assert donation.waiting() == 0
        finally:
            session.close()


def test_the_cap_stops_the_services(tmp_path):
    session = open_madeup(tmp_path, families=("heocr", "gemini", "claude"), cap_usd=0.02)
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        assert session.store.spent() == 0 and "gemini" not in session.store.readings(PAGES[0])
        session.set_book(cap_usd=5.0)
        wait_for(lambda: all_read(session, 4))
        assert 0 < session.store.spent() < 5.0
    finally:
        session.close()


def test_an_answer_that_comes_late_leaves_the_proofreaders_words(tmp_path):
    from heocr_proofreader import intake
    from heocr_proofreader.workflow import Session

    late = Canned("gemini", "gemini", True, seconds=1.5)
    store = intake.create_book([MADEUP / "scans" / "2.png"], tmp_path)
    store.change_book(families=["heocr", "gemini"])
    page = store.book().pages[0]
    # the poem is p0002 in the made-up book; here it is the only page
    import support
    late.read = lambda job, cancel: (cancel.wait(1.5), support.canned("gemini", "p0002"))[1]
    local = Canned("heocr-n2", "heocr")
    local.read = lambda job, cancel: support.canned("heocr-n2", "p0002")
    from types import SimpleNamespace
    session = Session(store, Settings(), parts=parts(reading=SimpleNamespace(local_readers=lambda: [local]), services=SimpleNamespace(service_readers=lambda: [late])))
    try:
        session.show(page)
        wait_for(lambda: store.page(page).state == "ready")
        token = next(store.text(page).tokens())
        session.edit(page, {"do": "type", "token": token.id, "text": "מילה-שלי"})
        session.edit(page, {"do": "note", "token": None, "text": "לבדוק בסוף"})
        wait_for(lambda: len(store.readings(page)) == 2)
        wait_for(lambda: not session.page_view(page)["busy"])
        assert "מילה-שלי" in words(session, page) and len(store.text(page).notes) == 1
    finally:
        session.close()


def test_pasted_text_stands_in_for_the_api(tmp_path):
    session = open_madeup(tmp_path)
    try:
        text = "\n".join(line.text for line in truth()[PAGES[0]])
        session.paste(text, PAGES[0])
        session.set_book(families=["heocr", "gemini"])
        session.read_all()
        wait_for(lambda: all("gemini" in session.store.readings(p) for p in PAGES[1:]) and len(session.store.readings(PAGES[0])) == 3)
        assert sorted(session.store.readings(PAGES[0])) == ["gemini-pasted", "heocr", "heocr-n2"]
        session.set_book(api_despite_paste=True)
        wait_for(lambda: "gemini" in session.store.readings(PAGES[0]))
    finally:
        session.close()


def test_a_whole_book_is_pasted_only_after_reading(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.close()  # nothing more is read, and what was being read is done
        for p in PAGES:
            for f in (session.store.page_folder(p) / "readings").glob("*.json"):
                f.unlink()
        try:
            session.paste((MADEUP / "pasted-book.txt").read_text("utf-8"))
            raise AssertionError("it needs heocr's readings")
        except PartError as e:
            assert e.code == "read_first"
        assert len(list((session.store.folder / "pasted").iterdir())) == 1  # the text is kept all the same
    finally:
        session.close()


def test_undo_goes_back_one_change(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.show(PAGES[0])
        wait_for(lambda: len(session.store.readings(PAGES[0])) == 2 and not session.page_view(PAGES[0])["busy"])
        before = words(session, PAGES[0])
        token = next(session.store.text(PAGES[0]).tokens())
        session.edit(PAGES[0], {"do": "type", "token": token.id, "text": "אחרת"})
        assert words(session, PAGES[0]) != before
        session.edit(PAGES[0], {"do": "undo"})
        assert words(session, PAGES[0]) == before
        log = (session.store.page_folder(PAGES[0]) / "log.jsonl").read_text("utf-8").splitlines()
        assert [json.loads(x)["do"] for x in log] == ["type", "undo"]
    finally:
        session.close()


def test_an_answer_for_the_old_cut_is_thrown_away(tmp_path):
    from types import SimpleNamespace

    from heocr_proofreader import intake
    from heocr_proofreader.workflow import Session
    from support import canned

    store = intake.create_book([MADEUP / "scans" / "1.png"], tmp_path)
    slow, seen = Canned("heocr", "heocr"), []

    def read(job, cancel):
        seen.append(job.page)
        cancel.wait(0.6 if len(seen) == 1 else 0)
        return canned("heocr", "p0001r" if len(seen) == 1 else "p0001l")

    slow.read = read
    session = Session(store, Settings(), parts=parts(reading=SimpleNamespace(local_readers=lambda: [slow]), services=SimpleNamespace(service_readers=lambda: [])))
    try:
        wait_for(lambda: seen)
        first = store.book().pages[0]
        assert session.set_split(0, 0.45) == store.book().pages  # the same ids, another cut
        wait_for(lambda: first in store.readings(first) or "heocr" in store.readings(first))
        assert store.readings(first)["heocr"].lines == canned("heocr", "p0001l").lines  # not the answer for the old cut
        assert store.readings(first)["heocr"].page == first
    finally:
        session.close()


def test_consent_taken_back_empties_the_line_at_once(tmp_path):
    from heocr_proofreader.workflow import set_consent

    settings = Settings(consent="yes", consent_version=CONSENT_VERSION)
    session = open_madeup(tmp_path, settings, public_domain="yes", services=False)
    try:
        session.show(PAGES[0])
        wait_for(lambda: session.store.page(PAGES[0]).state == "ready")
        session.done(PAGES[0])
        assert donation.waiting() == 1
        set_consent(settings, "no", session.parts)
        assert donation.waiting() == 0 and Settings.read().consent == "no"
    finally:
        session.close()


def test_readings_that_would_fit_wait_for_the_ones_being_made(tmp_path):
    """Three pages are asked at once, each may cost 0.03, and the cap has room for one such sum at a time: all are read in the end."""
    session = open_madeup(tmp_path, families=("heocr", "gemini"), cap_usd=0.055)
    try:
        session.read_all()
        wait_for(lambda: all("gemini" in session.store.readings(p) for p in PAGES))
        assert session.store.spent() <= 0.055
    finally:
        session.close()


def test_a_yes_to_older_words_is_asked_for_again():
    from heocr_proofreader.workflow import set_consent

    settings = Settings()
    set_consent(settings, "yes")
    assert Settings.read().consent == "yes"
    settings.consent_version = 0
    settings.save()
    assert Settings.read().consent == "unasked"


def test_only_a_title_the_proofreader_wrote_is_for_the_donation(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.set_book(public_domain="yes")
        assert session.store.book().title == "ספר לדוגמה" and session.store.book().donation_title == ""
        session.set_book(title="סיפורי הנמל")
        assert session.store.book().title == session.store.book().donation_title == "סיפורי הנמל"
    finally:
        session.close()


def test_lines_are_put_in_split_and_joined_with_undo(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        session.show(PAGES[0])
        wait_for(lambda: len(session.store.readings(PAGES[0])) == 2 and not session.page_view(PAGES[0])["busy"])
        view = session.page_view(PAGES[0])
        before, line = view["text"]["lines"], view["text"]["lines"][2]
        assert view["line_edits"]
        for change in ({"do": "insert_line", "line": line["id"], "where": "above", "text": "שורה שאבדה"},
                       {"do": "split_line", "line": line["id"], "after": line["tokens"][0]["id"]}, {"do": "join_line", "line": line["id"]}):
            after = session.edit(PAGES[0], change)["text"]["lines"]
            assert len(after) == len(before) + (-1 if change["do"] == "join_line" else 1)
            assert session.edit(PAGES[0], {"do": "undo"})["text"]["lines"] == before
    finally:
        session.close()


def test_a_page_that_nobody_could_read_is_typed_by_hand(tmp_path):
    session = open_madeup(tmp_path, services=False, local=False)  # a reading that comes in between would add its lines
    try:
        session.store.change_page(PAGES[2], state="open")
        assert session.page_view(PAGES[2])["text"] is None
        view = session.edit(PAGES[2], {"do": "insert_line", "line": None, "where": "below", "text": "השורה הראשונה"})
        view = session.edit(PAGES[2], {"do": "insert_line", "line": view["text"]["lines"][0]["id"], "where": "below", "text": "והשנייה"})
        assert [len(x["tokens"]) for x in view["text"]["lines"]] == [2, 1]
        session.edit(PAGES[2], {"do": "undo"})
        assert session.edit(PAGES[2], {"do": "undo"})["text"]["lines"] == []
        session.edit(PAGES[2], {"do": "undo"})
    finally:
        session.close()


def test_a_reference_text_is_matched_to_pages_and_only_compared(tmp_path):
    session = open_madeup(tmp_path, services=False)
    try:
        wait_for(lambda: all_read(session, 2))
        assert session.book_view()["reference"] is False
        assert session.reference_diff(PAGES[0]) == {"reference": False, "lines": [], "compared": 0}
        before = {p: sorted(session.store.readings(p)) for p in PAGES}
        report = session.import_reference((MADEUP / "pasted-book.txt").read_text("utf-8"))
        assert report["pages"] and report["unread"] == []
        assert session.book_view()["reference"] is True
        # Only compared: no new reading, no choice from it.
        assert {p: sorted(session.store.readings(p)) for p in PAGES} == before
        page = report["pages"][0]
        token = next(t for line in session.store.text(page).lines if line.kind == "text" for t in line.tokens if len(t.text) > 2)
        session.edit(page, {"do": "type", "token": token.id, "text": "שגיאהמומצאת"})
        found = session.reference_diff(page)
        assert found["reference"] is True and found["compared"] > 0
        line = next(line for line in found["lines"] if any(w == "שגיאהמומצאת" for w, _ in line["text"]))
        assert line["major"] and ["שגיאהמומצאת", "major"] in line["text"]
        # A new file replaces the old one.
        assert session.import_reference("מילים שאינן בספר כלל ועיקר")["pages"] == []
        assert session.reference_diff(page)["reference"] is False
    finally:
        session.close()
