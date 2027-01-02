"""Extra space between printed lines that the typed Word file doesn't have: a soft mark on the word after it, and no change. Invented text."""

import io
import zipfile

import pytest

from heocr_proofreader import editing, gaps, imported, typed_word
from heocr_proofreader.model import PageText, TextLine, Token

VERSES = ["ספינה קטנה יצאה אל הים", "והרוח נשבה בין המפרשים", "הירח האיר את הגלים", "ואיש לא ידע לאן",
          "בבוקר שבו הדייגים", "ובידם רשת ריקה", "הזקן ישב על הסלע", "וסיפר על ימים אחרים"]
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def printed(rows=VERSES, after=(3,), kind="verse", step=.03, more=.02, **other):
    """The page's lines one under another, with extra space after the lines in ``after``."""
    lines, top = [], .1
    for n, row in enumerate(rows):
        words = [Token(f"t{n}-{k}", word, box=(.5, top, .6, top + .02)) for k, word in enumerate(row.split())]
        lines.append(TextLine(f"l{n}", words, other.get(f"kind{n}", kind), (.2, top, .8, top + .02)))
        top += step + (more if n in after else 0)
    return PageText("p0001", lines=lines)


def word(*paragraphs, styles=""):
    body = "".join(f"<w:p>{p if p.startswith('<') else f'<w:r><w:t>{p}</w:t></w:r>' if p else ''}</w:p>" for p in paragraphs)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
        if styles:
            archive.writestr("word/styles.xml", f'<w:styles xmlns:w="{W}">{styles}</w:styles>')
    return typed_word.read(out.getvalue()).text


def run(text, spacing="", style=""):
    style = f'<w:pStyle w:val="{style}"/>' if style else ""
    return f"<w:pPr>{style}{spacing}</w:pPr><w:r><w:t>{text}</w:t></w:r>"


def laid(text, typed):
    text = imported.apply(text, typed)
    gaps.mark(text, typed)
    return text


def marked(text):
    return [t.id for t in text.tokens() if t.why == gaps.WHY and t.mark == "soft"]


def test_a_stanza_that_the_typed_file_runs_on_is_marked_and_nothing_changes():
    text = laid(printed(), word(*VERSES))
    assert marked(text) == ["t4-0"]
    assert [line.text for line in text.lines] == VERSES and editing.review_counts(text) == {"strong": 0, "soft": 1}


@pytest.mark.parametrize("typed", [
    word(*VERSES[:4], "", *VERSES[4:]),
    word(*VERSES[:4], run(VERSES[4], '<w:spacing w:before="240"/>'), *VERSES[5:]),
    word(*VERSES[:3], run(VERSES[3], '<w:spacing w:after="200"/>'), *VERSES[4:]),
    word(*VERSES[:3], run(VERSES[3], style="End"), *VERSES[4:],
         styles='<w:style w:type="paragraph" w:styleId="End"><w:pPr><w:spacing w:after="240"/></w:pPr></w:style>'),
    word("<w:r><w:t>" + "</w:t><w:br/><w:t>".join(VERSES[:4]) + "</w:t><w:br/><w:br/><w:t>" + "</w:t><w:br/><w:t>".join(VERSES[4:]) + "</w:t></w:r>"),
    word(*("<w:r><w:t>" + "</w:t><w:br/><w:t>".join(part) + "</w:t></w:r>" for part in (VERSES[:4], VERSES[4:]))),
    word(*VERSES[:3], f'<w:r><w:t>{VERSES[3]}</w:t><w:br w:type="page"/></w:r>', *VERSES[4:]),
], ids=["empty line", "space before", "space after", "style", "two line breaks", "a paragraph for each stanza", "new page"])
def test_a_space_that_the_file_shows_is_not_marked(typed):
    assert marked(laid(printed(), typed)) == []


def test_the_same_space_between_all_paragraphs_shows_nothing():
    everywhere = '<w:spacing w:before="240"/>'
    assert marked(laid(printed(), word(*(run(verse, everywhere) for verse in VERSES)))) == ["t4-0"]
    usual = '<w:docDefaults><w:pPrDefault><w:pPr><w:spacing w:after="160"/></w:pPr></w:pPrDefault></w:docDefaults>'
    assert marked(laid(printed(), word(*VERSES, styles=usual))) == ["t4-0"]


def test_it_is_silent_where_it_cannot_be_sure():
    typed = word(*VERSES)
    assert marked(laid(printed(after=()), typed)) == []
    assert marked(laid(printed(kind4="heading"), typed)) == []
    assert marked(laid(printed(more=.2), typed)) == []  # a picture stands there
    assert marked(laid(printed(after=(0,)), typed)) == []  # the first line may be the running head
    for sign in ("15)", "*)"):
        notes = [*VERSES[:4], f"{sign} {VERSES[4]}", *VERSES[5:]]
        assert marked(laid(printed(notes), word(*notes))) == []
    assert marked(laid(printed(more=.01, kind="text"), typed)) == [] and marked(laid(printed(more=.01), typed)) == ["t4-0"]
    beside = printed()
    beside.lines[1].box, beside.lines[2].box = (.55, .13, .8, .15), (.2, .13, .45, .15)
    assert marked(laid(beside, typed)) == []
    assert marked(laid(printed(), word(*VERSES[:4], "שורה שלא נקראה", *VERSES[4:]))) == []


def test_an_answer_stays_when_the_page_is_laid_again():
    typed = word(*VERSES)
    text = laid(printed(), typed)
    text = editing.apply(text, {"do": "confirm", "token": "t4-0"})
    assert marked(text) == [] and not text.repeat_answers
    gaps.mark(text, typed)
    assert marked(text) == []


def test_the_mark_goes_once_the_line_was_added_in_word():
    text = laid(printed(), word(*VERSES))
    gaps.mark(text, word(*VERSES[:4], "", *VERSES[4:]))
    assert marked(text) == []


def test_a_word_with_a_difference_keeps_its_own_mark():
    text = laid(printed(), word(*VERSES[:4], "בערב " + VERSES[4].split(" ", 1)[1], *VERSES[5:]))
    first = text.lines[4].tokens[0]
    assert (first.mark, first.why) == ("strong", "transcription")
    assert marked(text) == ["t4-1"]
