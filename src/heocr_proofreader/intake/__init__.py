"""Turn supported sources into lazily rendered pages."""
from __future__ import annotations

from collections.abc import Callable

import io
import os
from contextlib import closing, ExitStack
import posixpath
import re
import shutil
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile

from defusedxml import ElementTree
from PIL import Image, ImageFilter, ImageOps

from heocr_proofreader.intake._fold import dark_fold
from heocr_proofreader.intake._leaf import hide_facing_leaf
from heocr_proofreader.model import Page, Source
from heocr_proofreader.parts import PartError
from heocr_proofreader.store import Store

IMAGES = {'.png', '.jpg', '.jpeg', '.tif', '.tiff'}


def _natural(path: Path):
    return [int(s) if s.isdigit() else s.casefold() for s in re.split(r'(\d+)', path.name)]


def _pictures(path: Path) -> list[bytes]:
    """Pictures referenced in the main Word document, in document order."""
    with zipfile.ZipFile(path) as archive:
        rels = ElementTree.fromstring(archive.read('word/_rels/document.xml.rels'))
        targets = {r.get('Id'): r.get('Target') for r in rels if r.get('TargetMode') != 'External'}
        document = ElementTree.fromstring(archive.read('word/document.xml'))
        ids = []
        for element in document.iter():
            if element.tag.endswith('}blip'):
                ids.append(element.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed'))
            elif element.tag.endswith('}imagedata'):
                ids.append(element.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'))
        names = [posixpath.normpath(posixpath.join('word', targets[i])) for i in ids if i in targets]
        return [archive.read(name) for name in names]


def _image_sources(path: Path):
    if path.suffix.lower() == '.docx':
        return [io.BytesIO(data) for data in _pictures(path)]
    return [path]


def _open_source(store: Store, index: int, scale: float = 300 / 72) -> Image.Image:
    source = store.book().source
    path = store.source / source.files[0] if source.kind in ('pdf', 'docx') else None
    if source.kind == 'pdf':
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(path) as pdf:
            with closing(pdf[index]) as page:
                # Use the source pixels only when the image is the entire page;
                # additional page objects might otherwise be lost.
                if scale > 1:
                    objects = list(page.get_objects(max_depth=1))
                    if len(objects) == 1 and isinstance(objects[0], pdfium.PdfImage):
                        x0, y0, x1, y1 = objects[0].get_bounds()
                        w, h = page.get_width(), page.get_height()
                        if abs(x0) < .01 * w and abs(y0) < .01 * h and abs(x1 - w) < .01 * w and abs(y1 - h) < .01 * h:
                            bitmap = objects[0].get_bitmap(render=True)
                            try:
                                return bitmap.to_pil().copy()
                            finally:
                                bitmap.close()
                scale = min(scale, 4500 / max(page.get_width(), page.get_height()))
                bitmap = page.render(scale=scale)
                try:
                    return bitmap.to_pil().copy()
                finally:
                    bitmap.close()
    if source.kind == 'docx':
        image_source = _image_sources(path)[index]
        with Image.open(image_source) as image:
            return ImageOps.exif_transpose(image).convert('RGB')
    # Repeated names represent successive TIFF frames.
    name = source.files[index]
    frame = sum(1 for previous in source.files[:index] if previous == name)
    with Image.open(store.source / name) as image:
        image.seek(frame)
        return ImageOps.exif_transpose(image).convert('RGB')



def _folio(ink: Image.Image, left: int, right: int) -> float | None:
    """Locate an isolated, compact footer centred on one candidate leaf."""
    width = right - left
    height = ink.height
    with ink.crop((left, 0, right, height)) as half:
        rows = half.getprojection()[1]
        last = next((y for y in range(height - 1, -1, -1) if rows[y]), None)
        if last is None or not .82 * height <= last <= .98 * height:
            return None
        top = last
        while top and rows[top - 1]:
            top -= 1
        if last - top >= .05 * height or any(rows[max(0, top - round(.02 * height)):top]):
            return None
        with half.crop((0, top, width, last + 1)) as mark:
            x0, _, x1, _ = mark.getbbox()
        if x1 - x0 <= .13 * width and abs((x0 + x1) / 2 - width / 2) <= .16 * width:
            return (top + last) / (2 * height)
    return None


def _gutter(image: Image.Image) -> float | None:
    """Split only a supported binding or a clear gutter between paginated leaves."""
    if image.width / image.height < 1.18:
        return None
    with image.convert('L') as preview:
        preview.thumbnail((550, 550))
        if (fold := dark_fold(preview)) is not None:
            return fold

        # A light strip by itself can be the space between columns on one page.
        # Require a clear cut from edge to edge and a separate folio on each leaf.
        width, height = preview.size
        lo, hi = round(width * .35), round(width * .65)
        with preview.point([255 if value < 180 else 0 for value in range(256)], mode='1') as ink:
            # Locate the main gap using the body. Check the proposed cut
            # separately so a crossing title cannot move it into a side margin.
            with ink.crop((lo, round(height * .08), hi, round(height * .82))) as middle:
                pixels = middle.load()
                quiet = [sum(bool(pixels[x, y]) for y in range(middle.height)) <= .015 * middle.height
                         for x in range(middle.width)]
            start = None
            candidates = []
            for x, blank in enumerate([*quiet, False], start=lo):
                if blank and start is None:
                    start = x
                elif not blank and start is not None:
                    if x - start >= width * .015:
                        candidates.append((start, x))
                    start = None
            for left, right in sorted(candidates, key=lambda run: run[0] - run[1]):
                cut = (left + right) // 2
                clearance = max(1, (right - left) // 4)
                with ink.crop((cut - clearance, 0, cut + clearance + 1, height)) as channel:
                    if channel.getbbox():
                        continue
                left_folio = _folio(ink, 0, cut)
                right_folio = _folio(ink, cut, width)
                if left_folio is not None and right_folio is not None and abs(left_folio - right_folio) < .025:
                    return (left + right) / (2 * width)
    return None


def create_book(paths: list[Path], library: Path, title: str | None = None,
                on_pages: Callable[[int], None] | None = None) -> Store:
    paths = [Path(p) for p in paths]
    if not paths:
        raise PartError('not_supported')
    files = [p for path in paths for p in (sorted(path.iterdir(), key=_natural) if path.is_dir() else [path])]
    files = [p for p in files if p.is_file() and p.suffix.lower() in IMAGES | {'.pdf', '.docx'}]
    if not files or (len(files) > 1 and any(p.suffix.lower() not in IMAGES for p in files)):
        raise PartError('not_supported')
    files.sort(key=_natural)
    suffix = files[0].suffix.lower()
    kind = 'pdf' if suffix == '.pdf' else 'docx' if suffix == '.docx' else 'images' if len(files) > 1 else 'image'
    names = []
    store = None
    try:
        if kind == 'pdf':
            import pypdfium2 as pdfium
            try:
                with pdfium.PdfDocument(files[0]) as pdf:
                    count = len(pdf)
            except pdfium.PdfiumError as exc:
                if 'password' in str(exc).lower():
                    raise PartError('encrypted') from exc
                raise
            names = [files[0].name]
        elif kind == 'docx':
            count = len(_pictures(files[0]))
            names = [files[0].name]
        else:
            for file in files:
                if file.name in names:
                    raise PartError('unreadable')
                with Image.open(file) as image:
                    names.extend([file.name] * getattr(image, 'n_frames', 1))
            count = len(names)
        if not count:
            raise PartError('no_pages')
        store = Store.create(library, title or paths[0].stem, Source(kind=kind, files=names))
        for file in files:
            shutil.copy2(file, store.source / file.name)
        pages = []
        with ExitStack() as stack:
            pdf = stack.enter_context(pdfium.PdfDocument(files[0])) if kind == 'pdf' else None
            for index in range(count):
                if pdf is not None:
                    with closing(pdf[index]) as pdf_page:
                        if pdf_page.get_width() / pdf_page.get_height() >= 1.18:
                            bitmap = pdf_page.render(scale=min(.5, 600 / max(pdf_page.get_width(), pdf_page.get_height())))
                            try:
                                with bitmap.to_pil().copy() as image:
                                    split = _gutter(image)
                            finally:
                                bitmap.close()
                        else:
                            split = None
                else:
                    with _open_source(store, index) as image:
                        split = _gutter(image)
                number = f'p{index + 1:04}'
                made = ([Page(number + 'r', index, 'right', (split, 0, 1, 1)),
                         Page(number + 'l', index, 'left', (0, 0, split, 1))] if split is not None
                        else [Page(number, index)])
                for page in made:
                    store.save_page(page)
                    pages.append(page.id)
                if on_pages:
                    on_pages(len(pages))
        store.change_book(pages=pages)
        return store
    except BaseException as exc:
        # A book that failed half-way is no book: the library would list it without pages, once for each try.
        if store is not None:
            shutil.rmtree(store.folder, ignore_errors=True)
        if isinstance(exc, PartError) or not isinstance(exc, Exception):
            raise
        raise PartError('unreadable') from exc


TINY, SMALL, ENLARGED = 400, 1200, 2560


def _enlarged_if_small(image: Image.Image) -> Image.Image:
    """A page smaller than SMALL on its long side has letters of a few pixels, which the readers lose. It is enlarged to
    ENLARGED and sharpened a little, as the readers expect a page of print. A picture under TINY is no page of print."""
    side = max(image.size)
    if not TINY <= side < SMALL:
        return image
    scale = ENLARGED / side
    with image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS) as large:
        return large.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))


