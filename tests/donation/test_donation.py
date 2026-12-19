import io
import json
import threading
from random import Random
from functools import partial
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from heocr_proofreader import donation
from heocr_proofreader.model import Choice, Line, Note, Page, PageText, Reading, TextLine, Token, Word
from heocr_proofreader.settings import Settings
from heocr_proofreader.store import Store

VERSION = donation.CONSENT_VERSION


@pytest.fixture(autouse=True)
def new_consent_copy(monkeypatch):
    monkeypatch.setattr(donation.app_settings, 'CONSENT_VERSION', VERSION, raising=False)


@pytest.fixture
def book(tmp_path):
    store = Store.create(tmp_path, 'PRIVATE-FILENAME')
    store.change_book(pages=['p1', 'p2'], scan_from='מקור מומצא', public_domain='yes', instructions='SECRET-PROMPT')
    for page in store.book().pages:
        store.save_page(Page(page, state='done'))
        Image.new('RGB', (2, 2), 'white').save(store.scan(page), format='JPEG')
        store.save_text(PageText(page, [
            TextLine('a', [Token('t', 'מילה', [Choice('גרסה', ['heocr'])])]),
            TextLine('f', [Token('f', '* שוליים')], kind='footnote', paragraph=1, note='*'),
        ], [Note('n', 'PRIVATE-NOTE', 't')]))
        store.save_reading(page, Reading('heocr', 'heocr', lines=[Line([Word('קריאה')])], raw='SECRET-RAW'))
    return store


def answer(consent='yes', version=VERSION):
    settings = Settings(consent=consent)
    settings.consent_version = version
    return settings


@pytest.fixture
def consent():
    return answer()


@pytest.fixture
def receiver(monkeypatch):
    def serve(respond):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                status = respond(self.path, self.headers, body)
                self.send_response(status)
                if self.path.endswith('/scan') and status == 201:
                    self.send_header('ETag', '"scan"')
                if status == 307:
                    self.send_header('Location', '/elsewhere')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        monkeypatch.setattr(donation, '_connection', partial(HTTPConnection, '127.0.0.1', server.server_port))

    servers = []
    yield serve
    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join()


def test_permissions(book):
    for consent in ('yes', 'no', 'unasked'):
        for domain in ('yes', 'no', 'unknown'):
            book.change_book(public_domain=domain)
            assert donation.page_done(book, 'p1', answer(consent)) == (consent == domain == 'yes')
            donation.forget()
            assert donation.waiting() == 0


