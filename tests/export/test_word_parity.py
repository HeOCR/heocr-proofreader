"""Compare displayed draft words with the Word document in printed order."""

import json
import os
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from heocr_proofreader import deciding
from heocr_proofreader.model import Page, PageText, TextLine, Token, Weights
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import parts, truth


W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
NOTE_BOOKMARK = 'ProofreaderNote_'


def test_preserving_printed_lines_writes_word_line_breaks(tmp_path):
    from heocr_proofreader.export import export_docx

    store = Store.create(tmp_path, 'ספר בדיקה')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    store.save_text(PageText('p1', [
        TextLine('l1', [Token('w1', 'בוקר')], paragraph=1),
        TextLine('l2', [Token('w2', 'נעים')], paragraph=1),
        TextLine('l3', [Token('w3', 'ולילה')], paragraph=2),
    ]))
    target = tmp_path / 'book.docx'
    export_docx(store, target, preserve_lines=True)
    with ZipFile(target) as archive:
        document = ET.fromstring(archive.read('word/document.xml'))
    assert len(list(document.iter(W + 'br'))) == 1
    assert [''.join(part.text for part in p.iter(W + 't')) for p in document.iter(W + 'p')] == ['בוקרנעים', 'ולילה']


def _words(element, notes=None, mark='', at=None, controls=()):
    # Word separates paragraphs, explicit line breaks and printed halves.
    # Text runs within a word (including a custom mark) do not add spaces.
    out = []
    for node in element.iter():
        if node.tag == W + 't' and node not in controls:
            out.append(node.text or '')
        elif node.tag in (W + 'br', W + 'p') or node.tag == W + 'tab' and W + 'pos' not in node.attrib:
            out.append(' ')
        elif node.tag == W + 'footnoteRef':
            out.append(mark)
        elif node.tag == W + 'footnoteReference' and node.get(W + 'customMarkFollows') != '1':
            out.append(at[node.get(W + 'id')])
        elif notes is not None and node.tag == W + 'bookmarkStart':
            name = node.get(W + 'name', '')
            if name.startswith(NOTE_BOOKMARK):
                out.extend((' ', notes.pop(name[len(NOTE_BOOKMARK):]), ' '))
    return ''.join(out)


def word_file(path, *, legacy=False):
    with ZipFile(path) as z:
        document = ET.fromstring(z.read('word/document.xml'))
        footnotes = ET.fromstring(z.read('word/footnotes.xml'))

    anchors = {}
    controls = set()
    automatic = 0
    for run in document.iter(W + 'r'):
        if (ref := run.find(W + 'footnoteReference')) is not None:
            ident = ref.get(W + 'id')
            if ref.get(W + 'customMarkFollows') == '1':
                label = run.find(W + 't')
                mark = label.text
                if mark == '\u200b':
                    controls.add(label)
                    mark = ''
            else:
                automatic += 1
                mark = str(automatic)
            assert ident not in anchors
            anchors[ident] = mark
    assert {node.get(W + 'id') for node in footnotes} == anchors.keys()
    notes = {node.get(W + 'id'): _words(node, mark=anchors[node.get(W + 'id')])
             for node in footnotes}
    written = _words(document, notes, at=anchors, controls=controls)
    if legacy:
        # Old files lacked a print position for the note. Per-page export
        # places the Word footnote story after that page's main story.
        written += ' ' + ' '.join(notes.values())
    else:
        assert not notes, 'Word has a note outside the draft reading order'
    return written.split()


def screen_words(session, page):
    text = session.page_view(page, compact=True)['text']
    return [word for line in text['lines'] for token in line['tokens'] for word in token['text'].split()] if text else []


def changed_words(expected, actual):
    if expected == actual:
        return 0
    cost = list(range(len(actual) + 1))
    for i, wanted in enumerate(expected, 1):
        diagonal, cost[0] = cost[0], i
        for j, shown in enumerate(actual, 1):
            above = cost[j]
            cost[j] = min(cost[j - 1] + 1, above + 1, diagonal + (wanted != shown))
            diagonal = above
    return cost[-1]


def audit(source, target, *, legacy=False, complete=False):
    deck = source.book()
    export_store = Store.create(target, 'export')
    drafts = {}
    missing = []
    for page in deck.pages:
        text = source.text(page)
        if text is None:
            inputs = source.readings(page)
            if len(inputs) < 2 or any(r.status not in ('ok', 'empty') for r in inputs.values()):
                missing.append(page)
                continue
            text = deciding.decide(page, inputs, source.page(page).print or deck.print, Weights())
        drafts[page] = text
        export_store.save_page(Page(page, state='done'))
        export_store.save_text(text)
    if complete:
        assert not missing, f'Missing drafts for {len(missing)} pages of {source.folder.name}'
    title = source.folder.name
    session = Session(export_store, Settings(), parts=parts(False))
    expected, results = [], []
    try:
        for page in drafts:
            export_store.change_book(pages=[page])
            displayed = screen_words(session, page)
            expected.extend(displayed)
            output = target / 'page.docx'
            session.export(output)
            actual = word_file(output, legacy=legacy)
            results.append({'page': page, 'words': len(displayed), 'changes': changed_words(displayed, actual)})
        export_store.change_book(pages=list(drafts))
        if not legacy and drafts:
            output = target / 'whole.docx'
            session.export(output)
            assert word_file(output) == expected, f'{title} differs in the whole-book export'
    finally:
        session.close()
    return {'pages': len(drafts), 'missing': len(missing), 'words': sum(r['words'] for r in results),
            'changes': sum(r['changes'] for r in results), 'rows': results}


def test_made_up_book_screen_to_word(tmp_path):
    source = Store.create(tmp_path, 'source')
    source.change_book(pages=list(truth()))
    for page, lines in truth().items():
        source.save_page(Page(page))
        source.save_text(PageText(page, [
            TextLine(str(i), [Token(f'{i}-{j}', word.text) for j, word in enumerate(line.words)],
                     line.kind, line.box, line.paragraph, line.note) for i, line in enumerate(lines)
        ]))
    result = audit(source, tmp_path, complete=True)
    assert result['pages'] == 3 and result['words'] > 0
    assert result['changes'] == 0


def test_saved_public_samples_screen_to_word(tmp_path):
    roots = os.environ.get('HEOCR_EXPORT_SAMPLES')
    if not roots:
        pytest.skip('set HEOCR_EXPORT_SAMPLES to replay the external public sample libraries')
    sources = [path for root in roots.split(os.pathsep) for path in sorted(Store.books(root))]
    assert sources
    for i, path in enumerate(sources):
        result = audit(Store(path), tmp_path / str(i), complete=True)
        assert result['pages'] > 0
        assert result['changes'] == 0, path.name


if __name__ == '__main__':
    mode, work, *libraries = sys.argv[1:]
    for name in libraries:
        for path in sorted(Store.books(name)):
            results = audit(Store(path), Path(work) / path.stem, legacy=(mode == 'before'))
            print(json.dumps({'sample': path.stem, **results}), flush=True)
