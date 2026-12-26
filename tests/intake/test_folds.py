import pytest
from PIL import Image, ImageDraw

from heocr_proofreader import intake


@pytest.mark.parametrize("suffix", ["png", "pdf"])
@pytest.mark.parametrize("binding", ["notch", "shadow"])
def test_scan_with_blank_half_splits_at_dark_fold(tmp_path, suffix, binding):
    path = tmp_path / f"spread.{suffix}"
    with Image.new("RGB", (1000, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 999, 15), fill="#302925")
        if binding == "notch":
            draw.polygon([(430, 15), (490, 15), (460, 54)], fill="#302925")
            draw.rectangle((455, 20, 465, 680), fill="#60504a")
        else:
            for y in range(16, 681):
                shade = max(88, 235 - 8 * (y - 16))
                draw.line((455, y, 465, y), fill=(shade,) * 3)
        for y in range(140, 560, 31):
            draw.rectangle((555, y, 885, y + 5), fill="black")
        image.save(path)

    store = intake.create_book([path], tmp_path / "books")
    assert store.book().pages == ["p0001r", "p0001l"]
    assert abs(store.page("p0001r").crop[0] - .46) < .01


def spread_on_a_light_background(bent):
    """An open book on a light scanner background: a drawing with its caption at the left, print at the right, no page numbers.
    The fold is faint and stops in places. ``bent``: the left leaf bends into the binding and gets darker towards it."""
    image = Image.new("RGB", (1100, 860), (218, 218, 218))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 20, 1099, 835), fill=(232,) * 3)
    for x in range(400, 496):
        shade = 232 - round(28 * (x - 400) / 95) if bent else 232
        draw.line((x, 20, x, 835), fill=(shade,) * 3)
    for y in range(20, 836):
        if y % 100 < 62:
            draw.line((492, y, 503, y), fill=(165,) * 3)
    draw.rectangle((60, 120, 380, 600), outline="black", width=4)
    draw.ellipse((120, 200, 300, 520), outline="black", width=5)
    draw.rectangle((130, 640, 330, 646), fill="black")
    for y in range(60, 740, 24):
        draw.rectangle((560, y, 930, y + 5), fill="black")
    return image


def test_a_leaf_bent_into_the_binding_is_a_fold_on_a_light_background(tmp_path):
    path = tmp_path / "spread.png"
    spread_on_a_light_background(bent=True).save(path)
    store = intake.create_book([path], tmp_path / "books")
    assert store.book().pages == ["p0001r", "p0001l"]
    assert abs(store.page("p0001r").crop[0] - .4525) < .01


def test_a_faint_line_on_flat_paper_is_not_a_fold(tmp_path):
    path = tmp_path / "sheet.png"
    spread_on_a_light_background(bent=False).save(path)
    assert intake.create_book([path], tmp_path / "books").book().pages == ["p0001"]


def test_intersecting_table_rules_are_not_a_fold(tmp_path):
    with Image.new("RGB", (1000, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((455, 20, 465, 680), fill="black")
        for y in range(130, 600, 31):
            draw.line((50, y, 950, y), fill="black", width=4)
        path = tmp_path / "table.png"
        image.save(path)
    assert intake.create_book([path], tmp_path / "books").book().pages == ["p0001"]


@pytest.mark.parametrize("angle", [-15, -10, -5, 0, 5, 10, 15])
def test_angled_single_sheet_stays_whole(tmp_path, angle):
    path = tmp_path / "sheet.jpg"
    with Image.new("RGB", (1080, 700), "#28252a") as view:
        draw = ImageDraw.Draw(view)
        draw.rectangle((0, 0, 540, 699), fill="#4a4240")
        with Image.new("RGBA", (880, 500), "#eee0bc") as sheet:
            pen = ImageDraw.Draw(sheet)
            for y in range(45, 455, 27):
                pen.text((85, y), "A single line of print follows the river across the sheet.", fill="#242221", font_size=25)
            with sheet.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True) as tilted:
                view.paste(tilted, ((view.width - tilted.width) // 2, (view.height - tilted.height) // 2), tilted)
        view.save(path, quality=90)

    store = intake.create_book([path], tmp_path / "books")
    assert store.book().pages == ["p0001"]
    assert store.page("p0001").crop == (0, 0, 1, 1)


@pytest.mark.parametrize("crease", [False, True], ids=["two-columns", "creased-sheet"])
def test_wide_single_sheet_with_two_print_columns_stays_whole(tmp_path, crease):
    path = tmp_path / "columns.png"
    with Image.new("RGB", (1000, 700), "#f2ead6") as image:
        draw = ImageDraw.Draw(image)
        if crease:
            draw.rectangle((492, 0, 508, 699), fill="#665e57")
        for row in range(85, 620, 28):
            draw.text((100, row), "First column of the sheet", fill="black", font_size=24)
            draw.text((592, row), "Second column of the sheet", fill="black", font_size=24)
        draw.text((492 if not crease else 201, 655), "7", fill="black", font_size=22)
        image.save(path)

    store = intake.create_book([path], tmp_path / "books")
    assert store.book().pages == ["p0001"]
    assert intake.set_split(store, 0, .5) == ["p0001r", "p0001l"]


def test_print_in_the_gutter_vetoes_automatic_cut(tmp_path):
    path = tmp_path / "crossing.png"
    with Image.new("RGB", (1000, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        draw.text((454, 38), "One sheet", fill="black", font_size=28)
        for y in range(85, 610, 29):
            draw.rectangle((50, y, 430, y + 5), fill="black")
            draw.rectangle((550, y, 950, y + 5), fill="black")
        draw.text((250, 650), "1", fill="black", font_size=24)
        draw.text((750, 650), "2", fill="black", font_size=24)
        image.save(path)

    assert intake.create_book([path], tmp_path / "books").book().pages == ["p0001"]


def test_uniform_crease_extending_to_paper_edges_stays_whole(tmp_path):
    path = tmp_path / "crease.png"
    with Image.new("RGB", (1000, 700), "#332a27") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((20, 25, 980, 675), fill="#e7d8b0")
        draw.rectangle((493, 25, 506, 675), fill="#685a4b")
        for y in range(95, 610, 29):
            draw.rectangle((65, y, 420, y + 5), fill="black")
            draw.rectangle((575, y, 925, y + 5), fill="black")
        image.save(path)

    assert intake.create_book([path], tmp_path / "books").book().pages == ["p0001"]


def test_two_weaker_binding_shadows_support_a_cut(tmp_path):
    path = tmp_path / "faint-binding.png"
    with Image.new("RGB", (1000, 700), "#302925") as image:
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 22, 999, 677), fill=(230,) * 3)
        for y in range(22, 678):
            shade = 154 + round(max(0, 1-(y-22)/38) * 28) + round(max(0, 1-(677-y)/38) * 15)
            draw.line((455, y, 465, y), fill=(shade,) * 3)
        for y in range(110, 620, 31):
            draw.rectangle((620, y, 855, y + 4), fill="black")
        image.save(path)

    store = intake.create_book([path], tmp_path / "books")
    assert store.book().pages == ["p0001r", "p0001l"]
    assert abs(store.page("p0001r").crop[0] - .46) < .01
