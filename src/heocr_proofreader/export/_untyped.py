"""What stands in the corrected typed file at the place of scan pages that the typist left out."""

from __future__ import annotations

from heocr_proofreader.pictures import shown

from . import _ready

SKIP = ('running_head', 'page_number')


def has_words(text) -> bool:
    """Something is printed on the page besides its running head and number."""
    return text is not None and any(line.kind not in SKIP and line.text.strip() for line in shown(text).lines)


def worked_on(page, text) -> bool:
    """The proofreader finished the page or settled something on it (a choice repeated from another page is not that)."""
    return has_words(text) and (page.state == 'done' or any(
        line.by == 'user' or any(token.by == 'user' and not token.review_source for token in line.tokens) for line in text.lines))


def numbers(first: int, last: int) -> str:
    return str(first) if first == last else f'{first}–{last}'


def untyped_block(first: int, last: int, text=None, *, done: bool = True, before: str = '') -> str:
    """Paragraphs for a Word file: a grey line that names the pages, and the page's ``text``, when there is one to give, with a
    grey line at its end. ``before``: the typed words that this belongs before, when the place is inside a typed paragraph."""
    from . import Marking, paragraph, run
    from ._notes import raised

    def told(words: str) -> str:
        return ('<w:p><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="E7E6E6"/><w:bidi/></w:pPr>' + run(f'[{words}]') + '</w:p>')

    one = first == last
    head = (f'עמוד {first} בסריקה לא היה בקובץ המוקלד' if one else f'עמודים {numbers(first, last)} בסריקה לא היו בקובץ המוקלד')
    place = f' {"מקומו" if one else "מקומם"} לפני המילים "{before}".' if before else ''
    if text is None:
        return told(f'{head}, והטקסט {"שלו" if one else "שלהם"} לא נוסף כאן.{place}')
    groups, previous = [], None
    for line in shown(text).lines:
        if line.kind in SKIP or not line.text.strip():
            continue
        words = ' '.join(raised(token, 0, len(token.text)) for token in line.tokens if token.text.strip())
        if (previous is not None and line.kind == previous.kind and line.kind not in ('heading', 'verse')
                and line.starts is not True and line.paragraph == previous.paragraph):
            groups[-1][1] = _ready.join(groups[-1][1], words)
        else:
            groups.append([line.kind, words])
        previous = line
    marking = Marking(shown(text).lines)
    body = ''
    for kind, words in groups:
        runs = ''.join(marking.token(words))
        if kind == 'heading':  # the typed file may have no heading style of that name
            runs = runs.replace('<w:b/><w:bCs/>', '').replace('<w:rtl/>', '<w:b/><w:bCs/><w:rtl/>')
        body += paragraph(runs)
    unfinished = '' if done else ' ההגהה שלו לא הסתיימה.'
    return told(f'{head}.{unfinished}{place} זה הטקסט שלו:') + body + told(f'סוף עמוד {first} בסריקה')
