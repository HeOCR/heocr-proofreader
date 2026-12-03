"""Part A: heocr on this computer. A FIRST VERSION by the architect: heocr's lines, with the words' places estimated. Part A replaces this package."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from heocr_proofreader.model import Box, Line, Reading, Word
from heocr_proofreader.parts import PageJob, Reader

RESOURCES = Path(__file__).resolve().parent.parent / "resources"


def tesseract() -> str | None:
    for name in ("tesseract", "tesseract.exe"):
        if (RESOURCES / "tesseract" / name).is_file():
            return str(RESOURCES / "tesseract" / name)
    return os.environ.get("HEOCR_PROOFREADER_DEV_TESSERACT")


def spread_words(text: str, box: Box) -> list[Word]:
    """The words of a right-to-left line, each with a share of its box by length."""
    words = text.split()
    total = sum(len(w) for w in words) + 0.6 * max(0, len(words) - 1)
    x0, y0, x1, y1 = box
    out, at = [], 0.0
    for w in words:
        out.append(Word(w, (x1 - (at + len(w)) / total * (x1 - x0), y0, x1 - at / total * (x1 - x0), y1)))
        at += len(w) + 0.6
    return out


class Heocr:
    id, family, paid = "heocr", "heocr", False

    def ready(self) -> str:
        return "" if tesseract() else "no_tesseract"

    def estimate(self, job: PageJob) -> float:
        return 0.0

    def read(self, job: PageJob, cancel: threading.Event) -> Reading:
        import heocr

        os.environ["HEOCR_MODELS"] = str(RESOURCES / "models")
        if (RESOURCES / "tessdata").is_dir():
            os.environ["TESSDATA_PREFIX"] = str(RESOURCES / "tessdata")
        doc = heocr.extract(str(job.scan), tesseract=tesseract(), convert=False)
        size = {p.index: (p.width, p.height) for p in doc.pages}
        lines = []
        for number, block in enumerate(doc.blocks):
            w, h = size.get(block.page or 0, (1, 1))
            for line in block.lines or []:
                x0, y0, x1, y1 = line.bbox
                box = (x0 / w, y0 / h, x1 / w, y1 / h)
                lines.append(Line(spread_words(line.text, box), "heading" if block.kind == "heading" else "text", box, number))
        return Reading("heocr", "heocr", "ok" if lines else "empty", lines=lines, version=heocr.__version__, raw=doc.text)


def local_readers() -> list[Reader]:
    return [Heocr()]
