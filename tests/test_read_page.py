import json
from types import SimpleNamespace

import pytest
from PIL import Image

from heocr_proofreader import donation
from heocr_proofreader.model import Choice, Page, PageText, Reading, TextLine, Token, Weights
from heocr_proofreader.parts import PartError, Parts
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from heocr_proofreader.store import Store
from heocr_proofreader.window import Api
from heocr_proofreader.workflow import Session


BOX = (.1, .2, .4, .3)


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(donation, 'app_folder', lambda: tmp_path / 'app')
    store = Store.create(tmp_path, 'ספר קצר')
    store.change_book(pages=['p1', 'p2'], public_domain='yes')
    for page in ('p1', 'p2'):
        store.save_page(Page(page, state='ready'))
        store.save_text(PageText(page, [TextLine('line', [
            Token('first', 'ברק', [Choice('ברק', ['heocr']), Choice('פרק', ['gemini'])], 'strong', 'letters'),
            Token('second', 'ענן', mark='soft'),
            Token('third', 'טל'),
        ])]))
        for reader in ('heocr', 'gemini'):
            store.save_reading(page, Reading(reader, reader))
        Image.new('RGB', (8, 8), 'white').save(store.scan(page))
    parts = Parts(
        reading=SimpleNamespace(local_readers=lambda: ()),
        services=SimpleNamespace(service_readers=lambda: ()),
        donation=SimpleNamespace(page_done=donation.page_done, page_reopened=donation.page_reopened,
                                 send_waiting=lambda settings, cancel: 0),
    )
    session = Session(store, Settings(consent='yes', consent_version=CONSENT_VERSION), parts=parts)
    try:
        yield session
    finally:
        session.close()


def test_a_page_read_is_one_undoable_completion(session):
    session.edit('p1', {'do': 'type', 'token': 'first', 'text': 'אור'})
    finished = session.edit('p1', {'do': 'read_page'})
    assert finished['page']['state'] == 'done'
    assert finished['review']['places'] == []
    tokens = list(session.store.done_text('p1').tokens())
    assert [(t.text, t.settled_by, t.mark) for t in tokens] == [
        ('אור', 'word', ''), ('ענן', 'page', ''), ('טל', 'page', ''),
    ]
    assert all(t.by == 'user' for t in tokens)
    assert donation.waiting() == 1

    session.edit('p2', {'do': 'read_page'})
    opened = session.edit('p1', {'do': 'undo'})
    assert opened['page']['state'] == 'open'
    assert opened['review']['unseen'] == 1
    assert session.store.done_text('p1') is None
    assert session.store.done_text('p2') is not None
    assert session.store.weights() == Weights(letters={'unknown': {'heocr': [1, 1], 'gemini': [0, 1]}})
    assert donation.waiting() == 1
    assert next(session.store.text('p1').tokens()).text == 'אור'


def test_empty_ink_and_unread_lines_require_individual_actions(session):
    draft = session.store.text('p1')
    draft.lines[0].tokens.extend([
        Token('ink', '', mark='soft', why='missing', box=BOX, exact=True),
        Token('estimated', '', mark='soft', why='missing', box=BOX),
    ])
    draft.lines.append(TextLine('unread', [Token('gap', '', mark='strong', why='unread_line', box=BOX)]))
    session.store.save_text(draft)
    review = session.looked('p1', ['ink', 'gap'])['review']
    assert review['unseen'] == 3
    assert review['required'] == 2
    assert [(p['kind'], p['looked']) for p in review['places'] if p['required']] == [
        ('empty_ink', True), ('unread_line', True),
    ]
    session.edit('p1', {'do': 'confirm_rest'})
    with pytest.raises(PartError, match='unread_places'):
        session.edit('p1', {'do': 'read_page'})
    assert session.store.done_text('p1') is None
    assert donation.waiting() == 0
    session.edit('p1', {'do': 'remove', 'token': 'ink'})
    with pytest.raises(PartError, match='unread_places'):
        session.edit('p1', {'do': 'read_page'})
    session.edit('p1', {'do': 'line', 'line': 'unread', 'text': 'הר קטן'})
    finished = session.edit('p1', {'do': 'read_page'})
    assert finished['page']['state'] == 'done'
    assert [t['settled_by'] for t in finished['text']['lines'][1]['tokens']] == ['word', 'word']


