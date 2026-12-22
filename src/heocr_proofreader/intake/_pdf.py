"""Everything the app does with PDFium, and the one lock around it.

PDFium must never be entered by two threads at once, also not for two different files: a page would come out empty or wrong. A page
of the open book is rendered on one thread while a new book is made on another, so each call here takes ``pdfium_lock``, for one page
at most. The readers get images, never a PDF. When the pinned heocr has ``heocr.pdf.pdfium_lock``, import that one here instead."""
from __future__ import annotations

import threading
from contextlib import closing
from pathlib import Path

from PIL import Image

from heocr_proofreader.parts import PartError

pdfium_lock = threading.RLock()


def _here(path: Path) -> None:
    """Wait for a file that is still in iCloud before the lock is taken, not under it."""
    with open(path, 'rb') as file:
        file.read(1)


class Pages:
    """An open PDF whose pages are looked at one by one, as a new book is made from it."""

    def __init__(self, path: Path) -> None:
        import pypdfium2 as pdfium

        _here(path)
        with pdfium_lock:
            try:
                self._pdf = pdfium.PdfDocument(path)
            except pdfium.PdfiumError as exc:
                if 'password' in str(exc).lower():
                    raise PartError('encrypted') from exc
                raise
            self.count = len(self._pdf)

    def spread(self, index: int) -> Image.Image | None:
        """A small picture of a page wide enough to be two leaves, else None."""
        with pdfium_lock, closing(self._pdf[index]) as page:
            width, height = page.get_width(), page.get_height()
            return _picture(page.render(scale=min(.5, 600 / max(width, height)))) if width / height >= 1.18 else None

    def close(self) -> None:
        with pdfium_lock:
            self._pdf.close()


def page_image(path: Path, index: int, scale: float) -> Image.Image:
    import pypdfium2 as pdfium

    _here(path)
    with pdfium_lock, pdfium.PdfDocument(path) as pdf, closing(pdf[index]) as page:
        # Use the source pixels only when the image is the entire page;
        # additional page objects might otherwise be lost.
        if scale > 1:
            objects = list(page.get_objects(max_depth=1))
            if len(objects) == 1 and isinstance(objects[0], pdfium.PdfImage):
                x0, y0, x1, y1 = objects[0].get_bounds()
                w, h = page.get_width(), page.get_height()
                if abs(x0) < .01 * w and abs(y0) < .01 * h and abs(x1 - w) < .01 * w and abs(y1 - h) < .01 * h:
                    return _picture(objects[0].get_bitmap(render=True))
        return _picture(page.render(scale=min(scale, 4500 / max(page.get_width(), page.get_height()))))


def _picture(bitmap) -> Image.Image:
    try:
        return bitmap.to_pil().copy()
    finally:
        bitmap.close()
