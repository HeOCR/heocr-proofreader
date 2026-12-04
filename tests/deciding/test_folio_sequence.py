from zipfile import ZipFile

import pytest

from heocr_proofreader.model import Line, Reading, Word
from support import PAGES, open_madeup


def _page(*top):
    lines = [Line([Word(word) for word in text.split()], kind, box)
             for text, kind, box in top]
    lines.append(Line([Word('עברו'), Word('הציפורים')], box=(.6, .23, .9, .25)))
    return Reading('heocr', 'heocr', lines=lines)


@pytest.mark.parametrize('neighbour_first', [False, True])
def test_following_folio_resolves_an_earlier_page(tmp_path, neighbour_first):
    session = open_madeup(tmp_path, services=False)
    try:
        previous, disputed, following = PAGES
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
        target = tmp_path / 'out.docx'
        session.export(target)
        with ZipFile(target) as doc:
            xml = doc.read('word/document.xml').decode('utf-8')
        assert '[6]' in xml and '[27]' not in xml
    finally:
        session.close()
