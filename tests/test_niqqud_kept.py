"""The marks on the page and no others: a partly pointed book, and one whose print has pointing errors, keep exactly the niqqud that
was read or typed. Nothing in the app adds a mark nobody read, completes a word, or corrects one."""

import random
import re
import unicodedata
import zipfile
from collections import Counter

from heocr_proofreader import typed_word
from heocr_proofreader.deciding import decide
from heocr_proofreader.model import Weights, reading_from_text
from support import all_read, open_madeup, wait_for
from typed_fixture import typed_file

LETTERS = "אבגדהוזחטיכלמנסעפצקרשת"
MARKS = [chr(c) for c in (*range(0x5B0, 0x5BD), 0x5BD, 0x5BF, 0x5C1, 0x5C2, 0x5C7)]
POINTED = re.compile("[א-ת\u05b0-\u05bd\u05bf\u05c1\u05c2\u05c7]+")


def pointing(rng, letters):
    """The letters with marks at random: some bare, some with two or three, most of them wrong in any grammar."""
    return "".join(letter + "".join(rng.sample(MARKS, rng.choice([0, 0, 1, 1, 2, 3]))) for letter in letters)


def bare(word):
    return "".join(c for c in word if "א" <= c <= "ת")


def by_letter(word):
    """Each letter with its set of marks: the order in which they are stored is not seen in print."""
    found = []
    for char in unicodedata.normalize("NFD", word):
        if "א" <= char <= "ת":
            found.append((char, set()))
        elif found and unicodedata.combining(char):
            found[-1][1].add(char)
    return found


def test_a_draft_has_only_marks_that_a_reader_saw_and_a_difference_between_readers_is_marked():
    rng = random.Random(11)
    alike = differ = 0
    for _ in range(60):
        words = ["".join(rng.choices(LETTERS, k=rng.randint(3, 7))) for _ in range(5)]
        one = [pointing(rng, word) for word in words]
        two = [word if rng.random() < .5 else rng.choice([pointing(rng, bare(word)), bare(word)]) for word in one]
        readings = {"heocr": reading_from_text(" ".join(one), "heocr", "heocr"),
                    "gemini": reading_from_text(" ".join(two), "gemini", "gemini")}
        for print in ("pointed", "old", "unknown", "modern"):
            tokens = [t for t in decide("p0001", readings, print, Weights()).tokens() if t.text]
            assert [bare(t.text) for t in tokens] == words
            for token, a, b in zip(tokens, one, two):
                if by_letter(a) == by_letter(b):
                    alike += 1
                    assert by_letter(token.text) == by_letter(a)
                else:
                    differ += 1
                    assert token.mark, (print, a, b, token.text)
                for (_, shown), (_, first), (_, second) in zip(by_letter(token.text), by_letter(a), by_letter(b)):
                    assert shown <= first | second
    assert alike > 100 and differ > 100


def test_words_typed_and_replaced_keep_their_marks_through_a_new_draft_and_the_exports(tmp_path):
    rng = random.Random(12)
    session = open_madeup(tmp_path, services=False, print="pointed")
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        session.replace_words("הדגל", "הַדְגֵלִ", None)  # the last mark is a slip of the printer's
        typed = {}
        pages = session.store.book().pages
        for page in pages:
            for line in session.store.text(page).lines:
                for token in line.tokens:
                    if line.kind == "text" and token.by != "user" and re.fullmatch("[א-ת]{3,}", token.text):
                        typed[page, token.id] = pointing(rng, token.text)
                        session.edit(page, {"do": "type", "token": token.id, "text": typed[page, token.id]})
        session.set_book(print="old")
        session.set_book(print="pointed")
        shown = {(page, token.id): token.text for page in pages for token in session.store.text(page).tokens()}
        assert typed and {place: shown[place] for place in typed} == typed
        assert any("הַדְגֵלִ" in text for text in shown.values())
        for name, options in {"ready": {"preset": "proofreading-ready"}, "layout": {"preserve_lines": True},
                              "ben-yehuda": {"preset": "ben-yehuda"}}.items():
            target = tmp_path / f"{name}.docx"
            session.export(target, **options)
            with zipfile.ZipFile(target) as file:
                body = file.read("word/document.xml").decode("utf-8")
            body = re.sub(r"</w:p>|<w:(?:br|tab)[ />]", "<w:t> <", body)  # paragraphs and line breaks part the words
            text = "".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)", body))
            out = Counter(str(by_letter(word)) for word in POINTED.findall(text))
            missing = [word for word in typed.values() if not out[str(by_letter(word))]]
            assert missing == [], name
    finally:
        session.close()


def test_a_typed_file_with_its_own_pointing_comes_in_and_goes_back_unchanged(tmp_path):
    rng = random.Random(13)
    source = tmp_path / "typed.docx"
    source.write_bytes(typed_file())
    data = _with_pointing(rng, source)
    typed = typed_word.read(data)
    session = open_madeup(tmp_path / "books", services=False, print="pointed")
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        session.import_transcription(typed.text, typed=typed, typed_file=data)
        wait_for(lambda: not session.book_view().get("laying"))
        shown = Counter(word for page in session.store.book().pages for token in session.store.text(page).tokens()
                        for word in POINTED.findall(token.text))
        theirs = Counter(word for word in POINTED.findall(typed.text) if word != bare(word))
        assert len(theirs) > 40 and not theirs - shown
        result = session.export_typed(tmp_path / "back.docx", tmp_path / "changes.csv", "csv")
        assert result["rows"] == 0
        with zipfile.ZipFile(tmp_path / "back.docx") as back, zipfile.ZipFile(source) as before:
            assert back.read("word/document.xml") == before.read("word/document.xml")
    finally:
        session.close()


def _with_pointing(rng, path):
    """The invented typed file with every longer word pointed at random, as a print full of pointing errors would be typed."""
    with zipfile.ZipFile(path) as file:
        files = {name: file.read(name) for name in file.namelist()}
    body = files["word/document.xml"].decode("utf-8")
    body = re.sub(r"(<w:t(?: [^>]*)?>)([^<]*)", lambda m: m[1] + re.sub(
        "(?<![א-ת\u05b0-\u05c7])[א-ת]{4,}(?![א-ת\u05b0-\u05c7])", lambda w: pointing(rng, w.group()), m[2]), body)
    files["word/document.xml"] = body.encode("utf-8")
    with zipfile.ZipFile(path, "w") as file:
        for name, content in files.items():
            file.writestr(name, content)
    return path.read_bytes()
