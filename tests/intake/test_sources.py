import zipfile
from pathlib import Path

import pytest
from PIL import Image

from heocr_proofreader import intake
from heocr_proofreader.parts import PartError


def test_image_order_and_tiff_frames(tmp_path):
    source = tmp_path / 'input'
    source.mkdir()
    Image.new('RGB', (20, 30), 'red').save(source / '10.png')
    Image.new('RGB', (20, 30), 'blue').save(source / '2.png')
    first = Image.new('RGB', (20, 30), 'green')
    first.save(source / '3.tiff', save_all=True, append_images=[Image.new('RGB', (20, 30), 'yellow')])
    store = intake.create_book([source], tmp_path / 'books')
    assert store.book().source.files == ['2.png', '3.tiff', '3.tiff', '10.png']
    for page, color in zip(store.book().pages, ('blue', 'green', 'yellow', 'red')):
        with Image.open(intake.prepare_scan(store, page)) as image:
            assert max(abs(a-b) for a, b in zip(image.getpixel((10, 10)), Image.new('RGB', (1, 1), color).getpixel((0, 0)))) < 5


def test_pdf_pages(tmp_path):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(200, 300).close()
    pdf.new_page(200, 300).close()
    path = tmp_path / 'book.pdf'
    pdf.save(path)
    pdf.close()
    store = intake.create_book([path], tmp_path / 'books')
    assert store.book().pages == ['p0001', 'p0002']
    assert intake.prepare_scan(store, 'p0001').is_file()
    path.unlink()


def test_empty_word_document(tmp_path):
    path = tmp_path / 'empty.docx'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', '<document/>')
        z.writestr('word/_rels/document.xml.rels', '<Relationships/>')
    with pytest.raises(PartError, match='no_pages'):
        intake.create_book([path], tmp_path / 'books')
