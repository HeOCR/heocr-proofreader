import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import intake
from heocr_proofreader.intake._fold import dark_fold


@pytest.mark.parametrize("suffix", ["png", "pdf"])
def test_scan_with_blank_half_splits_at_dark_fold(tmp_path, suffix):
    path = tmp_path / f"spread.{suffix}"
    with Image.new("RGB", (1000, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((455, 20, 465, 680), fill="#60504a")
        for y in range(140, 560, 31):
            draw.rectangle((555, y, 885, y + 5), fill="black")
        image.save(path)

    store = intake.create_book([path], tmp_path / "books")
    assert store.book().pages == ["p0001r", "p0001l"]
    assert abs(store.page("p0001r").crop[0] - .46) < .01


def test_intersecting_table_rules_are_not_a_fold():
    with Image.new("RGB", (1000, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((455, 20, 465, 680), fill="black")
        for y in range(130, 600, 31):
            draw.line((50, y, 950, y), fill="black", width=4)
        assert dark_fold(image) is None
