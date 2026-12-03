import base64
import io
import json
import threading
from functools import partial
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from heocr_proofreader import donation
from heocr_proofreader.model import Choice, Line, Note, Page, PageText, Reading, TextLine, Token, Word
from heocr_proofreader.settings import CONSENT_VERSION, Settings
from heocr_proofreader.store import Store


@pytest.fixture
def book(tmp_path):
    store = Store.create(tmp_path, 'ספר מומצא')
    store.change_book(pages=['p1'], scan_from='מקור מומצא', public_domain='yes', instructions='SECRET-PROMPT')
    store.save_page(Page('p1', state='done'))
    Image.new('RGB', (2, 2), 'white').save(store.scan('p1'), format='JPEG')
    store.save_text(PageText('p1', [TextLine('a', [Token('t', 'מילה', [Choice('גרסה', ['heocr'])])])], [Note('n', 'PRIVATE-NOTE', 't')]))
    store.save_reading('p1', Reading('heocr', 'heocr', lines=[Line([Word('קריאה')])], raw='SECRET-RAW'))
    return store


def test_permissions(book):
    for consent in ('yes', 'no', 'unasked'):
        for domain in ('yes', 'no', 'unknown'):
            book.change_book(public_domain=domain)
            allowed = consent == domain == 'yes'
            assert donation.page_done(book, 'p1', Settings(consent=consent, consent_version=CONSENT_VERSION)) == allowed
            donation.send_waiting(Settings(consent='no'), threading.Event())
            assert donation.waiting() == 0


def test_queue_privacy_replace_and_revocation(book):
    settings = Settings(consent='yes', consent_version=CONSENT_VERSION)
    assert donation.page_done(book, 'p1', settings)
    path = next(donation._folder().glob('*.json'))
    data = path.read_bytes()
    for secret in (b'PRIVATE-NOTE', b'SECRET-PROMPT', b'SECRET-RAW', b'filename', b'email', b'path', b'key', b'note'):
        assert secret not in data
    payload = json.loads(data)
    with Image.open(io.BytesIO(base64.b64decode(payload['scan_jpeg']))) as image:
        image.verify()
    assert payload.keys() == {'page_id', 'scan_jpeg', 'lines', 'print', 'app_version', 'consent_version'}
    assert payload['lines'] == [{'text': 'מילה', 'kind': 'text', 'paragraph': 0}]
    for value in ('ספר מומצא', 'מקור מומצא', 'קריאה', 'גרסה', 'heocr', book.book().id):
        assert value.encode() not in data
    assert len(payload['page_id']) == 32
    book.save_text(PageText('p1', [TextLine('a', [Token('t', 'אחרת')])]))
    assert donation.page_done(book, 'p1', settings) and donation.waiting() == 1
    assert json.loads(path.read_bytes())['lines'][0]['text'] == 'אחרת'
    (donation._folder() / 'interrupted.new').write_bytes(b'partial')
    donation.forget()
    assert donation.waiting() == 0
    assert donation.page_done(book, 'p1', settings)
    assert json.loads(path.read_bytes())['page_id'] == payload['page_id']
    assert not (donation._folder() / 'interrupted.new').exists()


def test_network_failure_and_refusal_stay_queued(book, monkeypatch):
    settings = Settings(consent='yes', consent_version=CONSENT_VERSION)
    donation.page_done(book, 'p1', settings)
    def offline(self):
        raise OSError('offline')
    monkeypatch.setattr(donation, '_connection', partial(HTTPConnection, 'localhost'))
    with monkeypatch.context() as offline_patch:
        offline_patch.setattr(HTTPConnection, 'connect', offline)
        assert donation.send_waiting(settings, threading.Event()) == 0 and donation.waiting() == 1
    received = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers['Content-Length'])))
            self.send_response(403)
            self.end_headers()
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(donation, '_connection', partial(HTTPConnection, '127.0.0.1', server.server_port))
        assert donation.send_waiting(settings, threading.Event()) == 0 and donation.waiting() == 1
        assert len(received) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_rechecks_consent_between_pages(book, monkeypatch):
    settings = Settings(consent='yes', consent_version=CONSENT_VERSION)
    donation.page_done(book, 'p1', settings)
    path = next(donation._folder().glob('*.json'))
    (donation._folder() / (donation._prefix() + 'second.json')).write_bytes(path.read_bytes())
    received = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers['Content-Length'])))
            settings.consent = 'no'
            self.send_response(200)
            self.end_headers()
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(donation, '_connection', partial(HTTPConnection, '127.0.0.1', server.server_port))
        assert donation.send_waiting(settings, threading.Event()) == 1
        assert len(received) == 1 and donation.waiting() == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_jpeg_metadata_removed_without_touching_scan_data():
    image = b'\xff\xd8\xff\xe1\x00\x10PRIVATE-NOTE!!\xff\xda\x00\x02\x12\xff\x00\x34\xff\xd9'
    clean = donation._clean_jpeg(image)
    assert b'PRIVATE-NOTE' not in clean
    assert clean == b'\xff\xd8\xff\xda\x00\x02\x12\xff\x00\x34\xff\xd9'


