from types import SimpleNamespace

from heocr_proofreader import deciding
from heocr_proofreader.model import Page, Weights, reading_from_text
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store
from heocr_proofreader.workflow import Session
from support import parts, wait_for


def book_with_drafts(folder, sizes):
    store = Store.create(folder, 'ספר מומצא')
    store.change_book(pages=list(sizes), print='old')
    for page, size in sizes.items():
        store.save_page(Page(page, state='ready'))
        readings = {}
        for reader, family, word in (('heocr-n2', 'heocr', 'הסירה'), ('gemini', 'gemini', 'הטירה')):
            text = ' '.join([word] * size) + '\n' + ' '.join([word] * 3)
            reading = reading_from_text(text, reader, family)
            store.save_reading(page, reading)
            readings[reader] = reading
        draft = deciding.decide(page, readings, 'old', Weights())
        store.save_text(draft)
    return store


def quiet_parts():
    quiet = parts(services=False, reading=SimpleNamespace(local_readers=lambda: []))
    quiet.donation.page_reopened = lambda store, page: None
    return quiet


def words(store, page):
    return [token.text for token in store.text(page).tokens()]


def teach(session, page, word):
    for token in session.store.text(page).tokens():
        session.edit(page, {'do': 'type', 'token': token.id, 'text': word})
    session.edit(page, {'do': 'read_page'})


def test_revoting_starts_with_next_page_and_skips_finished_pages(tmp_path):
    store = book_with_drafts(tmp_path, {'p1': 8, 'p2': 8, 'p3': 8, 'p4': 8})
    store.change_page('p3', state='done')
    finished = store.text('p3')
    notifications = []
    session = Session(store, Settings(), lambda event, data: notifications.append(data['page']), parts=quiet_parts())
    try:
        session.show('p1')
        teach(session, 'p1', 'הטירה')
        wait_for(lambda: 'p4' in notifications)
        assert notifications == ['p1', 'p2', 'p4']
        assert words(store, 'p2') == ['הטירה'] * 11
        assert store.text('p3') == finished
    finally:
        session.close()


def test_open_page_waits_and_revoting_keeps_edits_layout_visits_and_undo(tmp_path):
    store = book_with_drafts(tmp_path, {'p1': 8, 'p2': 8, 'p3': 8})
    session = Session(store, Settings(), parts=quiet_parts())
    try:
        session.show('p2')
        first, second = store.text('p2').lines
        ids = [token.id for token in first.tokens]
        session.edit('p2', {'do': 'choose', 'token': ids[0], 'choice': 0})
        session.looked('p2', [ids[1]])
        session.edit('p2', {'do': 'note', 'token': ids[2], 'text': 'לבדוק מחר'})
        session.edit('p2', {'do': 'kind', 'line': first.id, 'kind': 'verse'})
        session.edit('p2', {'do': 'paragraph', 'line': first.id, 'start': False})
        session.edit('p2', {'do': 'line', 'line': second.id, 'text': 'מעל הגבעה'})
        session.edit('p2', {'do': 'type', 'token': ids[3], 'text': 'הגירה'})
        before = store.text('p2')

        teach(session, 'p1', 'הטירה')
        wait_for(lambda: words(store, 'p3')[0] == 'הטירה')
        session.show('p2')
        assert store.text('p2') == before

        session.show('p3')
        session.show('p2')
        after = store.text('p2')
        assert after.notes == before.notes
        assert after.lines[1] == before.lines[1]
        assert after.lines[0].id == first.id and after.lines[0].kind == 'verse'
        assert after.lines[0].starts is False
        assert after.lines[0].tokens[:4] == before.lines[0].tokens[:4]
        assert words(store, 'p2')[4:8] == ['הטירה'] * 4
        session.edit('p2', {'do': 'undo'})
        assert words(store, 'p2')[3:8] == ['הטירה'] * 5
        assert store.text('p2').lines[0].tokens[1].looked
    finally:
        session.close()


def test_checked_regression_restores_priors_and_undo_removes_the_check(tmp_path):
    store = book_with_drafts(tmp_path, {'p1': 30, 'p2': 8, 'p3': 8})
    session = Session(store, Settings(), parts=quiet_parts())
    try:
        session.show('p1')
        teach(session, 'p1', 'הטירה')
        session.show('p2')
        assert words(store, 'p2')[0] == 'הטירה'
        teach(session, 'p2', 'הסירה')
        weights = store.weights()
        assert weights.checks == {'p2': [0, 11]}
        assert weights.for_vote() == Weights()
        shadow = Weights(weights.letters, weights.points)
        assert deciding.decide('p3', store.readings('p3'), 'old', shadow).text.startswith('הטירה')
        session.show('p3')
        assert words(store, 'p3') == ['הסירה'] * 11
        session.edit('p2', {'do': 'undo'})
        assert store.weights().checks == {}
        assert words(store, 'p3') == ['הסירה'] * 11  # the visible page is still pinned
        session.show('p2')
        session.show('p3')
        assert words(store, 'p3') == ['הטירה'] * 11
    finally:
        session.close()