def test_wire_privacy_title_and_replacement(book, consent, receiver, monkeypatch):
    received = []
    page = book.text('p1')
    page.lines.insert(1, TextLine('confirmed-empty', [Token('empty', '', by='user')]))
    page.lines.append(TextLine('empty-footnote', kind='footnote', paragraph=2, note='1'))
    book.save_text(page, {'do': 'type', 'token': 't', 'text': 'מילה', 'source': 'human'})
    book.save_text(book.text('p1'), {'do': 'note', 'token': 't', 'text': 'PRIVATE-COMMENT'})
    book.save_text(book.text('p1'), {'do': 'edit_note', 'note': 'n', 'text': 'PRIVATE-EDIT', 'source': 'human'})

    def record(path, headers, body):
        received.append((path, headers, body))
        return 201

    receiver(record)
    assert donation.donated_pages(book) == 0
    assert donation.page_done(book, 'p1', consent)
    assert donation.send_waiting(consent, threading.Event()) == 1
    assert donation.donated_pages(book) == 1
    (scan_route, scan_headers, image), (text_route, text_headers, data) = received
    with Image.open(io.BytesIO(image)) as scan:
        scan.verify()
    assert scan_headers['Content-Type'] == 'image/jpeg'
    assert scan_headers['X-HeOCR-Consent-Version'] == str(VERSION)
    assert text_headers['If-Match'] == '"scan"'
    payload = json.loads(data)
    ident = payload['page_id']
    assert scan_route == f'/v{VERSION}/page/{ident}/scan'
    assert text_route == f'/v{VERSION}/page/{ident}/text'
    assert payload.keys() == {'page_id', 'book_key', 'contributor', 'title', 'lines', 'print', 'ocr', 'log',
                              'app_version', 'consent_version'}
    assert payload['title'] == ''
    # v3: a random contributor code and book key, the OCR draft without the service's raw answer, the timestamped log
    assert payload['contributor'] == donation.contributor_code() and len(payload['contributor']) == 32
    assert len(payload['book_key']) == 32 and payload['book_key'] != payload['contributor']
    assert payload['ocr'] == [{'reader': 'heocr', 'family': 'heocr', 'version': '',
                               'lines': [{'text': 'קריאה', 'kind': 'text'}]}]
    assert [{k: v for k, v in row.items() if k != 'at'} for row in payload['log']] == [
        {'do': 'type', 'token': 't', 'text': 'מילה', 'source': 'human'},
        {'do': 'note', 'token': 't', 'source': 'unknown'}, {'do': 'edit_note', 'note': 'n', 'source': 'human'}]
    assert b'PRIVATE-EDIT' not in data
    assert all(len(row['at']) == 20 and row['at'].endswith('Z') for row in payload['log'])
    assert payload['lines'] == [
        {'text': 'מילה', 'kind': 'text', 'paragraph': 0},
        {'text': '* שוליים', 'kind': 'footnote', 'paragraph': 1, 'note': '*'},
    ]
    for value in ('PRIVATE-FILENAME', 'PRIVATE-NOTE', 'PRIVATE-COMMENT', 'SECRET-PROMPT', 'SECRET-RAW',
                  'מקור מומצא', 'גרסה', book.book().id):
        assert value.encode() not in data and value.encode() not in image

    explicit = book.book()
    explicit.donation_title = 'שם שהוקלד'
    monkeypatch.setattr(book, 'book', lambda: explicit)
    book.save_text(PageText('p1', [TextLine('a', [Token('t', 'אחרת')])]))
    assert donation.page_done(book, 'p1', consent)
    assert donation.page_done(book, 'p1', consent) and donation.waiting() == 1
    assert donation.send_waiting(consent, threading.Event()) == 1 and donation.waiting() == 0
    assert donation.donated_pages(book) == 1
    revision = json.loads(received[-1][2])
    assert revision['page_id'] == ident and revision['title'] == explicit.donation_title
    assert revision['book_key'] == payload['book_key'] and revision['contributor'] == payload['contributor']

    # superscript letters go in the log as one closing row, as character ranges in each line's text
    book.save_text(PageText('p1', [TextLine('a', [Token('t', 'אחרת', sup=[[3, 4]]), Token('u', 'מילה', sup=[[0, 1]])])]))
    assert donation.page_done(book, 'p1', consent)
    assert donation.send_waiting(consent, threading.Event()) == 1
    raised = json.loads(received[-1][2])['log'][-1]
    assert raised == {'do': 'superscripts', 'lines': [{'line': 0, 'ranges': [[3, 4], [5, 6]]}], 'source': 'human'}
    assert revision['lines'][0]['text'] == 'אחרת'
    # typed marks stay in the text and the page says which markup version they are
    book.save_text(PageText('p1', [TextLine('a', [Token('t', '**אחרת**'), Token('u', 'מילה^{12}')])]))
    assert donation.page_done(book, 'p1', consent)
    assert donation.send_waiting(consent, threading.Event()) == 1
    marked = json.loads(received[-1][2])
    assert marked['markup_version'] == 1 and marked['lines'][0]['text'] == '**אחרת** מילה^{12}'
    assert 'markup_version' not in revision


def test_obsolete_consent_and_queue(book, consent, monkeypatch):
    folder = donation._folder()
    (folder / 'legacy').mkdir(parents=True)
    (folder / 'legacy' / 'scan.jpg').write_bytes(b'legacy')
    (folder / 'v1-old.json').write_text('{}', encoding='utf-8')
    assert not donation.page_done(book, 'p1', answer(version=1))
    assert not list(folder.iterdir())
    monkeypatch.setattr(donation.app_settings, 'CONSENT_VERSION', 1)
    assert not donation.page_done(book, 'p1', consent)


@pytest.mark.parametrize(('failure', 'status'), [('scan', 400), ('scan', 413), ('scan', 307), ('scan', 429),
                                                ('text', 400), ('text', 409), ('text', 500)])
def test_queue_retries_and_skips_rejected_pages(book, consent, receiver, failure, status):
    assert donation.page_done(book, 'p1', consent)
    assert donation.page_done(book, 'p2', consent)
    requests = []

    def respond(path, headers, body):
        requests.append(path)
        if path.endswith('/' + failure) and len(requests) == (1 if failure == 'scan' else 2):
            return status
        return 201

    receiver(respond)
    permanent = status in (400, 413)
    assert donation.send_waiting(consent, threading.Event()) == int(permanent)
    assert len(requests) == (1 if failure == 'scan' else 2) + (2 if permanent else 0)
    assert donation.waiting() == (0 if permanent else 2)
    if not permanent:
        assert donation.send_waiting(consent, threading.Event()) == 2
        assert donation.waiting() == 0


def test_withdrawal_between_scan_and_text(book, consent, receiver):
    assert donation.page_done(book, 'p1', consent)
    assert donation.page_done(book, 'p2', consent)
    (donation._folder() / 'interrupted.new').write_bytes(b'partial')
    seen = []

    def withdraw(path, headers, body):
        seen.append(path)
        consent.consent = 'no'
        donation.forget()
        return 201

    receiver(withdraw)
    assert donation.send_waiting(consent, threading.Event()) == 0
    assert len(seen) == 1 and seen[0].endswith('/scan')
    assert not list(donation._folder().iterdir())


