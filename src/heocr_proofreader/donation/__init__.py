"""Queue and send volunteered public-domain pages, never notes or service prompts."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import secrets
import threading

from heocr_proofreader import __version__, net
from heocr_proofreader.settings import CONSENT_VERSION, Settings, app_folder
from heocr_proofreader.store import Store

HOST = 'donate.heocr.org'
MAX_BYTES = 12 * 1024 * 1024
_lock = threading.RLock()
_sender = threading.Lock()
_generation = 0


def _clean_jpeg(data: bytes) -> bytes:
    """Remove JPEG application metadata and comments without recompressing pixels."""
    if not data.startswith(b'\xff\xd8'):
        raise ValueError('not a JPEG')
    output = bytearray(data[:2])
    i = 2
    while i < len(data):
        start = i
        if data[i] != 0xff:
            raise ValueError('invalid JPEG')
        while i < len(data) and data[i] == 0xff:
            i += 1
        if i == len(data):
            raise ValueError('invalid JPEG')
        marker = data[i]
        i += 1
        if marker == 0xd9:
            if i != len(data):
                raise ValueError('invalid JPEG')
            output.extend(data[start:i])
            return bytes(output)
        if marker == 0x01 or 0xd0 <= marker <= 0xd7:
            output.extend(data[start:i])
            continue
        if i + 2 > len(data):
            raise ValueError('invalid JPEG')
        length = int.from_bytes(data[i:i + 2], 'big')
        if length < 2 or i + length > len(data):
            raise ValueError('invalid JPEG')
        end = i + length
        # Adobe's fixed transform marker is needed for some CMYK JPEGs.
        adobe = marker == 0xee and length == 14 and data[i + 2:i + 7] == b'Adobe'
        if not (0xe0 <= marker <= 0xef or marker == 0xfe) or adobe:
            output.extend(data[start:end])
        i = end
        if marker == 0xda:
            start = i
            while i < len(data):
                if data[i] != 0xff:
                    i += 1
                    continue
                j = i + 1
                while j < len(data) and data[j] == 0xff:
                    j += 1
                if j == len(data):
                    raise ValueError('invalid JPEG')
                if data[j] == 0 or 0xd0 <= data[j] <= 0xd7:
                    i = j + 1
                    continue
                break
            output.extend(data[start:i])
    raise ValueError('invalid JPEG')


def _folder():
    return app_folder() / 'donation'


def _prefix() -> str:
    return f'v{CONSENT_VERSION}-'


def _discard_queue(*, obsolete_only: bool = False) -> None:
    folder = _folder()
    for item in folder.iterdir() if folder.is_dir() else ():
        if item.is_file() and item.suffix in ('.json', '.new'):
            if not obsolete_only or item.suffix == '.new' or not item.name.startswith(_prefix()):
                item.unlink()
        elif item.is_dir() and not item.is_symlink():
            # Legacy queue layout: two files, one directory per page.
            for name in ('page.json', 'scan.jpg'):
                (item / name).unlink(missing_ok=True)
            try:
                item.rmdir()
            except OSError:
                pass


def _consented(settings: Settings) -> bool:
    return settings.consent == 'yes' and settings.consent_version == CONSENT_VERSION


def _page_id(book: str, page: str) -> str:
    # The hash is a local lookup key. Only the independently generated ID goes on the wire.
    local = hashlib.sha256(f'{book}:{page}'.encode('utf-8')).hexdigest()
    path = app_folder() / 'donation-ids' / local
    if path.is_file():
        return path.read_text(encoding='utf-8')
    ident = secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix('.new')
    new.write_text(ident, encoding='utf-8')
    os.replace(new, path)
    return ident


def page_done(store: Store, page: str, settings: Settings) -> bool:
    with _lock:
        if settings.consent == 'no':
            forget()
            return False
        _discard_queue(obsolete_only=True)
        book = store.book()
        if not _consented(settings) or book.public_domain != 'yes':
            return False
        text, meta = store.text(page), store.page(page)
        if text is None or meta.state != 'done':
            return False

        # Bound the scan read before allocating the base64 representation.
        try:
            with store.scan(page).open('rb') as stream:
                scan = stream.read(MAX_BYTES * 3 // 4 + 1)
            if len(scan) > MAX_BYTES * 3 // 4:
                return False
            scan = _clean_jpeg(scan)
        except (OSError, ValueError):
            return False

        lines = []
        for line in text.lines:
            entry = {'text': line.text, 'kind': line.kind, 'paragraph': line.paragraph}
            if line.kind == 'footnote':
                entry['note'] = line.note
            lines.append(entry)
        ident = _page_id(book.id, page)
        payload = {
            'page_id': ident, 'scan_jpeg': base64.b64encode(scan).decode('ascii'), 'lines': lines,
            'print': meta.print or book.print, 'app_version': __version__, 'consent_version': CONSENT_VERSION,
        }
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        path = _folder() / (_prefix() + ident + '.json')
        if len(data) > MAX_BYTES:
            path.unlink(missing_ok=True)
            return False
        if not _consented(settings):
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix('.new')
        new.write_bytes(data)
        os.replace(new, path)
        return True


def _connection() -> http.client.HTTPSConnection:
    return http.client.HTTPSConnection(HOST, timeout=15)


def send_waiting(settings: Settings, cancel: threading.Event) -> int:
    if not _sender.acquire(blocking=False):
        return 0
    try:
        return _send(settings, cancel)
    finally:
        _sender.release()


def _send(settings: Settings, cancel: threading.Event) -> int:
    sent = 0
    with _lock:
        if settings.consent == 'no':
            forget()
            return 0
        _discard_queue(obsolete_only=True)
        generation = _generation
        paths = sorted(_folder().glob(_prefix() + '*.json'))
    for path in paths:
        with _lock:
            if not _consented(settings) or cancel.is_set() or generation != _generation:
                break
        connection = _connection()
        try:
            with net.allowed(HOST):
                connection.connect()
                # Serialize request start with forget(), but release the lock before waiting for a reply.
                with _lock:
                    if not _consented(settings) or cancel.is_set() or generation != _generation:
                        break
                    if not path.is_file():
                        continue
                    data = path.read_bytes()
                    connection.putrequest('POST', '/v1/page')
                    connection.putheader('Content-Type', 'application/json')
                    connection.putheader('Content-Length', str(len(data)))
                    connection.endheaders()
                connection.send(data)
                with connection.getresponse() as response:
                    status = response.status
        except (OSError, http.client.HTTPException):
            break
        finally:
            connection.close()
        success = 200 <= status < 300
        if not success and status not in (400, 413):
            break
        with _lock:
            # A newer finish must not be removed after an older request completes.
            if generation == _generation and path.is_file() and path.read_bytes() == data:
                path.unlink()
            sent += int(success)
    if settings.consent == 'no':
        forget()
    return sent


def forget() -> None:
    global _generation
    with _lock:
        _generation += 1
        _discard_queue()


def waiting() -> int:
    with _lock:
        return len(list(_folder().glob(_prefix() + '*.json')))