def test_direct_typing_and_next_place_through_the_bridge(session, tmp_path):
    api = Api(session.settings, position_file=tmp_path / 'position.json')
    api._session = session
    page = session.page_view('p1')
    updated = api.call('looked', 'p1', ['first'], page['text']['revision'])
    assert updated['review']['unseen'] == 1
    assert updated['undo'] is False
    assert session.store.page('p1').state == 'ready'
    assert not (session.store.page_folder('p1') / 'log.jsonl').exists()

    typed = api.call('edit', 'p1', {'do': 'type', 'token': 'first', 'text': 'אור'})
    token = typed['text']['lines'][0]['tokens'][0]
    assert (token['text'], token['settled_by'], token['mark']) == ('אור', 'word', '')
    assert api.call('next_place', 'p1', 'first') == {'page': 'p1', 'token': 'second'}
    api.call('looked', 'p1', ['second'], page['text']['revision'])
    assert not list(session.store.text('p1').tokens())[1].looked  # stale view
    api.call('looked', 'p1', ['second'])
    log = session.store.page_folder('p1') / 'log.jsonl'
    assert [json.loads(line)['do'] for line in log.read_text(encoding='utf-8').splitlines()] == ['type']
    undo = api.call('edit', 'p1', {'do': 'undo'})
    assert not undo['undo']
    assert undo['review']['unseen'] == 0
    assert next(session.store.text('p1').tokens()).text == 'ברק'


def test_read_page_donation_respects_consent_and_public_domain(session):
    session.settings.consent = 'no'
    assert session.edit('p1', {'do': 'read_page'})['page']['state'] == 'done'
    assert donation.waiting() == 0
    session.settings.consent = 'yes'
    session.store.change_book(public_domain='no')
    assert session.edit('p2', {'do': 'read_page'})['page']['state'] == 'done'
    assert donation.waiting() == 0


def test_read_page_can_require_the_revision_the_person_saw(session, tmp_path):
    revision = session.page_view('p1')['text']['revision']
    session.edit('p1', {'do': 'type', 'token': 'first', 'text': 'אור'})
    api = Api(session.settings, position_file=tmp_path / 'position.json')
    api._session = session
    assert api.call('edit', 'p1', {'do': 'read_page', 'revision': revision}) == {
        'error': 'bad_change', 'reason': 'stale_page',
    }
    assert session.store.page('p1').state == 'open'
    assert donation.waiting() == 0


def test_undo_does_not_subtract_learning_that_failed_to_save(session, monkeypatch):
    def failed(_weights):
        raise OSError('cannot save weights')

    monkeypatch.setattr(session.store, 'save_weights', failed)
    with pytest.raises(OSError):
        session.edit('p1', {'do': 'read_page'})
    reopened = session.edit('p1', {'do': 'undo'})
    assert reopened['page']['state'] == 'ready'
    assert reopened['review']['unseen'] == 2
    assert session.store.weights() == Weights()
    assert session.store.done_text('p1') is None
    assert donation.waiting() == 0


def test_choice_keeps_the_displayed_word_across_a_reader_refresh(session):
    displayed = session.page_view('p1')['text']['lines'][0]['tokens'][0]['choices'][1]
    updated = session.store.text('p1')
    token = next(updated.tokens())
    token.choices = [*reversed(token.choices), Choice('בזק', ['claude'])]
    session.store.save_reading('p1', Reading('claude', 'claude'))
    session.store.save_text(updated)
    assert token.choices[1].text != displayed['text']
    with pytest.raises(PartError, match='stale_choice'):
        session.edit('p1', {'do': 'choose', 'token': 'first', 'choice_text': 'נעלם'})
    assert next(session.store.text('p1').tokens()).mark == 'strong'
    result = session.edit('p1', {'do': 'choose', 'token': 'first', 'choice_text': displayed['text']})
    chosen = result['text']['lines'][0]['tokens'][0]
    assert chosen['text'] == 'פרק' and chosen['by'] == 'user'


def test_looked_reports_only_the_revision_it_updated(session):
    before = session.page_view('p1')['text']['revision']
    visit = session.looked('p1', ['first'], before)
    assert visit['looked_revision'] == visit['text']['revision'] == before + 1
    assert session.looked('p1', ['second'], before)['looked_revision'] is None
    finished = session.edit('p1', {'do': 'read_page', 'revision': visit['looked_revision']})
    assert finished['page']['state'] == 'done'


def test_undo_preserves_a_correction_saved_by_another_window(session, tmp_path):
    api = Api(session.settings, position_file=tmp_path / 'position.json')
    api._session = session
    other = Session(Store(session.store.folder), session.settings, parts=session.parts)
    try:
        api.call('edit', 'p1', {'do': 'type', 'token': 'first', 'text': 'אור'})
        session.looked('p1', ['second'])
        other.edit('p1', {'do': 'type', 'token': 'third', 'text': 'גשם'})

        assert api.call('edit', 'p1', {'do': 'undo'}) == {'error': 'undo_changed'}
        assert api.call('page_view', 'p1')['undo'] is False
        assert [word.text for word in Store(session.store.folder).text('p1').tokens()] == ['אור', 'ענן', 'גשם']
    finally:
        other.close()


