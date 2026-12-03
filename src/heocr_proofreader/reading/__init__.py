"""Local heocr readers and scan-based line layout."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import queue
import re
import statistics
import threading
from pathlib import Path

from PIL import Image

from heocr_proofreader.model import Box, Line, Reading, Word
from heocr_proofreader.parts import PageJob, Reader

RESOURCES = Path(__file__).resolve().parent.parent / 'resources'
os.environ['HEOCR_MODELS'] = str(RESOURCES / 'models')
if (RESOURCES / 'tessdata').is_dir():
    os.environ['TESSDATA_PREFIX'] = str(RESOURCES / 'tessdata')


def tesseract() -> str | None:
    for name in ('tesseract', 'tesseract.exe'):
        if (RESOURCES / 'tesseract' / name).is_file():
            return str(RESOURCES / 'tesseract' / name)
    return os.environ.get('HEOCR_PROOFREADER_DEV_TESSERACT')


def spread_words(text: str, box: Box) -> list[Word]:
    words = text.split()
    total = sum(len(w) for w in words) + .6 * max(0, len(words) - 1)
    x0, y0, x1, y1 = box
    out, at = [], 0.0
    for word in words:
        out.append(Word(word, (x1 - (at + len(word)) / total * (x1 - x0), y0, x1 - at / total * (x1 - x0), y1)))
        at += len(word) + .6
    return out


def word_places(text: str, box: Box, image: Image.Image) -> list[Word]:
    """Find word-sized runs of ink; fall back when gaps are ambiguous."""
    words = text.split()
    if not words:
        return []
    width, height = image.size
    x0, y0, x1, y1 = box
    left, right = max(0, int(x0 * width)), min(width, round(x1 * width))
    top, bottom = max(0, int(y0 * height)), min(height, round(y1 * height))
    if right <= left or bottom <= top:
        return spread_words(text, box)
    crop = image.crop((left, top, right, bottom)).convert('L')
    pixels = crop.load()
    ink = [any(pixels[x, y] < 180 for y in range(crop.height)) for x in range(crop.width)]
    gaps, start = [], None
    for x, filled in enumerate(ink + [True]):
        if not filled and start is None:
            start = x
        elif filled and start is not None:
            if start > 0 and x < len(ink):
                gaps.append((start, x))
            start = None
    # Word gaps must be significantly wider than inter-letter gaps.
    minimum = max(2, round((bottom - top) * .16))
    gaps = [g for g in gaps if g[1] - g[0] >= minimum]
    if len(gaps) != len(words) - 1:
        return spread_words(text, box)
    boundaries = [0] + [round((a + b) / 2) for a, b in gaps] + [right - left]
    places = []
    for i, word in enumerate(words):
        a, b = boundaries[-2-i], boundaries[-1-i]
        places.append(Word(word, ((left + a) / width, y0, (left + b) / width, y1), exact=True))
    return places


def layout(lines: list[Line], image: Image.Image) -> list[Line]:
    """Classify printed lines and paragraphs without altering their words."""
    if not lines:
        return lines
    heights = [line.box[3] - line.box[1] for line in lines if line.box]
    normal = statistics.median(heights) if heights else .02
    body = [line for line in lines if line.box and .11 < line.box[1] < .8]
    right_margin = max((line.box[2] for line in body), default=.9)
    for line in lines:
        if not line.box:
            continue
        box = line.box
        line.words = word_places(line.text, box, image)
        height = box[3] - box[1]
        centered = abs((box[0] + box[2]) / 2 - .5) < .12
        mark = re.match(r'^([*\d]+|[\wא-ת][).])(?:\s|$)', line.text)
        if (box[1] < .11 or box[3] > .9) and re.fullmatch(r'[\dא-ת\u05f3\u05f4\'"׳״]+', line.text) and len(line.text) <= 3:
            line.kind = 'page_number'
        elif box[1] < .11 or box[1] > .93:
            line.kind = 'running_head'
        elif box[1] > .78 and height < normal * .9:
            line.kind = 'footnote'
            if mark:
                line.note = mark.group(1)
        elif height > normal * 1.18 and centered:
            line.kind = 'heading'
        else:
            line.kind = 'text'
    # Consecutive short lines aligned away from the prose margin suggest verse.
    candidates = [i for i, line in enumerate(lines) if line.kind == 'text' and line.box
                  and line.box[2] - line.box[0] < .48 and line.box[2] < .82]
    groups = []
    for i in candidates:
        if groups and i == groups[-1][-1] + 1:
            groups[-1].append(i)
        else:
            groups.append([i])
    for group in groups:
        if len(group) >= 3:
            for i in group:
                lines[i].kind = 'verse'
    paragraph = 0
    previous = None
    for line in lines:
        if previous and line.box and previous.box:
            gap = line.box[1] - previous.box[1]
            indent = line.kind == 'text' and previous.kind == 'text' and line.box[2] < right_margin - .025 and previous.box[2] >= right_margin - .025
            if line.kind != previous.kind or gap > normal * 1.8 or indent:
                paragraph += 1
        line.paragraph = paragraph
        previous = line
    return lines


class Heocr:
    id, family, paid = 'heocr', 'heocr', False

    def ready(self) -> str:
        return '' if tesseract() else 'no_tesseract'

    def estimate(self, job: PageJob) -> float:
        return 0.0

    def _extract(self, job: PageJob):
        import heocr
        models = {'modern': 'modern-documents', 'old': 'old-print', 'pointed': 'pointed', 'unknown': 'modern-literature'}
        return heocr.extract(str(job.scan.resolve()), tesseract=tesseract(), convert=False,
                             repairs=False, ocr_model=models.get(job.print, 'modern-literature'))

    def read(self, job: PageJob, cancel: threading.Event) -> Reading:
        if cancel.is_set():
            return Reading(self.id, self.family, 'failed', reason='cancelled')
        result = queue.Queue(maxsize=1)
        def run():
            try:
                result.put((self._extract(job), None))
            except Exception as exc:
                result.put((None, exc))
        threading.Thread(target=run, daemon=True).start()
        while not cancel.is_set():
            try:
                doc, error = result.get(timeout=.1)
                break
            except queue.Empty:
                continue
        else:
            return Reading(self.id, self.family, 'failed', reason='cancelled')
        if error:
            reason = 'unreadable' if isinstance(error, OSError) else 'bug'
            if isinstance(error, FileNotFoundError) and self.id == 'heocr-n2' and _n2_model() is None:
                reason = 'no_model'
            return Reading(self.id, self.family, 'failed', reason=reason)
        try:
            import heocr
            if any('route_unavailable' in (getattr(page, 'flags', None) or []) for page in doc.pages):
                return Reading(self.id, self.family, 'failed', reason='no_model')
            size = {p.index: (p.width, p.height) for p in doc.pages}
            lines = []
            for block in doc.blocks:
                w, h = size.get(block.page or 0, (1, 1))
                for line in block.lines or []:
                    x0, y0, x1, y1 = line.bbox
                    box = (x0 / w, y0 / h, x1 / w, y1 / h)
                    lines.append(Line(spread_words(line.text, box), box=box))
            if cancel.is_set():
                return Reading(self.id, self.family, 'failed', reason='cancelled')
            with Image.open(job.scan) as image:
                layout(lines, image)
            return Reading(self.id, self.family, 'ok' if lines else 'empty', lines=lines, version=heocr.__version__, raw=doc.text)
        except OSError:
            return Reading(self.id, self.family, 'failed', reason='unreadable')
        except Exception:
            return Reading(self.id, self.family, 'failed', reason='bug')


def _n2_model() -> tuple[Path, str] | None:
    """Return a model and its verified digest, without copying the weights."""
    development = os.environ.get('HEOCR_PROOFREADER_DEV_N2')
    path = Path(development).expanduser().resolve() if development else RESOURCES / 'models' / 'n2.onnx'
    if not path.is_file():
        return None
    expected = None
    if not development:
        try:
            manifest = json.loads((path.parent / 'models.json').read_text(encoding='utf-8'))
            entries = manifest.get('files', manifest)
            entry = entries.get('n2.onnx', entries.get('n2', {}))
            expected = entry.get('sha256') if isinstance(entry, dict) else entry
            if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', expected):
                return None
        except (OSError, ValueError, AttributeError):
            return None
    digest = hashlib.sha256()
    try:
        with path.open('rb') as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
    except OSError:
        return None
    actual = digest.hexdigest()
    if expected and actual != expected.lower():
        return None
    return path, actual


class HeocrN2(Heocr):
    id = 'heocr-n2'

    def ready(self) -> str:
        if _n2_model() is None or any(importlib.util.find_spec(name) is None for name in ('numpy', 'onnxruntime', 'bidi')):
            return 'no_model'
        return super().ready()

    def _extract(self, job: PageJob):
        import heocr
        model = _n2_model()
        if model is None:
            raise FileNotFoundError('n2 model unavailable')
        path, digest = model
        return heocr.extract(str(job.scan.resolve()), tesseract=tesseract(), convert=False,
                             repairs=False, ocr_model='modern-literature',
                             crnn_model=str(path), crnn_sha256=digest)


def local_readers() -> list[Reader]:
    return [HeocrN2(), Heocr()]
