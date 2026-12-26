"""The "proofreading-ready" export: the text a proofreader or typesetter can use directly.

* Hard paragraph breaks only, never soft line breaks: prose lines of one paragraph are joined into one paragraph, and every
  line of a poem is a paragraph of its own.
* The printed page number is a separate marker at the end of its page, never in the text of the page. The page's lines come
  in the reading order of the draft, so a two-column page flows from its first column into the next.
* A word split at the end of a line by a hyphen or a maqaf is joined when the two halves form a word of the lexicon. A real
  maqaf compound keeps its maqaf.
* No space before ? ! : ; . , ) and none after (.
* Letter-spaced emphasis (מ ו ד ג ש) is one word marked bold.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from heocr_proofreader import marks as typed
from heocr_proofreader.pictures import shown

READY = 'proofreading-ready'
LAYOUT = 'layout'
PRESETS = (READY, LAYOUT)

_SKIP = ('running_head', 'page_number')
_DASHES = r'־‐‑\-'
_TAIL = re.compile(rf'([^\s{_DASHES}]+)([{_DASHES}])$')
_TRAILING = '.,;:!?)]}"\'”’״׳»…'
_NIQQUD = '֑-ׇ'
_SPACED = re.compile(rf'(?<![\w{_NIQQUD}])(?:[א-ת][{_NIQQUD}]*[  ]){{3,}}[א-ת][{_NIQQUD}]*(?![\w{_NIQQUD}])')
_BEFORE = re.compile(r'[ \t ]+(?=[?!:;.,)])')
_AFTER_OPEN = re.compile(r'\([ \t ]+')


@dataclass
class Block:
    kind: str  # 'text', 'heading', 'verse', 'footnote' or 'marker'
    text: str


def known(word: str) -> bool:
    from heocr_proofreader.deciding._doubt import _known, unpointed

    word = unpointed(word)
    return len(word) > 1 and _known(word)


def _core(word: str) -> str:
    return word.strip(_TRAILING + '([{"\'“‘„«*')


def join(before: str, after: str) -> str:
    """The text of two printed lines of one paragraph."""
    before, after = before.rstrip(), after.lstrip()
    if not before or not after:
        return before + after
    tail = _TAIL.search(before)
    if tail:
        left, dash = _core(tail.group(1)), tail.group(2)
        first = after.split(None, 1)[0]
        right = _core(first)
        if left and right:
            whole = known(left + right)
            if dash == '־':
                whole = whole and not (known(left) and known(right))
            if whole:
                return before[:tail.start(2)] + after
        return before + after  # not joined: the dash stays and there is no space after it
    return before + ' ' + after


def tidy(text: str) -> str:
    """Letter-spaced emphasis becomes one bold word; the spaces before ? ! : ; . , ) and after ( go."""
    text = _SPACED.sub(lambda m: '**' + re.sub(r'[  ]', '', m.group()) + '**', text)
    return _AFTER_OPEN.sub('(', _BEFORE.sub('', text))


def page_blocks(lines) -> list[Block]:
    """One page's paragraphs, then its printed page number as a marker."""
    lines = [line for line in lines if line.text.strip()]
    blocks: list[Block] = []
    previous = None
    for line in lines:
        if line.kind in _SKIP:
            continue
        same = (previous is not None and line.kind in ('text', 'footnote') and previous.kind == line.kind
                and line.starts is not True and previous.paragraph == line.paragraph)
        text = line.text.strip()
        if same:
            blocks[-1].text = join(blocks[-1].text, text)
        else:
            blocks.append(Block('text' if line.kind == 'caption' else line.kind, text))
        previous = line
    for block in blocks:
        block.text = tidy(block.text)
    numbers = [line.text.strip() for line in lines if line.kind == 'page_number']
    if numbers:
        blocks.append(Block('marker', f'[עמ׳ {" ".join(numbers)}]'))
    return blocks


def ready_pages(store) -> tuple[list[list[Block]], list[str], int]:
    book, undone, strong, pages = store.book(), [], 0, []
    for page in book.pages:
        if store.page(page).state != 'done':
            undone.append(page)
        text = store.text(page)
        if not text:
            continue
        text = shown(text)
        strong += sum(t.mark == 'strong' for t in text.tokens())
        if blocks := page_blocks(text.lines):
            pages.append(blocks)
    return pages, undone, strong


def ready_paragraphs(pages, footnotes) -> list[tuple[str, str]]:
    """Word paragraphs (style kind, content xml); typed marks become real bold, superscript and footnotes."""
    from types import SimpleNamespace

    from . import Marking, run

    out = []
    for blocks in pages:
        shims = [SimpleNamespace(text=b.text, tokens=[SimpleNamespace(text=b.text)]) for b in blocks]
        marking = Marking(shims, footnotes)
        for row, block in enumerate(blocks):
            if row in marking.skip:
                continue
            found = typed.pieces(block.text)[0] if marking.on else [typed.Piece(block.text)]
            kind = 'heading' if block.kind == 'heading' else 'text'
            out.append((kind, ''.join(marking.runs(found)) if found else run('')))
    return out
