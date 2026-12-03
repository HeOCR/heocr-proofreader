"""Part A: pages from files. A FIRST VERSION by the architect: images only, a spread is cut in the middle. Part A replaces this package."""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageOps

from heocr_proofreader.model import Page, Source
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import Store

IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def create_book(paths: list[Path], library: Path, title: str | None = None) -> Store:
    paths = [Path(p) for p in paths]
    files = [p for path in paths for p in (sorted(path.iterdir()) if path.is_dir() else [path])]
    files = [f for f in files if f.suffix.lower() in IMAGES]
    if not files:
        raise PartError("not_supported")
    store = Store.create(library, title or paths[0].stem, Source(kind="images" if len(files) > 1 else "image", files=[f.name for f in files]))
    for f in files:
        shutil.copy2(f, store.source / f.name)
    for index, f in enumerate(files):
        with Image.open(f) as image:
            spread = image.width > image.height
        set_split(store, index, 0.5 if spread else None)
    return store


def prepare_scan(store: Store, page: str) -> Path:
    scan = store.scan(page)
    if not scan.is_file():
        p = store.page(page)
        with Image.open(store.source / store.book().source.files[p.source_index]) as image:
            image = ImageOps.exif_transpose(image).convert("RGB").rotate(-p.rotation, expand=True)
            x0, y0, x1, y1 = p.crop
            image = image.crop((round(x0 * image.width), round(y0 * image.height), round(x1 * image.width), round(y1 * image.height)))
            image.save(scan, quality=92)
            store.change_page(page, width=image.width, height=image.height)
    return scan


def set_split(store: Store, source_index: int, at: float | None, rotation: int | None = None) -> list[str]:
    book = store.book()
    number = f"p{source_index + 1:04}"
    old = [p for p in book.pages if p.startswith(number)]
    pages = [store.page(p) for p in old]
    if any(p.state in ("open", "done") for p in pages):
        raise PartError("page_open")
    turn = rotation if rotation is not None else pages[0].rotation if pages else 0
    for p in old:
        shutil.rmtree(store.page_folder(p))
    new = ([Page(number, source_index, rotation=turn)] if at is None else
           [Page(number + "r", source_index, "right", (at, 0.0, 1.0, 1.0), turn), Page(number + "l", source_index, "left", (0.0, 0.0, at, 1.0), turn)])
    for p in new:
        store.save_page(p)
    where = book.pages.index(old[0]) if old else len(book.pages)
    rest = [p for p in book.pages if p not in old]
    store.change_book(pages=rest[:where] + [p.id for p in new] + rest[where:])
    return [p.id for p in new]
