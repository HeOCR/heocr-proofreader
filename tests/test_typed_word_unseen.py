"""What Word doesn't show is no typed text, and a text box does not cut the paragraph it hangs on. Invented words only."""

import io
import zipfile

import pytest

from heocr_proofreader import imported, typed_word
from typed_fixture import NS, XML, para, parts_of, run

BEFORE, AFTER = "שומר המגדלור ירד", " במדרגות לאט"
WHOLE = BEFORE + AFTER


def hidden(text, style="<w:vanish/>"):
    return f'<w:r><w:rPr>{style}<w:rtl/></w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def word_file(*paragraphs, styles="", footnotes="", endnotes=""):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", XML + f"<w:document {NS}><w:body>{''.join(paragraphs)}</w:body></w:document>")
        archive.writestr("word/styles.xml", XML + f"<w:styles {NS}>{styles}</w:styles>")
        for name, notes in (("footnote", footnotes), ("endnote", endnotes)):
            if notes:
                archive.writestr(f"word/{name}s.xml", XML + f"<w:{name}s {NS}>{notes}</w:{name}s>")
    return out.getvalue()


def box(*paragraphs):
    inside = f"<w:txbxContent>{''.join(paragraphs)}</w:txbxContent>"
    return (f'<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing>{inside}</w:drawing></mc:Choice>'
            f"<mc:Fallback><w:pict>{inside}</w:pict></mc:Fallback></mc:AlternateContent></w:r>")


STYLES = ('<w:style w:type="character" w:styleId="Base"><w:rPr><w:vanish/></w:rPr></w:style>'
          '<w:style w:type="character" w:styleId="Aside"><w:basedOn w:val="Base"/></w:style>'
          '<w:style w:type="character" w:styleId="Shown"><w:basedOn w:val="Base"/><w:rPr><w:vanish w:val="0"/></w:rPr></w:style>')


@pytest.mark.parametrize("middle", [
    hidden(" הערת מקליד"),
    hidden(" הערת מקליד", '<w:rStyle w:val="Aside"/>'),
    f'<w:moveFrom w:id="1" w:author="א">{run(" הערת מקליד")}</w:moveFrom>',
    '<w:del w:id="1" w:author="א"><w:r><w:delText> הערת מקליד</w:delText><w:tab/></w:r></w:del>',
])
def test_what_word_does_not_show_is_not_read(middle):
    assert typed_word.read(word_file(para(1, run(BEFORE), middle, run(AFTER)), styles=STYLES)).text == WHOLE


@pytest.mark.parametrize("shown", [
    hidden(" מאוד", '<w:vanish w:val="0"/>'), hidden(" מאוד", '<w:rStyle w:val="Shown"/>'),
    hidden(" מאוד", "<w:rPrChange w:id=\"1\" w:author=\"א\"><w:rPr><w:vanish/></w:rPr></w:rPrChange>"),  # it was hidden once
    f'<w:moveTo w:id="1" w:author="א">{run(" מאוד")}</w:moveTo>', f'<w:ins w:id="1" w:author="א">{run(" מאוד")}</w:ins>'])
def test_what_word_shows_is_read(shown):
    assert typed_word.read(word_file(para(1, run(BEFORE), shown, run(AFTER)), styles=STYLES)).text == BEFORE + " מאוד" + AFTER


def test_a_hidden_paragraph_mark_hides_no_word_and_a_hidden_paragraph_style_hides_all_of_it():
    mark = '<w:p><w:pPr><w:rPr><w:vanish/></w:rPr></w:pPr>' + run(BEFORE) + "</w:p>"
    style = '<w:style w:type="paragraph" w:styleId="Away"><w:rPr><w:vanish/></w:rPr></w:style>'
    assert typed_word.read(word_file(mark, para(2, run("לא נראה"), style="Away"), para(3, run(WHOLE)), styles=style)).text.split("\n\n") == [
        BEFORE, "", WHOLE]


