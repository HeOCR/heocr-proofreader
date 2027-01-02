"""The numbers that Word itself puts before a list's paragraphs are compared with the print and never written. Invented words only."""

import io
import zipfile

import pytest

from heocr_proofreader import imported, typed_word
from heocr_proofreader.typed_numbers import Numbering, shown
from test_imported import page
from typed_fixture import NS, XML, run


def level(at, form="decimal", text=None, more="", start=1):
    return (f'<w:lvl w:ilvl="{at}"><w:start w:val="{start}"/><w:numFmt w:val="{form}"/>{more}'
            f'<w:lvlText w:val="{f"%{at + 1}." if text is None else text}"/></w:lvl>')


def abstract(ident, *levels, more=""):
    return f'<w:abstractNum w:abstractNumId="{ident}">{more}{"".join(levels)}</w:abstractNum>'


def num(ident, of, more=""):
    return f'<w:num w:numId="{ident}"><w:abstractNumId w:val="{of}"/>{more}</w:num>'


def numbering(*parts):
    return XML + f'<w:numbering {NS}>{"".join(parts)}</w:numbering>'


def styles(*parts):
    return XML + f'<w:styles {NS}>{"".join(parts)}</w:styles>'


def item(text, ident="1", at=0, before="", runs=None):
    inside = f'<w:numPr><w:ilvl w:val="{at}"/><w:numId w:val="{ident}"/></w:numPr>' if ident is not None else ""
    return f"<w:p><w:pPr>{before}{inside}<w:bidi/></w:pPr>{run(text) if runs is None else runs}</w:p>"


def word_file(body, lists=None, style=""):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", XML + f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        if lists:
            archive.writestr("word/numbering.xml", lists)
        if style:
            archive.writestr("word/styles.xml", style)
    return out.getvalue()


def lines(*args):
    return typed_word.read(word_file(*args)).text.split("\n\n")


PLAIN = numbering(abstract("0", level(0), level(1, "hebrew1", "%2)"), level(2, text="%1.%2.%3")), num("1", "0"), num("2", "0"))


def test_each_paragraph_has_the_number_that_word_shows():
    assert lines(item("ים") + item("חוף") + item("פתיחה", None) + item("סירה"), PLAIN) == ["1. ים", "2. חוף", "פתיחה", "3. סירה"]


def test_levels_begin_again_under_the_one_above():
    body = item("א") + item("ב", at=1) + item("ג", at=1) + item("ד", at=2) + item("ה") + item("ו", at=1)
    assert lines(body, PLAIN) == ["1. א", "א) ב", "ב) ג", "1.ב.1 ד", "2. ה", "א) ו"]


def test_a_level_that_never_begins_again_and_one_that_does_only_after_the_first():
    never = numbering(abstract("0", level(0), level(1, more='<w:lvlRestart w:val="0"/>')), num("1", "0"))
    assert lines(item("א") + item("ב", at=1) + item("ג") + item("ד", at=1), never) == ["1. א", "1. ב", "2. ג", "2. ד"]
    first = numbering(abstract("0", level(0), level(1), level(2, more='<w:lvlRestart w:val="1"/>')), num("1", "0"))
    body = item("א") + item("ב", at=1) + item("ג", at=2) + item("ד", at=1) + item("ה", at=2) + item("ו") + item("ז", at=1) + item("ח", at=2)
    assert lines(body, first) == ["1. א", "1. ב", "1. ג", "2. ד", "2. ה", "2. ו", "1. ז", "1. ח"]


def test_lists_of_one_kind_go_on_from_one_another_until_one_begins_again():
    assert lines(item("א") + item("ב", "2"), PLAIN) == ["1. א", "2. ב"]
    again = numbering(abstract("0", level(0)), num("1", "0"),
                      num("2", "0", '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="5"/></w:lvlOverride>'))
    assert lines(item("א") + item("ב") + item("ג", "2") + item("ד", "2"), again) == ["1. א", "2. ב", "5. ג", "6. ד"]
    other = numbering(abstract("0", level(0)), num("1", "0", f'<w:lvlOverride w:ilvl="0">{level(0, "upperRoman", "(%1)", start=4)}</w:lvlOverride>'))
    assert lines(item("א") + item("ב"), other) == ["(IV) א", "(V) ב"]


def test_a_list_that_a_style_gives_and_one_that_the_paragraph_leaves():
    style = styles('<w:style w:type="paragraph" w:styleId="Item"><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>',
                   '<w:style w:type="paragraph" w:styleId="Sub"><w:basedOn w:val="Item"/></w:style>')
    lists = numbering(abstract("0", level(0), level(1, "lowerLetter", "%2.", '<w:pStyle w:val="Sub"/>')), num("1", "0"))
    body = (item("א", None, before='<w:pStyle w:val="Item"/>') + item("ב", None, before='<w:pStyle w:val="Sub"/>')
            + item("ג", "0", before='<w:pStyle w:val="Item"/>') + item("ד", None, before='<w:pStyle w:val="Item"/>'))
    assert lines(body, lists, style) == ["1. א", "a. ב", "ג", "2. ד"]


