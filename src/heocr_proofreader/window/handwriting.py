"""A private second reading. No project writes, service calls or diagnostic payloads."""

from __future__ import annotations

import base64
from difflib import SequenceMatcher
import hashlib
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from PIL import Image

from heocr_proofreader import pictures
from heocr_proofreader.model import TextLine
from heocr_proofreader.store import Store


def engine():
    try:
        from heocr import handwriting_adaptation as adaptation
    except (ImportError, OSError):
        return None
    if all(callable(getattr(adaptation, name, None)) for name in ("teach", "Correction", "open_reader")):
        return adaptation
    return None


def corrected(line: TextLine) -> bool:
    # A whole-page approval, a click confirming a guess or a propagated answer is not teaching material.
    return bool(line.text) and any(
        word.by == "user" and word.settled_by in ("word", "deleted") and not word.review_source
        and word.text != (word.choices[0].text if word.choices else "")
        for word in line.tokens
    )


def thumbnail(image: Image.Image) -> str:
    small = image.copy()
    small.thumbnail((960, 112))
    data = io.BytesIO()
    small.save(data, "PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode("ascii")


def pair(image, standard: str, personal: str) -> dict:
    left, right = [], []
    for op, a, b, c, d in SequenceMatcher(None, standard, personal, autojunk=False).get_opcodes():
        left.append((standard[a:b], op != "equal"))
        right.append((personal[c:d], op != "equal"))
    return dict(image=thumbnail(image), standard=left, personal=right)


class Hand:
    """One open book. Only the choice and an explicitly accepted adjustment survive closing it."""

    def __init__(self, store: Store, book: str, home: Path, adapter):
        self.store, self.adapter = store, adapter
        self.key = uuid4().hex  # a late request from another opening of this book cannot apply here
        self.folder = home / "handwriting" / hashlib.sha256(book.encode()).hexdigest()
        self.choice = self.folder / "choice"
        self.update = self.folder / "reader"
        self.lock = Lock()
        self.request = None
        self.scan_key = None
        self.cache = {}
        self.preview = self.reader = None
        self.selection = []
        self.mode = "new"
        try:
            self.mode = self.choice.read_text(encoding="ascii")
        except (OSError, UnicodeError):
            pass

    def _choose(self, mode: str):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = self.folder / (uuid4().hex + ".tmp")
        temp.write_text(mode, encoding="ascii")
        os.replace(temp, self.choice)
        self.mode = mode
        self.cache.clear()

    def _rows(self, page: str, examples: bool):
        if not examples and self.store.page(page).state not in ("ready", "open"):
            return
        text = self.store.text(page)
        if not text or not self.store.scan(page).is_file():
            return
        for line in pictures.shown(text).lines:
            if line.kind not in ("text", "verse") or not line.box:
                continue
            x, y, right, bottom = line.box
            if not (0 <= x < right <= 1 and 0 <= y < bottom <= 1):
                continue
            if examples:
                if corrected(line):
                    yield line
            elif line.tokens and all(t.by == "draft" and not t.review_source for t in line.tokens):
                yield line

    def _examples(self, limit):
        rows = []
        book = self.store.book()
        for number, page in enumerate(book.pages, 1):
            if book.progress is not None and page not in book.progress.states:
                continue
            if self.store.page(page).state not in ("open", "done"):
                continue
            for line in self._rows(page, True):
                rows.append((number, page, line))
                if len(rows) == limit:
                    return rows
        return rows

    def _crops(self, rows):
        previous = scan = None
        for number, page, line in rows:
            if page != previous:
                with Image.open(self.store.scan(page)) as source:
                    scan = source.convert("RGB")
                previous = page
            w, h = scan.size
            x, y, right, bottom = line.box
            image = scan.crop((round(x * w), round(y * h), round(right * w), round(bottom * h)))
            yield number, page, line, image

    @staticmethod
    def _identity(page, line, image):
        return page, line.id, line.text, hashlib.sha256(image.tobytes()).digest()

    def _review(self):
        self.selection = []
        rows = []
        for number, page, line, image in self._crops(self._examples(40)):
            self.selection.append(self._identity(page, line, image))
            rows.append(dict(number=number, text=line.text, image=thumbnail(image)))
        return {"examples": rows}

    def _compare(self, selected):
        self.preview = None
        if not isinstance(selected, list) or not 5 <= len(selected) <= len(self.selection) or not all(
                type(i) is int and 0 <= i < len(self.selection) for i in selected) or len(set(selected)) != len(selected):
            return {"notice": "handFive"}
        rows = self._examples(40)
        if len(rows) != len(self.selection):
            return {"notice": "handChanged"}
        corrections = []
        for i, (_, page, line, image) in zip(selected, self._crops(rows[i] for i in selected)):
            if self._identity(page, line, image) != self.selection[i]:
                return {"notice": "handChanged"}
            corrections.append(self.adapter.Correction(image, line.text, page))
        used = {row.page for row in corrections}
        for number, page in enumerate(self.store.book().pages, 1):
            if page not in used and (fresh := list(self._rows(page, False))[:3]):
                break
        else:
            return {"notice": "handAnother"}
        result = self.adapter.teach(corrections)
        advice = dict(worse=[selected[i] + 1 for i in result.worse], doubtful=[selected[i] + 1 for i in result.doubtful],
                      same="same_page_or_unknown" in result.warnings, few="few_held_lines" in result.warnings)
        if result.verdict != "personal":
            return dict(advice, notice="handNoGain")
        standard = self.adapter.open_reader()
        comparisons = []
        with TemporaryDirectory(dir=self.folder) as temp:
            path = Path(temp) / "trial"
            result.save(path)
            personal = self.adapter.open_reader(update=path)
            for _, _, _, image in self._crops((number, page, line) for line in fresh):
                comparisons.append(pair(image, standard.read(image)[0], personal.read(image)[0]))
        self.preview = result
        return dict(advice, number=number, comparisons=comparisons)

    def _hints(self, page, ticket):
        if ticket is not self.request or self.mode != "active" or page not in self.store.book().pages:
            return {}
        lines = list(self._rows(page, False))
        if not lines:
            return {"hints": []}
        if self.reader is None:
            self.reader = self.adapter.open_reader(update=self.update)
        # Edits redraw a page. Reuse only readings of the same scan and box, never corrected rows.
        scan = self.store.scan(page).stat()
        key = (page, scan.st_mtime_ns, scan.st_size)
        if self.scan_key != key:
            self.cache.clear()
            self.scan_key = key
        missing = ((0, page, line) for line in lines if tuple(line.box) not in self.cache)
        for _, _, line, image in self._crops(missing):
            if ticket is not self.request:
                return {}  # a page change or switching back can interrupt a long page
            self.cache[tuple(line.box)] = self.reader.read(image)[0]
        return {"hints": [{"line": line.id, "text": self.cache[tuple(line.box)]} for line in lines]}

    def run(self, action, value=None):
        ticket = self.request = object()
        with self.lock:
            try:
                result = self._hints(value, ticket) if action == "hints" else self._run(action, value)
                return dict(result, mode=self.mode, saved=self.update.is_file())
            except Exception:
                # Engine errors can include text, paths or model details. Never send those to the window or report.
                self.preview = self.reader = None
                return dict(mode=self.mode, notice="handFailed", saved=self.update.is_file())

    def _run(self, action, value):
        if action == "watch" and self.mode == "new":
            self._choose("waiting")
        if action in ("watch", "check") and self.mode == "waiting":
            if len(self._examples(5)) >= 5:
                self._choose("quiet")
                return {"offer": True}
        elif action == "dismiss":
            self._choose("quiet")
        elif action == "review":
            self.preview = None
            result = self._review()
            if self.mode in ("waiting", "new") and len(result["examples"]) >= 5:
                self._choose("quiet")
            return result
        elif action == "compare":
            return self._compare(value)
        elif action == "use" and self.preview is not None:
            with TemporaryDirectory(dir=self.folder) as temp:
                path = Path(temp) / "new"
                self.preview.save(path)
                os.replace(path, self.update)
            self._choose("active")
            self.reader = self.preview = None
            self.selection = []
        elif action == "discard":
            self.preview = None
            self.selection = []
        elif action in ("standard", "active") and self.update.is_file():
            self._choose(action)
            self.reader = None
        elif action == "forget":
            self.update.unlink(missing_ok=True)
            self._choose("quiet")
            self.reader = self.preview = None
            self.selection = []
        return {}
