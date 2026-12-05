from PIL import Image, ImageDraw
import pytest

from heocr_proofreader import intake


@pytest.fixture(autouse=True)
def page_size_kept(monkeypatch):
    """These made-up pages are small; enlarging them is tested in test_sources.py."""
    monkeypatch.setattr(intake, 'SMALL', 0)


def _binding(image):
    for y in range(image.height):
        spine = round(25 + 6 * y / image.height)
        for offset in range(4, 22):
            tone = (220, 212, 201)
            shade = max(0, 22 - offset) * 2
            image.putpixel((spine - offset, y), tuple(value - shade for value in tone))
    ImageDraw.Draw(image).line((25, 0, 31, 720), fill=(36, 32, 28), width=4)


@pytest.mark.parametrize('right', [False, True])
def test_facing_strip_is_masked_without_moving_the_target_leaf(tmp_path, right):
    source = tmp_path / 'scan.png'
    with Image.new('RGB', (500, 720), (220, 212, 201)) as image:
        _binding(image)
        draw = ImageDraw.Draw(image)
        for y in range(140, 650, 24):
            draw.rectangle((2, y + 13, 12, y + 22), fill=(42, 39, 35))
            draw.rectangle((34, y, 440, y + 10), fill=(51, 46, 43))
        if right:
            with image.transpose(Image.Transpose.FLIP_LEFT_RIGHT) as facing:
                facing.save(source)
        else:
            image.save(source)
    store = intake.create_book([source], tmp_path / 'library')
    with Image.open(intake.prepare_scan(store, 'p0001')) as scan:
        assert scan.size == (500, 720)
        def pixel(x, y):
            return scan.getpixel((scan.width - x - 1 if right else x, y))
        assert all(v > 180 for v in pixel(8, 398))
        assert all(v < 100 for v in pixel(100, 386))
        assert all(v < 100 for v in pixel(36, 386))


@pytest.mark.parametrize('shaded', [False, True])
def test_numbers_in_a_ruled_margin_belong_to_the_target_leaf(tmp_path, shaded):
    source = tmp_path / 'register.png'
    with Image.new('RGB', (500, 720), (220, 212, 201)) as image:
        if shaded:
            _binding(image)
        draw = ImageDraw.Draw(image)
        if not shaded:
            draw.line((32, 0, 32, 720), fill=(36, 32, 28), width=4)
        for i, y in enumerate(range(140, 650, 24), 10):
            draw.text((2, y), str(i), fill=(42, 39, 35))
            draw.rectangle((38, y, 440, y + 12), fill=(51, 46, 43))
        image.save(source)
    store = intake.create_book([source], tmp_path / 'library')
    with Image.open(intake.prepare_scan(store, 'p0001')) as scan, scan.convert('L') as light:
        for y in range(140, 650, 24):
            with light.crop((2, y, 14, y + 12)) as numbers:
                assert numbers.getextrema()[0] < 100


def test_a_page_frame_without_another_leaves_ink_is_kept(tmp_path):
    source = tmp_path / 'scan.png'
    with Image.new('RGB', (500, 720), 'white') as image:
        draw = ImageDraw.Draw(image)
        draw.line((28, 0, 28, 720), fill='black', width=3)
        draw.rectangle((36, 140, 440, 152), fill='black')
        image.save(source)
    store = intake.create_book([source], tmp_path / 'library')
    with Image.open(intake.prepare_scan(store, 'p0001')) as scan:
        assert all(v < 100 for v in scan.getpixel((28, 390)))