def test_a_section_that_ends_with_a_hidden_paragraph_mark_still_starts_a_page():
    ends = '<w:p><w:pPr><w:rPr><w:vanish/></w:rPr><w:sectPr><w:type w:val="nextPage"/></w:sectPr></w:pPr></w:p>'
    last = '<w:sectPr><w:type w:val="nextPage"/></w:sectPr>'
    assert typed_word.read(word_file(para(1, run(BEFORE)), ends, para(2, run(WHOLE)), last)).text == f"{BEFORE}\n\n\n\n\f{WHOLE}"


def test_a_text_box_is_read_once_after_the_paragraph_it_hangs_on():
    data = word_file(para(1, run(BEFORE), box(para(7, run("שלט קטן")), para(8, run("על הדלת"))), run(AFTER)), para(2, run("ומשם אל החוף")))
    typed = typed_word.read(data)
    assert typed.text.split("\n\n") == [WHOLE, "שלט קטן", "על הדלת", "ומשם אל החוף"]
    # and a correction behind the box reaches its own place in the file
    at = typed.text.index("לאט")
    fixed = typed_word.patched(data, typed_word.word_edits(typed.places[at:at + 3], "לאט", "לאיטו"))
    assert parts_of(fixed)["word/document.xml"].decode() == parts_of(data)["word/document.xml"].decode().replace("לאט", "לאיטו")


def test_a_correction_after_hidden_words_reaches_its_own_place():
    data = word_file(para(1, run(BEFORE), hidden(" לאט לאט"), run(AFTER)))
    typed = typed_word.read(data)
    at = typed.text.index("לאט")
    fixed = typed_word.patched(data, typed_word.word_edits(typed.places[at:at + 3], "לאט", "מהר"))
    assert typed_word.read(fixed).text == WHOLE.replace("לאט", "מהר")
    assert " לאט לאט<" in parts_of(fixed)["word/document.xml"].decode()


def test_endnotes_are_read_and_corrected_like_footnotes_and_the_note_of_a_deleted_mark_is_not():
    def note(kind, ident, text):
        return f'<w:{kind} w:id="{ident}">{para(9, run(text))}</w:{kind}>'

    mark = '<w:r><w:{}Reference w:id="{}"/></w:r>'
    data = word_file(para(1, run(BEFORE), mark.format("footnote", 1), box(para(7, run("שלט קטן"))), run(AFTER), mark.format("endnote", 1),
                          f'<w:del w:id="5" w:author="א">{mark.format("footnote", 2)}</w:del>'),
                     footnotes=note("footnote", 1, "למטה") + note("footnote", 2, "נמחקה"), endnotes=note("endnote", 1, "בסוף הספר"))
    typed = typed_word.read(data)
    assert [(typed.text[:n.at], n.text) for n in typed.notes] == [(BEFORE, "למטה"), (WHOLE, "בסוף הספר")]
    last = typed.notes[1]
    fixed = typed_word.patched(data, typed_word.word_edits(last.places[:4], "בסוף", "בראש"))
    assert [n.text for n in typed_word.read(fixed).notes] == ["למטה", "בראש הספר"]
    assert parts_of(fixed)["word/footnotes.xml"] == parts_of(data)["word/footnotes.xml"]


def test_characters_nobody_sees_make_no_difference():
    from test_imported import page

    text = imported.apply(page("פתח דבר קצר", "מאת סופר שלא היה", WHOLE, "כך נגמר הסיפור", "ואין לו המשך"),
                          f"פתח דבר קצר מאת סופר שלא היה שומר המג\u200dד\u200bלור\ufeff ירד\u2060{AFTER} כך נגמר הסיפור ואין לו המשך")
    assert not [token.text for token in text.tokens() if token.mark]


def test_direct_visibility_overrides_a_hidden_paragraph_for_one_run():
    styles = '<w:style w:type="paragraph" w:styleId="Aside"><w:rPr><w:vanish/></w:rPr></w:style>'
    shown = hidden("האור בחלון", '<w:vanish w:val="0"/>')
    body = f'<w:p><w:pPr><w:pStyle w:val="Aside"/></w:pPr>{run("סוד")}{shown}{run("נסתר")}</w:p>'
    assert typed_word.read(word_file(body, styles=styles)).text == "האור בחלון"
