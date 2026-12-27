import numpy as np
import pytest
from PIL import Image, ImageDraw

from heocr_proofreader.reading._apart import pictures

WIDE, HIGH = 900, 1200


def photo(shadow=True, picture=False):
    """A drawn page: rows of letters, a shadow that grows from the middle to the lower right corner, and a dark picture."""
    image = Image.new('L', (WIDE, HIGH), 205)
    draw = ImageDraw.Draw(image)
    for y in range(100, 1100, 30):
        for x in range(90, 800, 16):
            draw.rectangle((x, y, x + 9, y + 12), fill=50)
    if picture:
        draw.rectangle((80, 90, 460, 420), fill=205)
        draw.rectangle((100, 110, 440, 400), fill=70)
        draw.ellipse((200, 180, 320, 300), fill=210)  # a light place in it
    page = np.asarray(image, dtype=np.float32)
    if shadow:
        down, across = np.mgrid[0:HIGH, 0:WIDE]
        page = page * (1 - .55 * np.clip((down / HIGH + across / WIDE - .9) / .8, 0, 1))
    return Image.fromarray(np.uint8(page)).convert('RGB')


def test_a_shadow_on_a_photo_of_a_page_is_no_picture():
    """Rows that ran into it were parted there, and lost words."""
    assert not pictures(photo()).any()


@pytest.mark.parametrize('shadow', [True, False])
def test_a_picture_stays_one_beside_a_shadow(shadow):
    found = pictures(photo(shadow, picture=True))
    height, width = found.shape
    inside = found[round(.1 * height):round(.33 * height), round(.12 * width):round(.48 * width)]
    assert inside.mean() > .97 and found.sum() < 1.15 * (.38 * width) * (.245 * height)
