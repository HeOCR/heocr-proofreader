from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from heocr_proofreader.intake import create_book
from heocr_proofreader.model import Line, Reading, Word
from heocr_proofreader.settings import Settings
from heocr_proofreader.workflow import Session
from support import SCANS, parts


def _page(*top):
    lines = [Line([Word(word) for word in text.split()], kind, box)
             for text, kind, box in top]
    lines.append(Line([Word('עברו'), Word('הציפורים')], box=(.6, .23, .9, .25)))
    return Reading('heocr', 'heocr', lines=lines)


@pytest.mark.parametrize('neighbour_first', [False, True])
def test_following_folio_resolves_an_earlier_page(tmp_path, neighbour_first, monkeypatch):
    store = create_book(SCANS, tmp_path)
    offline = SimpleNamespace(local_readers=lambda: [])
    session = Session(store, Settings(), parts=parts(services=False, reading=offline))
    try:
        previous, disputed, following = store.book().pages
        # The first page offers conflicting numbers and is weak evidence.
        session._save(previous, _page(('31', 'page_number', (.12, .05, .16, .07)),
                                      ('5', 'page_number', (.80, .05, .84, .07))))
        current = _page(('27', 'page_number', (.12, .05, .16, .07)),
                        ('פתקים מן החוף', 'running_head', (.39, .05, .63, .07)),
                        ('6', 'text', (.80, .05, .84, .07)))
        following_reading = _page(('7', 'page_number', (.80, .05, .84, .07)))
        if neighbour_first:
            session._save(following, following_reading)
        session._save(disputed, current)
        if not neighbour_first:
            session._save(following, following_reading)
        assert [line.text for line in session.store.text(disputed).lines if line.kind == 'page_number'] == ['6']
        assert session.store.readings(disputed)['heocr'].lines[2].kind == 'text'
        calls = []
        decide = session.parts.deciding.decide

        def record(*args, **kwargs):
            calls.append(kwargs.get('expected_folio'))
            return decide(*args, **kwargs)

        monkeypatch.setattr(session.parts.deciding, 'decide', record)
        with session._wake:
            session._revotes[disputed] = None
            view = session.show(disputed)
        assert calls == [6]
        assert [line['kind'] for line in view['text']['lines']].count('page_number') == 1
        target = tmp_path / 'out.docx'
        session.export(target)
        with ZipFile(target) as doc:
            xml = doc.read('word/document.xml').decode('utf-8')
        assert '>6</w:t>' in xml
        shown = [token['text'] for line in view['text']['lines'] for token in line['tokens']]
        assert ('>27</w:t>' in xml) == ('27' in shown)
    finally:
        session.close()


def test_neighbours_four_apart_give_the_number_between_them(tmp_path):
    """Only the odd sides are numbered, or only those were scanned: 17, then a doubtful one, then 21."""
    store = create_book(SCANS, tmp_path)
    session = Session(store, Settings(), parts=parts(services=False, reading=SimpleNamespace(local_readers=lambda: [])))
    try:
        for page, number in zip(store.book().pages, ('17', '10', '21')):
            session._save(page, _page((number, 'page_number', (.48, .05, .52, .07))))
        assert session._folio_hint(store.book().pages[1]) == {'expected_folio': 19}
    finally:
        session.close()


def test_a_running_title_that_one_reader_knows_is_one_in_the_other():
    from heocr_proofreader.deciding._margin import local_folios

    place = (.39, .03, .63, .045)
    knows = _page(('פתקים מן החוף הדרומי', 'running_head', place))
    missed = _page(('פתקים מן ה חוף הדרומי', 'text', (.39, .031, .63, .046)))
    kinds = [[line.kind for line in reading.lines] for reading in local_folios([knows, missed], None)]
    assert kinds == [['running_head', 'text']] * 2
    for text, box in (('הסירה חזרה אל הנמל', place), ('פתקים מן החוף הדרומי', (.39, .20, .63, .215))):  # other words, another place
        other = _page((text, 'text', box))
        assert [line.kind for line in local_folios([knows, other], None)[1].lines] == ['text', 'text']
