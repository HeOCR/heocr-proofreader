import zipfile
from xml.etree import ElementTree as ET

from heocr_proofreader import export
from heocr_proofreader.marks import MARKUP_VERSION, NOTE_LINE, pieces, strip_marks
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.store import Store

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def book(tmp_path, *lines):
    store = Store.create(tmp_path, 'ספר מומצא')
    store.change_book(pages=['p1'])
    store.save_page(Page('p1', state='done'))
    rows = [TextLine(str(i), [Token(f'{i}-{j}', w) for j, w in enumerate(text.split())], kind) for i, (text, kind) in enumerate(lines)]
    store.save_text(PageText('p1', rows))
    return store


def runs(path):
    with zipfile.ZipFile(path) as z:
        doc = ET.fromstring(z.read('word/document.xml'))
        notes = ET.fromstring(z.read('word/footnotes.xml'))
    return doc, notes


def flat(para):
    out = []
    for r in para.iter(W + 'r'):
        text = ''.join(t.text or '' for t in r.iter(W + 't'))
        props = r.find(W + 'rPr')
        sup = props is not None and props.find(W + 'vertAlign') is not None
        bold = props is not None and props.find(W + 'b') is not None
        out.append((text, 'sup' if sup else 'bold' if bold else ''))
    return out


def test_pieces_and_strip():
    found, bold = pieces('**שלום** עולם^{12} ומילה[^1]')
    assert [(p.text, p.bold, p.raised, p.note) for p in found] == [
        ('שלום', True, False, None), (' עולם', False, False, None), ('12', False, True, None),
        (' ומילה', False, False, None), ('1', False, False, '1')] and not bold
    assert strip_marks('**שלום** עולם^{12}[^1]\n[^1]: הערה') == 'שלום עולם12\nהערה'
    assert NOTE_LINE.match('[^2]: טקסט').group(2) == 'טקסט' and MARKUP_VERSION == 1


def test_bold_superscript_and_footnote_export(tmp_path):
    store = book(tmp_path, ('**מילה מודגשת** רגילה^{12} ועוד[^1]', 'text'), ('[^1]: זו ההערה', 'text'))
    target = tmp_path / 'b.docx'
    export.export_docx(store, target)
    doc, notes = runs(target)
    paras = list(doc.iter(W + 'p'))
    assert len(paras) == 1  # the note line is not body text
    kinds = flat(paras[0])
    assert ('מילה', 'bold') in kinds and ('מודגשת', 'bold') in kinds
    # the raised digits come right after their word, with no space run between
    texts = [k for k, _ in kinds]
    at = texts.index('12')
    assert kinds[at][1] == 'sup' and texts[at - 1] == 'רגילה'
    assert '1' in texts  # the printed marker, as typed
    foot = [e for e in notes.iter(W + 'footnote') if e.get(W + 'id') == '1'][0]
    assert 'זו ההערה' in ''.join(t.text or '' for t in foot.iter(W + 't'))


def test_unpaired_marks_are_kept_as_text(tmp_path):
    store = book(tmp_path, ('כוכב ** בודד ו[^9] בלי הערה', 'text'))
    target = tmp_path / 'u.docx'
    export.export_docx(store, target)
    doc, _ = runs(target)
    text = ''.join(t.text or '' for t in doc.iter(W + 't'))
    assert '**' in text and '[^9]' in text
    assert not any(k == 'bold' for _, k in flat(next(doc.iter(W + 'p'))))


def test_text_export_keeps_or_strips_marks(tmp_path):
    store = book(tmp_path, ('**כותרת** ^{3}', 'text'), ('מילה[^1] עוד', 'text'), ('[^1]: הערה', 'footnote'), ('7', 'page_number'))
    kept, plain = tmp_path / 'k.txt', tmp_path / 'p.txt'
    assert export.export_text(store, kept) == {'pages': 1, 'undone': [], 'marks': True}
    export.export_text(store, plain, keep_marks=False)
    assert kept.read_text(encoding='utf-8') == '**כותרת** ^{3}\nמילה[^1] עוד\n[^1]: הערה\n'
    assert plain.read_text(encoding='utf-8') == 'כותרת 3\nמילה עוד\nהערה\n'