def test_an_empty_leaf_requires_confirmation_and_remains_undoable(session):
    store = session.store
    page = 'blank'
    store.change_book(pages=['p1', 'p2', page])
    store.save_page(Page(page, state='reading'))
    store.save_reading(page, Reading('heocr', 'heocr', status='empty'))
    store.save_reading(page, Reading('heocr-n2', 'heocr', status='failed', reason='bug'))
    assert not session.page_view(page)['blank']
    with pytest.raises(PartError, match='stale_page'):
        session.edit(page, {'do': 'read_page', 'blank': True})
    store.save_reading(page, Reading('heocr-n2', 'heocr', status='empty'))
    view = session.page_view(page)
    assert view['blank'] and view['page']['state'] == 'ready' and view['text'] is None
    with pytest.raises(PartError, match='not_read_yet'):
        session.edit(page, {'do': 'read_page'})
    finished = session.edit(page, {'do': 'read_page', 'blank': True})
    assert finished['page']['state'] == 'done'
    assert not finished['blank'] and not store.done_text(page).lines
    assert session.edit(page, {'do': 'undo'})['blank']


def test_compact_visits_keep_review_state_and_include_the_full_page_on_a_conflict(session):
    before = session.page_view('p1')['text']['revision']
    visit = session.looked('p1', ['first'], before, True)
    assert visit == {
        'review': session.page_view('p1')['review'],
        'looked_revision': before + 1,
    }
    stale = session.looked('p1', ['second'], before, True)
    assert stale['looked_revision'] is None
    assert stale['text'] == session.page_view('p1')['text']


@pytest.mark.parametrize('change', [{'do': 'confirm'}, {'do': 'choose', 'choice_text': 'ברק'}])
def test_confirmation_saves_visits_and_sends_only_changed_words(session, tmp_path, change):
    text = session.store.text('p1')
    words = text.lines[0].tokens
    words[1].text = 'פרק'
    words[1].choices = words[0].choices
    session.store.save_text(text)

    api = Api(session.settings, position_file=tmp_path / 'position.json')
    api._session = session
    view = api.call('show', 'p1', True)
    assert 'looked' not in view['text']['lines'][0]['tokens'][0]
    revision = view['text']['revision']
    delta = api.call('edit', 'p1', {**change, 'token': 'first',
                                    'visits': ['first', 'second'], 'revision': revision}, True)
    assert delta['patch']['revision'] == revision + 1
    assert 'text' not in delta
    assert [(word['id'], word['text'], word['mark']) for word in delta['patch']['words']] == [
        ('first', 'ברק', ''), ('second', 'ברק', ''),
    ]
    assert delta['review']['places'] == []
    saved = Store(session.store.folder).text('p1')
    assert [word.looked for word in saved.tokens()] == [True, True, False]

    stale = api.call('edit', 'p1', {'do': 'confirm', 'token': 'second', 'revision': revision}, True)
    assert stale == {'error': 'stale_choice'}
    assert session.store.text('p1').revision == revision + 1
    undone = api.call('edit', 'p1', {'do': 'undo'})
    assert [place['looked'] for place in undone['review']['places']] == [True, True]


def test_prepared_page_is_reused_only_if_the_draft_and_scan_match(session, tmp_path):
    api = Api(session.settings, position_file=tmp_path / 'position.json')
    api._session = session
    prepared = api.call('peek', 'p2')
    assert prepared['scan'].startswith('data:image/jpeg;base64,')
    assert api.call('show', 'p2', True, True, True) == {'unchanged': True}

    api.call('peek', 'p1')
    session.edit('p1', {'do': 'type', 'token': 'first', 'text': 'עננים'})
    changed = api.call('show', 'p1', True, True, True)
    assert changed['text']['lines'][0]['tokens'][0]['text'] == 'עננים'
    assert changed['scan'].startswith('data:image/jpeg;base64,')


def test_a_blank_page_that_was_read_is_not_a_page_still_to_read(session):
    """Its state stays "reading"; the export's list of pages not read yet looks at "empty"."""
    store = session.store
    store.change_book(pages=['p1', 'p2', 'blank', 'waiting', 'failed'])
    for page in ('blank', 'waiting', 'failed'):
        store.save_page(Page(page, state='reading'))
    store.save_reading('blank', Reading('heocr', 'heocr', status='empty'))
    store.save_reading('failed', Reading('heocr', 'heocr', status='failed', reason='bug'))
    assert [page['id'] for page in session.book_view()['pages'] if page['empty']] == ['blank']


