"""A dark band on the scan is not a line the readers missed."""

from PIL import Image, ImageDraw

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word


def page(width=400, height=300):
    image = Image.new("L", (width, height), 235)
    draw = ImageDraw.Draw(image)
    for row in range(8):  # rows of made-up print: short dark strokes on paper
        for stroke in range(30):
            x, y = 20 + stroke * 12, 20 + row * 30
            draw.rectangle((x, y, x + 6, y + 14), fill=40)
    return image


def test_an_empty_box_over_a_dark_band_is_dropped_and_one_over_print_is_kept():
    image = page()
    ImageDraw.Draw(image).rectangle((350, 100, 390, 160), fill=25)  # the shadow of a binding, with a pale seam
    ImageDraw.Draw(image).line((370, 100, 370, 160), fill=200, width=2)
    shadow = Line([], box=(350 / 400, 100 / 300, 390 / 400, 160 / 300))
    print_row = Line([], box=(20 / 400, 80 / 300, 380 / 400, 104 / 300))  # row 2 of the print: a row the readers missed
    lines = [Line([Word("שלום")], box=(20 / 400, 20 / 300, 380 / 400, 34 / 300)), shadow, print_row]
    with image as source:
        reading.layout(lines, source)
    assert shadow not in lines
    assert print_row in lines


def _fading(draw, left, right, light, dark):
    for x in range(left, right):  # paper into shadow, a little darker each column
        draw.line((x, 0, x, 299), fill=round(light + (dark - light) * (x - left) / (right - left - 1)))


def _layout(image, *empty):
    lines = [Line([Word("שלום")], box=(20 / 400, 20 / 300, 380 / 400, 34 / 300)), *empty]
    with image as source:
        reading.layout(lines, source)
    return lines


def test_a_shadow_that_fades_into_the_binding_is_dropped():
    image = page()
    _fading(ImageDraw.Draw(image), 340, 400, 235, 40)
    whole = Line([], box=(340 / 400, 0, 1, 1))
    assert whole not in _layout(image, whole)
    image = page()
    _fading(ImageDraw.Draw(image), 360, 400, 200, 40)
    ImageDraw.Draw(image).line((385, 0, 385, 299), fill=210, width=2)  # with a pale seam
    soft = Line([], box=(360 / 400, .1, 1, .9))
    assert soft not in _layout(image, soft)


def test_print_the_readers_missed_stays_however_tall_and_however_shaded():
    image = page()
    _fading(ImageDraw.Draw(image), 0, 400, 235, 120)  # a page that darkens toward the binding, print on top
    for row in range(8):
        for stroke in range(30):
            x, y = 20 + stroke * 12, 20 + row * 30
            ImageDraw.Draw(image).rectangle((x, y, x + 6, y + 14), fill=40)
    missed = Line([], box=(20 / 400, 80 / 300, 380 / 400, 224 / 300))  # five rows of print in one recovery box
    assert missed in _layout(image, missed)
    single = Line([], box=(20 / 400, 80 / 300, 380 / 400, 104 / 300))
    assert single in _layout(page(), single)


def test_a_large_initial_the_readers_missed_stays():
    image = page()
    draw = ImageDraw.Draw(image)
    for part in ((340, 60, 392, 74), (378, 60, 392, 200), (342, 100, 352, 200)):  # a large ת, no word read on it
        draw.rectangle(part, fill=30)
    initial = Line([], box=(336 / 400, 56 / 300, 396 / 400, 204 / 300))
    assert initial in _layout(image, initial)
    image = page(width=500)
    draw = ImageDraw.Draw(image)
    for part in ((422, 60, 450, 72), (432, 60, 450, 200)):  # in the margin, a large ו: one stroke, as few edges as a seam
        draw.rectangle(part, fill=30)
    initial = Line([], box=(410 / 500, 56 / 300, 460 / 500, 204 / 300))
    assert initial in _layout(image, initial)
