"""Pages finished before the consent can be sent later, from Settings, with one confirmation."""

from PIL import Image

from heocr_proofreader import donation
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api


def finished_book(library, name, public_domain):
    store = Store.create(library, name)
    store.change_book(pages=['p1', 'p2'], public_domain=public_domain)
    for page, state in (('p1', 'done'), ('p2', 'ready')):
        store.save_page(Page(page, state=state))
        Image.new('RGB', (2, 2), 'white').save(store.scan(page), format='JPEG')
        store.save_text(PageText(page, [TextLine('a', [Token('t', 'מילה')])]))
    return store


def test_send_finished_needs_the_current_yes_and_queues_each_done_page_once(tmp_path, monkeypatch):
    library = tmp_path / 'library'
    finished_book(library, 'ספר חופשי', 'yes')
    finished_book(library, 'ספר מוגן', 'no')
    sends = []
    monkeypatch.setattr(donation, 'send_waiting', lambda settings, cancel: sends.append(settings) or 0)

    api = Api(Settings(consent='unasked', library=str(library)))
    assert api.donation_status() == {'sent': 0, 'waiting': 0, 'last_sent': None, 'finished': 1}
    assert api.send_finished() == {'error': 'bad_change'}
    assert donation.waiting() == 0

    assert api.preference('consent', 'yes')['consent'] == 'yes'
    assert api._settings.consent_version == CONSENT_VERSION
    result = api.send_finished()
    assert (result['queued'], result['waiting'], result['finished']) == (1, 1, 0)
    assert api.send_finished()['queued'] == 0