def prepare_scan(store: Store, page: str) -> Path:
    scan = store.scan(page)
    if scan.is_file():
        return scan

    p = store.page(page)
    temporary = None
    try:
        with _open_source(store, p.source_index) as source, source.rotate(-p.rotation, expand=True) as image:
            x0, y0, x1, y1 = p.crop
            bounds = (round(x0 * image.width), round(y0 * image.height),
                      round(x1 * image.width), round(y1 * image.height))
            with image.crop(bounds) as cropped, NamedTemporaryFile(
                dir=scan.parent, prefix='.scan-', suffix='.jpg', delete=False
            ) as output:
                temporary = Path(output.name)
                cropped.thumbnail((4500, 4500))
                with cropped.convert('RGB') as rgb:
                    if p.crop == (0, 0, 1, 1):
                        hide_facing_leaf(rgb)
                    with _enlarged_if_small(rgb) as final:
                        final.save(output, format='JPEG', quality=92)
                        width, height = final.size
        store.change_page(page, width=width, height=height)
        try:
            os.replace(temporary, scan)
        except PermissionError:
            # On Windows another caller may have published and opened this scan.
            if not scan.is_file():
                raise
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return scan


def set_split(store: Store, source_index: int, at: float | None, rotation: int | None = None) -> list[str]:
    book = store.book()
    number = f'p{source_index + 1:04}'
    old = [p for p in book.pages if p in (number, number + 'r', number + 'l')]
    pages = [store.page(p) for p in old]
    if any(p.state in ('open', 'done') for p in pages):
        raise PartError('page_open')
    turn = rotation if rotation is not None else pages[0].rotation if pages else 0
    if turn not in (0, 90, 180, 270) or (at is not None and not 0 < at < 1):
        raise ValueError('invalid split or rotation')
    new = ([Page(number, source_index, rotation=turn)] if at is None else
           [Page(number + 'r', source_index, 'right', (at, 0.0, 1.0, 1.0), turn), Page(number + 'l', source_index, 'left', (0.0, 0.0, at, 1.0), turn)])
    # At every step the book lists only pages that are there: a full disk or a crash in the middle leaves a book that opens.
    for p in new:
        folder = store.page_folder(p.id)
        for made in folder.iterdir() if folder.is_dir() else ():  # what was made from the old cut; page.json is written over
            if made.is_dir():
                shutil.rmtree(made)
            elif made.name != 'page.json':
                made.unlink()
        store.save_page(p)
    where = book.pages.index(old[0]) if old else len(book.pages)
    rest = [p for p in book.pages if p not in old]
    store.change_book(pages=rest[:where] + [p.id for p in new] + rest[where:])
    for p in old:
        if p not in {page.id for page in new}:
            shutil.rmtree(store.page_folder(p), ignore_errors=True)  # no longer in the book: what stays does no harm
    return [p.id for p in new]
