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


@pytest.mark.parametrize('name, form', [('photo.jpg', 'MPO'), ('moving.png', 'PNG')])
def test_a_photo_with_a_second_picture_in_it_is_one_page(tmp_path, name, form):
    """Phones put a small picture of the brightness (HDR) behind the photo, in the same JPEG file."""
    photo = tmp_path / name
    Image.new('RGB', (1200, 1600), 'white').save(photo, form, save_all=True, append_images=[Image.new('RGB', (600, 800), 'gray')])
    with Image.open(photo) as image:
        assert image.format == form and image.n_frames == 2
    store = intake.create_book([photo], tmp_path / 'library')
    assert store.book().pages == ['p0001'] and store.book().source.files == [name]
    with Image.open(intake.prepare_scan(store, 'p0001')) as scan:
        assert scan.size == (1200, 1600) and scan.getpixel((600, 800)) == (255, 255, 255)
    together = intake.create_book([photo, Path(__file__).parents[1] / 'madeup' / 'scans' / '1.png'], tmp_path / 'library')
    assert len(together.book().source.files) == 2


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
    draw.rectangle((226, 655, 234, 669), fill='black')
    draw.rectangle((724, 655, 736, 669), fill='black')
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


def test_concurrent_scan_writers_publish_complete_jpeg(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    source = tmp_path / 'input.png'
    Image.new('RGB', (40, 60), 'red').save(source)
    store = intake.create_book([source], tmp_path / 'books')
    page = 'p0001'
    scan = store.scan(page)
    save = Image.Image.save
    both_saving = Barrier(2)
    both_checked = Barrier(2)
    targets = []

    def save_with_partial_write(image, output, *args, **kwargs):
        targets.append(output.name)
        output.write(b'incomplete JPEG')
        output.flush()
        both_saving.wait(timeout=5)
        assert not scan.exists()
        both_checked.wait(timeout=5)
        output.seek(0)
        output.truncate()
        return save(image, output, *args, **kwargs)

    monkeypatch.setattr(Image.Image, 'save', save_with_partial_write)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(intake.prepare_scan, store, page) for _ in range(2)]
        assert [job.result(timeout=10) for job in jobs] == [scan, scan]
    assert len(set(targets)) == 2
    assert not any(Path(target).exists() for target in targets)
    with Image.open(scan) as image:
        image.load()
        assert image.size == (40, 60)
    assert (store.page(page).width, store.page(page).height) == (40, 60)


def test_a_small_page_is_enlarged_for_the_readers(tmp_path):
    source = tmp_path / 'input'
    source.mkdir()
    Image.new('RGB', (749, 1000), 'white').save(source / '1.png')  # a newspaper page of 5-pixel letters
    Image.new('RGB', (1300, 2000), 'white').save(source / '2.png')
    Image.new('RGB', (200, 300), 'white').save(source / '3.png')
    store = intake.create_book([source], tmp_path / 'books')
    sizes = []
    for page in store.book().pages:
        with Image.open(intake.prepare_scan(store, page)) as image:
            sizes.append(image.size)
        assert (store.page(page).width, store.page(page).height) == sizes[-1]
    assert sizes == [(1917, 2560), (1300, 2000), (200, 300)]


def test_a_failed_import_leaves_no_book_behind(tmp_path):
    # The second scan was cut short (a broken download): its header reads, its pixels don't, so the import fails only
    # after the book's folder was made. Each failed try must not add a book without pages to the library.
    import io

    from heocr_proofreader.store import Store

    scans, library = tmp_path / 'scans', tmp_path / 'library'
    scans.mkdir()
    Image.new('RGB', (1600, 2200), 'white').save(scans / 'a1.jpg')
    whole = io.BytesIO()
    Image.effect_noise((1600, 2200), 60).convert('RGB').save(whole, 'JPEG')
    (scans / 'a2.jpg').write_bytes(whole.getvalue()[:len(whole.getvalue()) // 3])
    for _ in range(2):
        with pytest.raises(PartError):
            intake.create_book([scans], library)
    assert Store.books(library) == []
    assert not library.exists() or list(library.iterdir()) == []