def test_redirect_does_not_send_a_page_elsewhere(book, monkeypatch):
    settings = Settings(consent='yes', consent_version=CONSENT_VERSION)
    donation.page_done(book, 'p1', settings)
    received = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.path)
            self.rfile.read(int(self.headers['Content-Length']))
            self.send_response(307)
            self.send_header('Location', '/elsewhere')
            self.end_headers()
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(donation, '_connection', partial(HTTPConnection, '127.0.0.1', server.server_port))
        assert donation.send_waiting(settings, threading.Event()) == 0
        assert received == ['/v1/page'] and donation.waiting() == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_obsolete_consent_and_queue(book):
    settings = Settings(consent='yes')
    folder = donation._folder()
    (folder / 'legacy').mkdir(parents=True)
    (folder / 'legacy' / 'scan.jpg').write_bytes(b'legacy')
    (folder / 'old.json').write_text('{}', encoding='utf-8')
    assert not donation.page_done(book, 'p1', settings)
    assert not list(folder.iterdir())
    settings.consent_version = CONSENT_VERSION
    book.change_page('p1', print='pointed')
    book.save_text(PageText('p1', [TextLine('f', [Token('f', 'שוליים')], kind='footnote', note='*')]))
    assert donation.page_done(book, 'p1', settings)
    payload = json.loads(next(folder.glob('*.json')).read_bytes())
    assert payload['print'] == 'pointed'
    assert payload['lines'] == [{'text': 'שוליים', 'kind': 'footnote', 'paragraph': 0, 'note': '*'}]


@pytest.mark.parametrize('status', [400, 413, 429, 500])
def test_bad_page_does_not_block_queue(book, monkeypatch, status):
    settings = Settings(consent='yes', consent_version=CONSENT_VERSION)
    donation.page_done(book, 'p1', settings)
    path = next(donation._folder().glob('*.json'))
    (donation._folder() / (donation._prefix() + 'second.json')).write_bytes(path.read_bytes())
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers['Content-Length'])))
            self.send_response(status if len(received) == 1 else 201)
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            monkeypatch.setattr(donation, '_connection', partial(HTTPConnection, '127.0.0.1', server.server_port))
            permanent = status in (400, 413)
            assert donation.send_waiting(settings, threading.Event()) == int(permanent)
            assert len(received) == (2 if permanent else 1)
            assert donation.waiting() == (0 if permanent else 2)
        finally:
            server.shutdown()
            thread.join()


def test_forget_cancels_a_sender_that_is_connecting(book, monkeypatch):
    settings = Settings(consent='yes', consent_version=CONSENT_VERSION)
    assert donation.page_done(book, 'p1', settings)
    connecting = threading.Event()
    resume = threading.Event()
    starts = []

    class Connection:
        def connect(self):
            connecting.set()
            resume.wait(5)

        def request(self, *args, **kwargs):
            starts.append(args)

        def close(self):
            pass

    monkeypatch.setattr(donation, '_connection', Connection)
    thread = threading.Thread(target=donation.send_waiting, args=(settings, threading.Event()))
    thread.start()
    try:
        assert connecting.wait(5)
        donation.forget()
        assert donation.waiting() == 0
        assert donation.page_done(book, 'p1', settings)
    finally:
        resume.set()
        thread.join()
    assert starts == [] and donation.waiting() == 1
