from threading import Event
from types import SimpleNamespace

from heocr_proofreader import intake
from heocr_proofreader.settings import Settings
from heocr_proofreader.workflow import Session
from support import Canned, PAGES, SCANS, canned, parts, wait_for


def test_plain_reader_delivers_a_draft_while_neural_reader_is_busy(tmp_path):
    started, release = Event(), Event()

    class Slow(Canned):
        def read(self, job, cancel):
            started.set()
            assert release.wait(10)
            return canned(self.id, job.page)

    slow, plain = Slow('heocr-n2', 'heocr'), Canned('heocr', 'heocr')
    store = intake.create_book(SCANS, tmp_path)
    session = Session(store, Settings(), parts=parts(False, reading=SimpleNamespace(local_readers=lambda: [slow, plain])))
    try:
        page = PAGES[0]
        session.show(page)
        assert started.wait(5)
        wait_for(lambda: store.text(page) is not None)
        assert set(store.readings(page)) == {'heocr'}
        assert 'heocr-n2' in session.page_view(page)['busy']
        token = next(store.text(page).tokens())
        session.edit(page, {'do': 'type', 'token': token.id, 'text': 'מבחן'})
        release.set()
        wait_for(lambda: len(store.readings(page)) == 2)
        assert any(word.text == 'מבחן' and word.by == 'user' for word in store.text(page).tokens())
    finally:
        release.set()
        session.close()