def test_second_pass_keeps_finished_pages_and_only_replaces_a_correction(session, tmp_path, monkeypatch):
    api = Api(session.settings, position_file=tmp_path / 'position.json')
    api._session = session
    store = session.store
    assert api.call('start_second_pass') == {'error': 'bad_change'}
    for page in ('p1', 'p2'):
        api.call('edit', page, {'do': 'read_page'})
    weights, history = store.weights(), session.history()
    original = store.text('p1')
    queued = {path: path.read_bytes() for path in donation._folder().glob('*.page')}
    assert len(queued) == 2
    sent = []
    def enqueue(store, page, settings):
        sent.append(page)
        return donation.page_done(store, page, settings)
    monkeypatch.setattr(session.parts.donation, 'page_done', enqueue)

    assert api.call('start_second_pass') == ['p1', 'p2']
    assert api.call('start_second_pass') == {'error': 'bad_change'}
    assert not api.call('page_view', 'p1')['undo']
    assert api.call('review_again', 'p1', original.revision - 1)['reason'] == 'stale_page'
    assert api.call('review_again', 'p1', original.revision) == ['p2']
    assert store.text('p1') == store.done_text('p1') == original
    assert session.history() == history and not sent
    assert Store(store.folder).second_pass() == ['p2']

    changed = api.call('edit', 'p2', {'do': 'type', 'token': 'first', 'text': 'גשם'})
    assert changed['page']['state'] == 'done'
    assert store.book().progress.done == 2
    assert not sent and all(path.read_bytes() == data for path, data in queued.items())
    target = tmp_path / 'copy.txt'
    session.export_text(target)
    assert 'גשם' in target.read_text(encoding='utf-8')
    assert api.call('review_again', 'p2', changed['text']['revision']) == []
    assert sent == ['p2'] and donation.waiting() == 2
    replaced, = [p for p, data in queued.items() if p.read_bytes() != data]
    assert 'גשם' in json.loads(replaced.read_bytes().split(b'\n', 1)[0])['lines'][0]['text']
    assert store.done_text('p2') == store.text('p2')
    assert store.weights() == weights
    assert sum(entry['pages'] for entry in session.history()) == 2


def test_second_pass_undo_and_edits_to_an_already_checked_page(session, monkeypatch):
    store = session.store
    for page in ('p1', 'p2'):
        session.edit(page, {'do': 'read_page'})
    session.start_second_pass()
    monkeypatch.setattr(session.parts.donation, 'page_done', lambda *args: pytest.fail('unchanged page'))
    session.review_again('p2', store.text('p2').revision)
    session.edit('p2', {'do': 'type', 'token': 'first', 'text': 'גשם'})
    undo = session.edit('p2', {'do': 'undo'})
    assert undo['second_pass'] == ['p1', 'p2']
    assert undo['page']['state'] == 'done'
    assert session.review_again('p2', undo['text']['revision']) == ['p1']
    session.looked('p1', ['first'])
    assert session.review_again('p1', store.text('p1').revision) == []


def test_second_pass_resumes_after_reopening_and_skips_a_stale_bookmark(tmp_path):
    store = Store.create(tmp_path, 'ספר')
    store.change_book(pages=['p1', 'p2', 'p3'])
    for page in store.book().pages:
        store.save_page(Page(page, state='done'))
        store.save_text(PageText(page, [TextLine('row', [Token('t', 'גל')])]))
        store.keep_done(page)
    position = tmp_path / 'where.json'
    for expected, visit in [('p1', 'p3'), ('p3', 'p1'), ('p2', None)]:
        api = Api(Settings(), position_file=position)
        try:
            book = api._open(Store(store.folder))
            assert book['position']['page'] == expected
            if expected == 'p1':
                api.call('start_second_pass')
            if visit:
                api.call('show', visit)
                api.remember(book['id'], visit, None)
                if visit == 'p3':
                    api.call('review_again', 'p1', store.text('p1').revision)
            else:
                assert book['second_pass'] == ['p2', 'p3']
        finally:
            api._stop()


def test_second_pass_local_changes_update_snapshot_without_replacing_donation(session):
    store = session.store
    for page in ('p1', 'p2'):
        session.edit(page, {'do': 'read_page'})
    queued = {path: path.read_bytes() for path in donation._folder().glob('*.page')}
    assert len(queued) == 2
    history = session.history()
    session.start_second_pass()
    session.edit('p1', {'do': 'note', 'token': 'first', 'text': 'לבדוק שוב'})
    session.edit('p2', {'do': 'frame', 'lines': ['line'], 'align': 'center'})
    for page in ('p1', 'p2'):
        session.review_again(page, store.text(page).revision)
        assert store.done_text(page) == store.text(page)
    assert session.history() == history
    assert queued == {path: path.read_bytes() for path in donation._folder().glob('*.page')}

    session.start_second_pass()
    session.edit('p2', {'do': 'frame', 'lines': ['line'], 'align': 'both'})
    session.edit('p2', {'do': 'type', 'token': 'first', 'text': 'גשם'})
    session.review_again('p2', store.text('p2').revision)
    assert sum(path.read_bytes() != data for path, data in queued.items()) == 1
    assert store.done_text('p2').lines[0].frame_align == 'both'
