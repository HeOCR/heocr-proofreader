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
