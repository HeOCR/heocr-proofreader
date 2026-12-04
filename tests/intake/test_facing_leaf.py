from PIL import Image, ImageDraw

from heocr_proofreader import intake


def test_facing_strip_is_masked_without_moving_the_target_leaf(tmp_path):
    source = tmp_path / 'scan.png'
    with Image.new('RGB', (500, 720), (220, 212, 201)) as image:
        draw = ImageDraw.Draw(image)
        draw.line((25, 0, 31, 720), fill=(36, 32, 28), width=4)
        for y in range(140, 660, 24):
            draw.rectangle((2, y, 12, y + 9), fill=(42, 39, 35))
            draw.rectangle((34, y, 440, y + 10), fill=(51, 46, 43))
        image.save(source)
    store = intake.create_book([source], tmp_path / 'library')
    with Image.open(intake.prepare_scan(store, 'p0001')) as scan:
        assert scan.size == (500, 720)
        assert all(v > 180 for v in scan.getpixel((8, 390)))
        assert all(v < 100 for v in scan.getpixel((100, 390)))
        assert all(v < 100 for v in scan.getpixel((36, 390)))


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
