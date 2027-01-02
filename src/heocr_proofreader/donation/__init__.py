"""Queue and send volunteered public-domain pages: the scan, the OCR draft, the final text and the page's action log,
under a random contributor code. Never notes, service prompts, file names or account details."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import threading
from collections.abc import Iterable
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from PIL import Image

from heocr_proofreader import __version__, net, pictures, settings as app_settings
from heocr_proofreader.marks import MARKUP_VERSION, has_marks
from heocr_proofreader.settings import Settings, app_folder
from heocr_proofreader.store import REMOVED, Store

HOST = 'donate.heocr.org'
CONSENT_VERSION = 4
MAX_SCAN_BYTES = 2_500_000
MAX_SCAN_SIDE = 3000
_LEGACY_SCAN_BYTES = 12 * 1024 * 1024
MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_LOG_ROWS = 50_000
OCR_STATUSES = ('ok', 'empty')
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
                i = data.find(b'\xff', i)
                if i < 0:
                    raise ValueError('invalid JPEG')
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


def _donation_jpeg(stream: BinaryIO) -> bytes:
    """Keep a small scan's JPEG pixels or resize and encode within the upload budget."""
    with Image.open(stream, formats=['JPEG']) as image:
        if max(image.size) <= MAX_SCAN_SIDE:
            stream.seek(0)
            original = stream.read(MAX_SCAN_BYTES + 1)
            if len(original) <= MAX_SCAN_BYTES:
                return _clean_jpeg(original)

        image.thumbnail((MAX_SCAN_SIDE, MAX_SCAN_SIDE), Image.Resampling.LANCZOS)
        while True:
            for quality in (90, 85, 80, 75):
                output = BytesIO()
                image.save(output, format='JPEG', quality=quality, optimize=True)
                if output.tell() <= MAX_SCAN_BYTES:
                    return _clean_jpeg(output.getvalue())
            # Preserve more detail than pushing the JPEG quality much lower.
            side = max(image.size)
            if side == 1:
                raise ValueError('JPEG exceeds donation limit')
            smaller = max(1, side * 4 // 5)
            image.thumbnail((smaller, smaller), Image.Resampling.LANCZOS)


def _folder():
    return app_folder() / 'donation'


def _prefix() -> str:
    return f'v{CONSENT_VERSION}-'


def _discard_queue(*, obsolete_only: bool = False) -> None:
    folder = _folder()
    for item in folder.iterdir() if folder.is_dir() else ():
        if item.is_file() and item.suffix in ('.json', '.new', '.page', '.book'):
            current = item.suffix in ('.page', '.book') and item.name.startswith(_prefix())
            if not obsolete_only or not current:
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
    return (settings.consent == 'yes' and getattr(settings, 'consent_version', None) == CONSENT_VERSION
            and getattr(app_settings, 'CONSENT_VERSION', None) == CONSENT_VERSION)


def _id_file(book: str, page: str) -> Path:
    # The hash is a local lookup key. Only the independently generated ID goes on the wire.
    local = hashlib.sha256(f'{book}:{page}'.encode('utf-8')).hexdigest()
    return app_folder() / 'donation-ids' / local


def _page_id(book: str, page: str) -> str:
    path = _id_file(book, page)
    if path.is_file():
        return path.read_text(encoding='utf-8')
    ident = secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix('.new')
    new.write_text(ident, encoding='utf-8')
    os.replace(new, path)
    return ident


def _random_key(path: Path) -> str:
    """A random 32-hex key kept in ``path``: made once, never derived from a name, a file or the machine."""
    if path.is_file():
        found = path.read_text(encoding='utf-8')
        if _valid_id(found):
            return found
    ident = secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix('.new')
    new.write_text(ident, encoding='utf-8')
    os.replace(new, path)
    return ident


def contributor_code() -> str:
    """This installation's contributor code. Every donated page carries it, and nothing that names the person."""
    return _random_key(app_folder() / 'contributor-code')


def _book_key(book: str) -> str:
    # Groups a book's pages on the server. The local book ID itself never goes on the wire.
    local = hashlib.sha256(f'book:{book}'.encode('utf-8')).hexdigest()
    return _random_key(app_folder() / 'donation-books' / local)


def _ocr_draft(store: Store, page: str) -> list[dict]:
    """The machine readings the page's draft was made from: text and line kinds, never a service's raw answer."""
    draft = []
    for reading in sorted(store.readings(page).values(), key=lambda r: r.reader):
        if reading.status not in OCR_STATUSES:
            continue
        draft.append({'reader': reading.reader, 'family': reading.family, 'version': reading.version,
                      'lines': [{'text': line.text, 'kind': line.kind} for line in reading.lines]})
    return draft


def _action_log(store: Store, page: str) -> list[dict]:
    """Every change the proofreader made on the page, in order, as the store recorded it."""
    path = store.page_folder(page) / 'log.jsonl'
    rows = []
    try:
        with path.open(encoding='utf-8') as log:
            for line in log:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    if row.get('do') == 'frame':
                        continue  # local Word layout, outside the contribution format
                    if row.get('do') in ('note', 'edit_note'):
                        # The action stays in the log; the comment's words stay on this computer.
                        row = {key: value for key, value in row.items() if key != 'text'}
                    source = row.get('source')
                    rows.append({**row, 'source': source if source in ('human', 'reader', 'gemini') else 'unknown'})
    except FileNotFoundError:
        return []
    return rows[-MAX_LOG_ROWS:]


def _valid_id(ident: str) -> bool:
    return len(ident) == 32 and all(c in '0123456789abcdef' for c in ident)


def _sent(book: str, page: str) -> bool:
    try:
        ident = _id_file(book, page).read_text(encoding='utf-8')
    except (OSError, ValueError):
        return False
    return _valid_id(ident) and (app_folder() / 'donation-sent' / ident).is_file()


def _sent_before(book: str, page: str, same_scan: dict[str, set[str]]) -> bool:
    """The page's scan was sent, and was cut or joined since. The service replaces a page only by its own ID: under the new page's it
    would have the same print twice. So what was sent stays, and the new page is not sent."""
    return any(_sent(book, other) for other in same_scan.get(page, ()) if other != page)


def donated_pages(store: Store) -> int:
    """Count successful uploads recorded on this computer for this book."""
    book, same_scan = store.book(), store.same_scan()
    sent = app_folder() / 'donation-sent'
    if not sent.is_dir():
        return 0
    total = 0
    with _lock:
        for page in {*book.pages}.union(*(same_scan.get(page, ()) for page in book.pages)):
            total += _sent(book.id, page)
    return total


def page_reopened(store: Store, page: str) -> None:
    with _lock:
        path = _id_file(store.book().id, page)
        if path.is_file():
            ident = path.read_text(encoding='utf-8')
            _take_out(_folder() / (_prefix() + ident + '.page'))


def _take_out(path: Path) -> None:
    for item in (path, path.with_suffix('.book')):
        item.unlink(missing_ok=True)


def _remember_book(path: Path, folder: Path, book: str, page: str) -> None:
    """Beside a waiting page: where its book is. It stays on this computer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix('.new')
    new.write_text(json.dumps({'folder': str(folder.absolute()), 'book': book, 'page': page}, ensure_ascii=False), encoding='utf-8')
    os.replace(new, path.with_suffix('.book'))


def _standing(path: Path) -> str:
    """Whether a waiting page may be sent, asked of its book each time, for the app can have stopped between a change of the book and
    that of the queue: "send"; "gone", when the book was removed, it is no longer a page of the book or its scan was sent already; or "wait", when the book
    can't be read now or doesn't say that it is in the public domain."""
    try:
        origin = json.loads(path.with_suffix('.book').read_text(encoding='utf-8'))
        store, page = Store(origin['folder']), origin['page']
        if (store.folder / REMOVED).exists():
            return 'gone'
        if store.cloud_only() or store.without_details():
            return 'wait'
        book = store.book()
        if book.id != origin['book'] or book.public_domain != 'yes':
            return 'wait'
        return 'gone' if page not in book.pages or _sent_before(book.id, page, store.same_scan()) else 'send'
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 'wait'


def _find_books(paths: list[Path], settings: Settings) -> None:
    """Look in the library for the books of pages that were queued by an older version, or whose book was moved since."""
    lost = {path.stem.removeprefix(_prefix()): path for path in paths if not _has_book(path)}
    if not lost:
        return
    try:
        folders = Store.books(settings.library_folder)
    except OSError:
        return
    for folder in folders:
        try:
            store = Store(folder)
            if store.cloud_only() or store.without_details():
                continue
            book, same_scan = store.book(), store.same_scan()
            for page in {*book.pages}.union(*same_scan.values()):
                ident = _id_file(book.id, page)
                if ident.is_file() and (path := lost.get(ident.read_text(encoding='utf-8'))):
                    with _lock:
                        if path.is_file():
                            _remember_book(path, folder, book.id, page)
        except (OSError, ValueError, TypeError, AttributeError):
            continue


def unsent(folder: Path, settings: Settings) -> int:
    """How many pages of the book in ``folder`` wait to be sent. The book itself is not read."""
    _find_books(list(_folder().glob(_prefix() + '*.page')), settings)
    return len(_of_book(folder))


def book_removed(folder: Path) -> None:
    """The person removed the book: its pages that were not sent don't leave this computer any more. One whose text is on its way
    at this moment can still arrive; between its image and its text it is stopped."""
    with _lock:
        for path in _of_book(folder):
            _take_out(path)


def _of_book(folder: Path) -> list[Path]:
    found = []
    for path in _folder().glob(_prefix() + '*.page'):
        try:
            origin = json.loads(path.with_suffix('.book').read_text(encoding='utf-8'))
            if os.path.normcase(origin['folder']) == os.path.normcase(folder.absolute()):
                found.append(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _has_book(path: Path) -> bool:
    try:
        origin = json.loads(path.with_suffix('.book').read_text(encoding='utf-8'))
        return (Path(origin['folder']) / 'book.json').is_file()
    except (OSError, ValueError, KeyError, TypeError):
        return False


def page_done(store: Store, page: str, settings: Settings) -> bool:
    with _lock:
        if settings.consent == 'no':
            forget()
            return False
        _discard_queue(obsolete_only=True)
        book = store.book()
        if not _consented(settings) or book.public_domain != 'yes':
            return False
        text, meta = store.done_text(page) or store.text(page), store.page(page)
        if text is None or meta.state != 'done' or _sent_before(book.id, page, store.same_scan()):
            return False

        ident = _page_id(book.id, page)
        path = _folder() / (_prefix() + ident + '.page')
        try:
            with store.scan(page).open('rb') as stream:
                scan = _donation_jpeg(stream)
        except (OSError, ValueError, Image.DecompressionBombError):
            _take_out(path)
            return False

        lines, raised = [], []
        for line in pictures.shown(text).lines:
            line_text = line.text
            if not line_text.strip():
                continue
            ranges, at = [], 0  # superscript letters, as character ranges in this line's text
            for token in line.tokens:
                if not token.text:
                    continue
                ranges += [[at + a, at + b] for a, b in token.sup if 0 <= a < b <= len(token.text)]
                at += len(token.text) + 1
            if ranges:
                raised.append({'line': len(lines), 'ranges': ranges})
            entry = {'text': line_text, 'kind': line.kind, 'paragraph': line.paragraph}
            if line.kind == 'footnote':
                entry['note'] = line.note
            lines.append(entry)
        # Book.title can be inferred from a filename. Only the explicit field is eligible.
        title = getattr(book, 'donation_title', '') or ''
        payload = {
            'page_id': ident, 'book_key': _book_key(book.id), 'contributor': contributor_code(), 'title': title,
            'lines': lines, 'print': meta.print or book.print, 'ocr': _ocr_draft(store, page),
            'log': _action_log(store, page) + ([{'do': 'superscripts', 'lines': raised, 'source': 'human'}] if raised else []),
            'app_version': __version__, 'consent_version': CONSENT_VERSION,
        }
        if any(has_marks(entry['text']) for entry in lines):
            payload['markup_version'] = MARKUP_VERSION  # **bold**, ^{12}, [^1] and "[^1]: note" lines are in the text
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(data) > MAX_TEXT_BYTES or len(title.encode('utf-16-le')) > 2000:
            _take_out(path)
            return False
        if not _consented(settings):
            return False
        _remember_book(path, store.folder, book.id, page)
        new = path.with_suffix('.new')
        # Keep both parts in one atomic queue entry. JSON escapes embedded newlines.
        with new.open('wb') as entry:
            entry.write(data + b'\n')
            entry.write(scan)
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


def _post(route, body, content_type, can_start, etag=None):
    connection = _connection()
    try:
        with net.allowed(HOST):
            connection.connect()
            # Serialize request start with forget(); network body and response stay outside the lock.
            with _lock:
                if not can_start():
                    return None, None
                connection.putrequest('POST', route)
                connection.putheader('Content-Type', content_type)
                connection.putheader('Content-Length', str(len(body)))
                connection.putheader('X-HeOCR-Consent-Version', str(CONSENT_VERSION))
                if etag is not None:
                    connection.putheader('If-Match', etag)
                connection.endheaders()
            connection.send(body)
            with connection.getresponse() as response:
                return response.status, response.getheader('ETag')
    except (OSError, http.client.HTTPException):
        return None, None
    finally:
        connection.close()


def _send(settings: Settings, cancel: threading.Event) -> int:
    sent = 0
    with _lock:
        if settings.consent == 'no':
            forget()
            return 0
        _discard_queue(obsolete_only=True)
        generation = _generation
        paths = sorted(_folder().glob(_prefix() + '*.page'))

    def active():
        return _consented(settings) and not cancel.is_set() and generation == _generation

    _find_books(paths, settings)
    for path in paths:
        with _lock:
            if not active():
                break
            standing = _standing(path)
            if standing == 'gone':
                _take_out(path)
            if standing != 'send':
                continue
            try:
                with path.open('rb') as entry:
                    snapshot = os.fstat(entry.fileno())
                    data = entry.readline(MAX_TEXT_BYTES + 1).removesuffix(b'\n')
                    scan = entry.read(_LEGACY_SCAN_BYTES + 1)
            except FileNotFoundError:
                continue

        def unchanged():
            try:
                current = path.stat()
            except FileNotFoundError:
                return False
            return (os.path.samestat(current, snapshot) and current.st_mtime_ns == snapshot.st_mtime_ns
                    and current.st_size == snapshot.st_size)

        def can_start():
            return active() and unchanged() and _standing(path) == 'send'

        ident = path.stem.removeprefix(_prefix())
        route = f'/v{CONSENT_VERSION}/page/{ident}'
        try:
            if len(scan) > _LEGACY_SCAN_BYTES:
                raise ValueError('Invalid queued JPEG size')
            # Apply the new limits to scans queued before the app update as well.
            scan = _donation_jpeg(BytesIO(scan))
        except (OSError, ValueError, Image.DecompressionBombError):
            status, etag = 400, None
        else:
            status, etag = _post(route + '/scan', scan, 'image/jpeg', can_start)
        if status == 201 and etag:
            status, _ = _post(route + '/text', data, 'application/json', can_start, etag)
        else:
            # A scan alone is never a successful donation.
            if status not in (400, 413):
                break
        if status not in (201, 400, 413):
            break
        with _lock:
            if generation == _generation and unchanged():
                _take_out(path)
            if status in (400, 413) and _valid_id(ident):
                # The server refused this page for good: remember it so the waiting list can say why.
                try:
                    (app_folder() / 'donation-refused').mkdir(parents=True, exist_ok=True)
                    (app_folder() / 'donation-refused' / ident).touch(exist_ok=True)
                except OSError:
                    pass
            if status == 201:
                sent += 1
                if _valid_id(ident):
                    folder = app_folder() / 'donation-sent'
                    try:
                        folder.mkdir(parents=True, exist_ok=True)
                        (folder / ident).touch(exist_ok=True)
                    except OSError:
                        pass  # a local counter cannot block the completed donation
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
        return len(list(_folder().glob(_prefix() + '*.page')))


def _queued_or_sent(book: str, page: str) -> bool:
    # Only reads an ID that exists: listing pages never makes one.
    try:
        ident = _id_file(book, page).read_text(encoding='utf-8')
    except (OSError, ValueError):
        return False
    return _valid_id(ident) and ((app_folder() / 'donation-sent' / ident).is_file()
                                 or (_folder() / (_prefix() + ident + '.page')).is_file())


def finished_pages(stores: Iterable[Store]) -> list[tuple[Store, str]]:
    """Pages marked done in public-domain books that were never queued or sent: those finished before a yes, or on another version."""
    found = []
    for store in stores:
        try:
            book = store.book()
            if book.public_domain != 'yes':
                continue
            states, same_scan = book.progress.states if book.progress else {}, store.same_scan()
            for page in book.pages:
                if (states.get(page, 'done') == 'done' and store.page(page).state == 'done'
                        and not _queued_or_sent(book.id, page) and not _sent_before(book.id, page, same_scan)):
                    found.append((store, page))
        except (OSError, ValueError, TypeError, AttributeError):
            continue  # a damaged or moved book is left out, never fatal
    return found


def pending_pages(stores: Iterable[Store], consent: bool = True) -> list[dict]:
    """Pages of public-domain books not yet donated, with why each waits.

    ``reason`` is "queued" (waiting to upload), "finished" (marked done but never queued: finished before the yes,
    or on an older version), "refused" (the server turned it down as invalid or too large) or, whatever the page's
    state and only without ``consent`` (the current yes), "consent" (nothing is sent until the person says yes).
    ``number`` counts from 1 in the book's page order."""
    found = []
    refused = app_folder() / 'donation-refused'
    for store in stores:
        try:
            book = store.book()
            if book.public_domain != 'yes':
                continue
            states, same_scan = book.progress.states if book.progress else {}, store.same_scan()
            for number, page in enumerate(book.pages, 1):
                if states.get(page, 'done') != 'done' or store.page(page).state != 'done' or _sent_before(book.id, page, same_scan):
                    continue
                try:
                    ident = _id_file(book.id, page).read_text(encoding='utf-8')
                except (OSError, ValueError):
                    ident = ''
                if not _valid_id(ident):
                    reason = 'finished'
                elif (app_folder() / 'donation-sent' / ident).is_file():
                    continue
                elif (_folder() / (_prefix() + ident + '.page')).is_file():
                    reason = 'queued'
                elif (refused / ident).is_file():
                    reason = 'refused'
                else:
                    reason = 'finished'
                if not consent and reason != 'refused':
                    reason = 'consent'
                found.append({'book': book.id, 'title': book.title or '', 'page': page, 'number': number,
                              'reason': reason})
        except (OSError, ValueError, TypeError, AttributeError):
            continue  # a damaged or moved book is left out, never fatal
    return found


def queue_finished(stores: Iterable[Store], settings: Settings) -> int:
    """Queue every page ``finished_pages`` lists. Only with the current yes; returns how many were queued."""
    if not _consented(settings):
        return 0
    return sum(page_done(store, page, settings) for store, page in finished_pages(stores))


def retry_refused(stores: Iterable[Store], settings: Settings, book: str | None = None, page: str | None = None) -> int:
    """Queue again the pages the server refused (one page with ``book`` and ``page``, else all). Needs the current yes.

    The refusal marker goes first, so a page that fails again is listed as refused again. Returns how many were queued."""
    if not _consented(settings):
        return 0
    queued = 0
    for item in pending_pages(stores):
        if item['reason'] != 'refused' or (book, page) not in ((None, None), (item['book'], item['page'])):
            continue
        for store in stores:
            try:
                if store.book().id != item['book']:
                    continue
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            try:
                ident = _id_file(item['book'], item['page']).read_text(encoding='utf-8')
                if _valid_id(ident):
                    (app_folder() / 'donation-refused' / ident).unlink(missing_ok=True)
            except (OSError, ValueError):
                continue
            queued += bool(page_done(store, item['page'], settings))
            break
    return queued


def status() -> dict:
    """What this computer has donated: {"sent", "waiting", "last_sent" (ISO 8601, UTC, or None)}."""
    sent = app_folder() / 'donation-sent'
    times = []
    for item in sent.iterdir() if sent.is_dir() else ():
        if _valid_id(item.name):
            try:
                times.append(item.stat().st_mtime)
            except OSError:
                continue
    last = datetime.fromtimestamp(max(times), timezone.utc).isoformat(timespec='seconds') if times else None
    return {'sent': len(times), 'waiting': waiting(), 'last_sent': last}
