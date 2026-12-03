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


def test_gutter_and_wide_table(tmp_path):
    from PIL import ImageDraw
    spread = Image.new('RGB', (1000, 700), 'white')
    draw = ImageDraw.Draw(spread)
    for y in range(80, 620, 30):
        draw.rectangle((40, y, 430, y + 5), fill='black')
        draw.rectangle((490, y, 960, y + 5), fill='black')
    path = tmp_path / 'spread.png'
    spread.save(path)
    store = intake.create_book([path], tmp_path / 'books')
    assert store.book().pages == ['p0001r', 'p0001l']
    assert abs(store.page('p0001r').crop[0] - .46) < .015
    assert intake.set_split(store, 0, None) == ['p0001']
    assert intake.set_split(store, 0, .46) == ['p0001r', 'p0001l']
    store.change_page('p0001l', state='open')
    with pytest.raises(PartError, match='page_open'):
        intake.set_split(store, 0, None)
    table = Image.new('RGB', (1000, 700), 'white')
    draw = ImageDraw.Draw(table)
    for y in range(80, 620, 30):
        draw.line((40, y, 960, y), fill='black', width=3)
    table.save(tmp_path / 'table.png')
    table_store = intake.create_book([tmp_path / 'table.png'], tmp_path / 'books')
    assert table_store.book().pages == ['p0001']


def test_word_picture_order_and_pdf_native_resolution(tmp_path):
    import io
    def png(color):
        data = io.BytesIO()
        Image.new('RGB', (20, 30), color).save(data, format='PNG')
        return data.getvalue()
    path = tmp_path / 'pictures.docx'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', '''<w:document xmlns:w="urn:word" xmlns:a="urn:drawing" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><a:blip r:embed="second"/><a:blip r:embed="first"/></w:document>''')
        z.writestr('word/_rels/document.xml.rels', '''<Relationships><Relationship Id="first" Target="media/a.png"/><Relationship Id="second" Target="media/b.png"/></Relationships>''')
        z.writestr('word/media/a.png', png('red'))
        z.writestr('word/media/b.png', png('blue'))
    store = intake.create_book([path], tmp_path / 'books')
    with Image.open(intake.prepare_scan(store, 'p0001')) as image:
        assert image.getpixel((10, 10))[2] > 240
    with Image.open(intake.prepare_scan(store, 'p0002')) as image:
        assert image.getpixel((10, 10))[0] > 240
    Image.new('RGB', (1000, 1200), 'white').save(tmp_path / 'scan.pdf', resolution=72)
    pdf = intake.create_book([tmp_path / 'scan.pdf'], tmp_path / 'books')
    with Image.open(intake.prepare_scan(pdf, 'p0001')) as image:
        assert image.size == (1000, 1200)