def test_what_word_does_not_show_has_no_number_and_is_not_counted():
    hidden = '<w:r><w:rPr><w:vanish/></w:rPr><w:t>סוד</w:t></w:r>'
    gone = item("", before="", runs='<w:del w:id="1"><w:r><w:delText>היה</w:delText></w:r></w:del>').replace(
        "<w:bidi/>", '<w:bidi/><w:rPr><w:del w:id="2"/></w:rPr>')
    was = item("פתיחה", None).replace("<w:bidi/>", '<w:bidi/><w:pPrChange w:id="3"><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:pPrChange>')
    found = lines(item("א") + item("", runs=hidden) + gone + was + item("ב"), PLAIN)
    assert [line for line in found if line] == ["1. א", "פתיחה", "2. ב"]


def test_bullets_and_unknown_ways_of_counting_give_nothing():
    lists = numbering(abstract("0", level(0, "bullet", "•")), abstract("1", level(0, "ordinalText")), num("1", "0"), num("2", "1"))
    assert lines(item("א") + item("ב", "2") + item("ג", "9"), lists) == ["א", "ב", "ג"]


@pytest.mark.parametrize("number, form, said", [
    (1, "hebrew1", "א"), (10, "hebrew1", "י"), (11, "hebrew1", "יא"), (15, "hebrew1", "טו"), (16, "hebrew1", "טז"), (30, "hebrew1", "ל"),
    (115, "hebrew1", "קטו"), (11, "hebrew2", "כ"), (23, "hebrew2", None), (4, "lowerRoman", "iv"), (49, "upperRoman", "XLIX"),
    (28, "lowerLetter", "bb"), (3, "upperLetter", "C"), (7, "decimalZero", "07"), (3, "chicago", None)])
def test_formats(number, form, said):
    assert shown(number, form) == said


def test_damaged_lists_give_no_number():
    assert Numbering("<w:num w:numId='x'>", "<w:style>").next("", "1", 0) == ""
    assert lines(item("א"), numbering(num("1", "7"))) == ["א"]


def test_a_page_starts_with_the_number_and_a_note_after_it():
    blue = '<w:r><w:rPr><w:highlight w:val="cyan"/></w:rPr><w:t>בוקר</w:t></w:r>' + run(" טוב")
    typed = typed_word.read(word_file(item("א") + item("", runs=blue), PLAIN))
    assert typed.text[typed.marks[0]:] == "2. בוקר טוב"
    page_break = '<w:r><w:br w:type="page"/></w:r>'
    assert typed_word.read(word_file(item("א") + item("", runs=page_break + run("ב")), PLAIN)).text == "1. א\n\n\f2. ב"


ROWS = ("פתח דבר קצר", "1. בוקר טוב לכל הדייגים", "2. שעל החוף הצפוני", "3. והרוח שקטה מאוד", "כך נגמר הסיפור", "ואין לו המשך")


def book():
    return word_file(item("פתח דבר קצר", None) + "".join(item(row[3:]) for row in ROWS[1:4]) + "".join(item(row, None) for row in ROWS[4:]), PLAIN)


def test_printed_numbers_that_word_makes_are_no_difference():
    typed = typed_word.read(book())
    assert [t.text for t in imported.apply(page(*ROWS), typed.text).tokens() if t.mark] == []
    wrong = imported.apply(page(*[row.replace("3.", "5.") for row in ROWS]), typed.text)
    assert [(t.text, t.choices[1].text) for t in wrong.tokens() if t.mark] == [("3.", "5.")]


def test_a_number_is_never_written_into_the_file():
    data = book()
    typed = typed_word.read(data)
    at = typed.text.index("2. ")
    assert typed.places[at:at + 3] == [None] * 3
    assert typed_word.word_edits(typed.places[at:at + 2], "2.", "4.") == []
    assert typed_word.delete_word(typed.places[at:at + 2], typed.places[at + 2]) == []
    added = typed_word.insert_words(typed.places[at:at + 2], typed.places[at + 3:at + 6], ["עוד"])
    assert "2. עוד שעל" in typed_word.read(typed_word.patched(data, added)).text
    assert typed_word.patched(data, []) == data or typed_word.read(typed_word.patched(data, [])).text == typed.text


def test_a_corrected_number_is_said_to_be_left_for_word(tmp_path):
    from support import all_read, open_madeup, wait_for
    from typed_fixture import parts_of, typed_file

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in parts_of(typed_file()).items():
            if name == "word/document.xml":
                text = content.decode("utf-8")
                spot = text.index("<w:bidi/>", text.index("הספינה"))
                content = (text[:spot] + '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>' + text[spot:]).encode("utf-8")
            if name != "word/numbering.xml":
                archive.writestr(name, content)
        archive.writestr("word/numbering.xml", PLAIN)
    data = out.getvalue()
    session = open_madeup(tmp_path, services=False)
    try:
        session.read_all()
        wait_for(lambda: all_read(session, 2))
        typed = typed_word.read(data)
        session.import_transcription(typed.text, typed=typed, typed_file=data)
        first = session.store.book().pages[0]
        session.show(first)
        session.edit(first, {"do": "delete", "token": next(t.id for t in session.store.text(first).tokens() if t.text == "1.")})
        target = tmp_path / "copy.docx"
        assert session.export_typed(target, None)["unwritten"] == 1
        assert typed_word.read(target.read_bytes()).text == typed.text
    finally:
        session.close()
