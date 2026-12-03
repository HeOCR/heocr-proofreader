"""Queue and send volunteered public-domain pages, never notes or service prompts."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import urllib.error
import urllib.request

from heocr_proofreader import __version__, net
from heocr_proofreader.settings import Settings, app_folder
from heocr_proofreader.store import Store

HOST = 'donate.heocr.org'
URL = f'https://{HOST}/v1/page'
MAX_BYTES = 12 * 1024 * 1024
READERS = frozenset(('heocr', 'heocr-n2', 'gemini', 'gemini-pasted', 'claude'))
_lock = threading.RLock()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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


def _clear():
    for pattern in ('*.json', '*.new'):
        for item in _folder().glob(pattern):
            item.unlink(missing_ok=True)
    # The first version used one directory per page. Remove only its known files.
    for folder in _folder().iterdir() if _folder().is_dir() else ():
        if folder.is_dir() and not folder.is_symlink():
            for name in ('page.json', 'scan.jpg'):
                (folder / name).unlink(missing_ok=True)
            try:
                folder.rmdir()
            except OSError:
                pass


def page_done(store: Store, page: str, settings: Settings) -> bool:
    with _lock:
        if settings.consent == 'no':
            _clear()
        book = store.book()
        if settings.consent != 'yes' or book.public_domain != 'yes':
            return False
        text = store.text(page)
        if text is None or store.page(page).state != 'done':
            return False
        # Page ids on the wire do not contain the source's names or paths.
        page_id = hashlib.sha256((book.id + ':' + page).encode('utf-8')).hexdigest()[:32]
        path = _folder() / (page_id + '.json')
        try:
            scan = _clean_jpeg(store.scan(page).read_bytes())
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
            return False
        readings = []
        for name, reading in store.readings(page).items():
            if name in READERS and reading.status == 'ok':
                readings.append({'reader': name, 'lines': [line.text for line in reading.lines]})
        lines = []
        for line in text.lines:
            lines.append({'kind': line.kind, 'paragraph': line.paragraph, 'tokens': [
                {'text': token.text, 'choices': [{'text': choice.text, 'readers': [r for r in choice.readers if r in READERS]} for choice in token.choices]}
                for token in line.tokens]})
        payload = {'book_id': book.id, 'page_id': page_id, 'title': book.title, 'scan_from': book.scan_from,
                   'app_version': __version__, 'scan_jpeg': base64.b64encode(scan).decode('ascii'),
                   'lines': lines, 'readings': readings}
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        folder = _folder()
        if len(data) > MAX_BYTES:
            path.unlink(missing_ok=True)
            return False
        folder.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix('.new')
        new.write_bytes(data)
        os.replace(new, path)
        return True


def send_waiting(settings: Settings, cancel: threading.Event) -> int:
    sent = 0
    with _lock:
        if settings.consent == 'no':
            _clear()
            return 0
        if settings.consent != 'yes':
            return 0
        paths = sorted(_folder().glob('*.json'))
    for path in paths:
        with _lock:
            if settings.consent == 'no':
                _clear()
                break
            if settings.consent != 'yes' or cancel.is_set():
                break
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                continue
        request = urllib.request.Request(URL, data=data, headers={'Content-Type': 'application/json'}, method='POST')
        try:
            # Avoid proxy configuration: the sole destination is the donation host.
            with net.allowed(HOST):
                with urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect()).open(request, timeout=15) as response:
                    if not 200 <= response.status < 300:
                        break
        except (OSError, urllib.error.HTTPError, ValueError):
            break
        with _lock:
            # A newer finish must not be removed after an older request completes.
            if path.exists() and path.read_bytes() == data:
                path.unlink()
            sent += 1
    with _lock:
        if settings.consent == 'no':
            _clear()
    return sent


def forget() -> None:
    shutil.rmtree(_folder(), ignore_errors=True)


def waiting() -> int:
    with _lock:
        return len(list(_folder().glob('*.json')))
