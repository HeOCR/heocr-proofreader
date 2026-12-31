"""Contribute: a "Not now" from an older version sees the consent screen once after the update, and each page
not yet donated is listed with why it waits."""

from PIL import Image

from heocr_proofreader import donation
from heocr_proofreader.model import Page, PageText, TextLine, Token
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api


def book(library, name, public_domain='yes', states=('done', 'done', 'ready')):
    store = Store.create(library, name)
    pages = [f'p{i}' for i in range(1, len(states) + 1)]
    store.change_book(pages=pages, public_domain=public_domain)
    for page, state in zip(pages, states):
        store.save_page(Page(page, state=state))
        Image.new('RGB', (2, 2), 'white').save(store.scan(page), format='JPEG')
        store.save_text(PageText(page, [TextLine('a', [Token('t', 'מילה')])]))
    return store


def test_an_old_not_now_is_asked_once_more_and_then_only_from_contribute():
    old = Settings(consent='no')
    old.save()
    api = Api(Settings.read())
    assert api.preferences()['reask_consent'] is True
    assert api.consent_seen()['reask_consent'] is False
    assert Api(Settings.read()).preferences()['reask_consent'] is False
    assert Settings.read().consent == 'no'  # seeing the screen changes no answer


def test_an_answer_given_in_this_version_is_never_asked_again():
    for choice in ('no', 'yes'):
        api = Api(Settings(consent='unasked'))
        api.preference('consent', choice)
        assert api.preferences()['reask_consent'] is False
        assert Settings.read().consent_reasked is True
    assert Api(Settings(consent='unasked')).preferences()['reask_consent'] is False


def test_pending_pages_say_why_each_waits(tmp_path, monkeypatch):
    library = tmp_path / 'library'
    store = book(library, 'ספר חופשי')
    book(library, 'ספר מוגן', public_domain='no')
    monkeypatch.setattr(donation, 'send_waiting', lambda settings, cancel: 0)
    api = Api(Settings(consent='unasked', library=str(library)))

    # Done before any yes: listed as finished, by page number; the protected book and the open page are not.
    listed = api.donation_pages()
    assert [(p['number'], p['reason']) for p in listed['pages']] == [(1, 'consent'), (2, 'consent')]  # no yes yet
    assert {p['book'] for p in listed['pages']} == {store.book().id}

    api.preference('consent', 'yes')
    assert api.send_finished()['queued'] == 2
    assert [p['reason'] for p in api.donation_pages()['pages']] == ['queued', 'queued']

    # One upload goes through, the server refuses the other for good.
    answers = iter([(201, '"e"'), (201, None), (400, None)])
    monkeypatch.setattr(donation, '_post', lambda *args, **kwargs: next(answers))
    settings = Settings(consent='yes')
    settings.consent_version = CONSENT_VERSION
    assert donation._send(settings, __import__('threading').Event()) == 1
    pages = api.donation_pages()['pages']
    assert [(p['number'], p['reason']) for p in pages] in ([(2, 'refused')], [(1, 'refused')])
    assert api.donation_pages()['sent'] == 1


def test_a_refused_page_can_be_retried_with_a_yes_only(tmp_path, monkeypatch):
    library = tmp_path / 'library'
    store = book(library, 'ספר חופשי', states=('done', 'ready'))
    monkeypatch.setattr(donation, 'send_waiting', lambda settings, cancel: 0)
    api = Api(Settings(consent='unasked', library=str(library)))
    api.preference('consent', 'yes')
    assert api.send_finished()['queued'] == 1
    answers = iter([(201, '"e"'), (400, None)])
    monkeypatch.setattr(donation, '_post', lambda *args, **kwargs: next(answers))
    settings = Settings(consent='yes')
    settings.consent_version = CONSENT_VERSION
    assert donation._send(settings, __import__('threading').Event()) == 0
    (refused,) = api.donation_pages()['pages']
    assert refused['reason'] == 'refused'

    api.preference('consent', 'no')  # without the yes nothing is queued again, and the page keeps its reason
    assert api.retry_donation() == {'error': 'bad_change'}
    assert [p['reason'] for p in api.donation_pages()['pages']] == ['refused']

    api.preference('consent', 'yes')
    assert api.retry_donation(refused['book'], refused['page'])['queued'] == 1
    assert [p['reason'] for p in api.donation_pages()['pages']] == ['queued']
    assert api.retry_donation()['queued'] == 0  # nothing refused is left


def test_after_save_invitation_is_remembered_without_consent_or_updates():
    api = Api(Settings())
    assert api.preferences()['offer_after_save']
    api.consent_seen()
    saved = Settings.read()
    assert saved.consent == saved.updates == 'unasked'
    assert not donation._consented(saved)
    reopened = Api(saved)
    assert not reopened.preferences()['offer_after_save']
    assert not reopened.preferences()['reask_consent']
    for choice in ('no', 'yes'):
        settings = Settings(consent=choice, consent_version=CONSENT_VERSION, consent_reasked=True)
        assert not Api(settings).preferences()['offer_after_save']