def test_jpeg_metadata_removed_without_touching_scan_data():
    image = b'\xff\xd8\xff\xe1\x00\x10PRIVATE-NOTE!!\xff\xda\x00\x02\x12\xff\x00\x34\xff\xd9'
    assert donation._clean_jpeg(image) == b'\xff\xd8\xff\xda\x00\x02\x12\xff\x00\x34\xff\xd9'


def test_small_scan_keeps_its_jpeg_encoding():
    original = io.BytesIO()
    Image.new('L', (60, 90), 160).save(original, format='JPEG', quality=97)
    assert donation._donation_jpeg(original) == donation._clean_jpeg(original.getvalue())


@pytest.mark.parametrize(('size', 'noisy'), [((3200, 1600), False), ((2300, 2300), True)])
def test_donation_scan_caps_dimensions_and_bytes(size, noisy):
    if noisy:
        image = Image.frombytes('L', size, Random(17).randbytes(size[0] * size[1]))
    else:
        image = Image.new('L', size, 220)
    original = io.BytesIO()
    image.save(original, format='JPEG', quality=97)
    if noisy:
        assert len(original.getvalue()) > donation.MAX_SCAN_BYTES
    encoded = donation._donation_jpeg(original)
    assert len(encoded) <= 2_500_000
    with Image.open(io.BytesIO(encoded)) as result:
        assert result.format == 'JPEG'
        assert max(result.size) <= 3000
        assert all(output <= source for output, source in zip(result.size, size))
        if not noisy:
            assert result.size == (3000, 1500)
        result.load()


def test_legacy_queued_scan_is_resized_before_sending(book, consent, receiver):
    assert donation.page_done(book, 'p1', consent)
    entry = next(donation._folder().glob('*.page'))
    text, _, _ = entry.read_bytes().partition(b'\n')
    old_scan = io.BytesIO()
    Image.new('L', (3600, 2400), 220).save(old_scan, format='JPEG', quality=90)
    entry.write_bytes(text + b'\n' + old_scan.getvalue())
    uploads = []

    def record(path, headers, body):
        uploads.append((path, body))
        return 201

    receiver(record)
    assert donation.send_waiting(consent, threading.Event()) == 1
    assert uploads[0][0].endswith('/scan')
    assert len(uploads[0][1]) <= 2_500_000
    with Image.open(io.BytesIO(uploads[0][1])) as result:
        assert result.size == (3000, 2000)
    assert uploads[1][1] == text


def test_forget_cancels_a_sender_that_is_connecting(book, consent, monkeypatch):
    assert donation.page_done(book, 'p1', consent)
    connecting = threading.Event()
    resume = threading.Event()
    starts = []

    class Connection:
        def connect(self):
            connecting.set()
            resume.wait(5)

        def putrequest(self, *args):
            starts.append(args)

        def close(self):
            pass

    monkeypatch.setattr(donation, '_connection', Connection)
    thread = threading.Thread(target=donation.send_waiting, args=(consent, threading.Event()))
    thread.start()
    try:
        assert connecting.wait(5)
        donation.forget()
        assert donation.waiting() == 0
        assert donation.page_done(book, 'p1', consent)
    finally:
        resume.set()
        thread.join()
    assert starts == [] and donation.waiting() == 1


def test_pages_finished_before_the_yes_can_be_sent_later(book, consent, receiver, tmp_path):
    # Done before any yes: nothing was queued then.
    assert not donation.page_done(book, 'p1', answer(consent='unasked', version=0))
    other = Store.create(tmp_path / 'other', 'ספר אחר')
    other.change_book(pages=['q1'], public_domain='unknown')
    other.save_page(Page('q1', state='done'))
    assert [page for _, page in donation.finished_pages([book, other])] == ['p1', 'p2']
    assert donation.status() == {'sent': 0, 'waiting': 0, 'last_sent': None}

    assert donation.queue_finished([book, other], answer(consent='unasked', version=0)) == 0
    assert donation.queue_finished([book, other], consent) == 2
    assert donation.finished_pages([book]) == []  # queued pages are not offered twice
    assert donation.status()['waiting'] == 2

    receiver(lambda path, headers, body: 201)
    assert donation.send_waiting(consent, threading.Event()) == 2
    state = donation.status()
    assert (state['sent'], state['waiting']) == (2, 0) and state['last_sent'].endswith('+00:00')
    assert donation.finished_pages([book]) == []  # nor sent ones
    assert donation.queue_finished([book], consent) == 0
