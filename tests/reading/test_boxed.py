"""Light words on a dark box, on invented pages: found on the scan, turned round for the readers, and bold in the export."""
import pytest
from PIL import Image, ImageDraw, ImageFont

from heocr_proofreader import boxed, reading
from heocr_proofreader.export import _benyehuda
from heocr_proofreader.model import TextLine, Token
from heocr_proofreader.parts import PageJob

PAPER, BROWN = (250, 247, 238), (110, 72, 24)
BOX = 700, 200, 900, 238


def magazine(words='HARBOUR OPENS', fill=BROWN):
    """A page of rows with a box at the beginning of the first one."""
    page = Image.new('RGB', (1000, 1400), PAPER)
    draw = ImageDraw.Draw(page)
    small, large = ImageFont.load_default(18), ImageFont.load_default(24)
    for i in range(30):
        draw.text((100, 208 + 30 * i), 'boats came back to the old pier before the rain and' + ' again' * (i > 0) * 3, font=small, fill=(25, 20, 20))
    draw.rectangle(BOX, fill=fill)
    draw.text((710, 205), words, font=large, fill='white')
    return page


def test_a_dark_box_with_light_words_is_found_in_its_place():
    with magazine() as page:
        (box,) = boxed.find(page)
    assert box == pytest.approx((.7, 200 / 1400, .9, 238 / 1400), abs=.004)


def test_a_box_with_much_dark_round_small_words_is_found():
    with magazine('') as page:
        ImageDraw.Draw(page).text((720, 210), 'HARBOUR OPENS', font=ImageFont.load_default(17), fill='white')
        assert len(boxed.find(page)) == 1


@pytest.mark.parametrize('kind', ['no words', 'photograph', 'light box', 'plain page', 'black page'])
def test_other_dark_places_are_no_boxes(kind):
    with magazine('' if kind == 'no words' else 'HARBOUR OPENS', (225, 215, 190) if kind == 'light box' else BROWN) as page:
        draw = ImageDraw.Draw(page)
        if kind == 'photograph':
            page.paste(Image.effect_noise((200, 90), 90).convert('RGB'), (700, 190))
        elif kind == 'plain page':
            draw.rectangle((690, 190, 910, 245), fill=PAPER)
        elif kind == 'black page':
            draw.rectangle((0, 0, 1000, 1400), fill='black')
        assert boxed.find(page) == []


def test_the_reader_gets_dark_letters_on_light_paper_and_the_scan_stays(tmp_path):
    scan = tmp_path / 'scan.png'
    with magazine() as page:
        page.save(scan, dpi=(150, 150))
    before = scan.read_bytes()
    with boxed.readable(scan) as given:
        assert given != scan
        with Image.open(given) as copy, copy.convert('L') as gray, Image.open(scan) as own:
            assert copy.size == own.size and round(copy.info['dpi'][0]) == 150
            tones = gray.crop(BOX).histogram()
            assert sum(tones[200:]) > .7 * sum(tones) and sum(tones[:90]) > .05 * sum(tones)
            assert copy.crop((0, 260, 1000, 1400)).tobytes() == own.convert('RGB').crop((0, 260, 1000, 1400)).tobytes()
    assert not given.exists() and scan.read_bytes() == before


def test_a_page_without_a_box_is_read_from_its_own_scan(tmp_path):
    scan = tmp_path / 'scan.png'
    Image.new('L', (600, 800), 'white').save(scan)
    with boxed.readable(scan) as given:
        assert given == scan
    with boxed.readable(tmp_path / 'missing.png') as given:
        assert given == tmp_path / 'missing.png'


def test_both_steps_of_a_reading_see_the_same_copy(tmp_path, monkeypatch):
    import threading

    scan, seen = tmp_path / 'scan.png', []
    with magazine() as page:
        page.save(scan)
    reader = reading.Heocr()
    monkeypatch.setattr(reader, '_read_document', lambda job, cancel: (seen.append(job.scan), 'model', False))
    monkeypatch.setattr(reader, '_finish', lambda job, *rest: seen.append(job.scan) or reading.Reading('heocr', 'heocr'))
    assert reader.read(PageJob('p1', scan), threading.Event()).status == 'ok'
    assert seen[0] == seen[1] != scan


def test_the_words_of_the_box_are_bold_together_in_the_export(tmp_path):
    scan = tmp_path / 'scan.png'
    with magazine() as page:
        page.save(scan)
    places = [(810, 890), (715, 800), (600, 680), (500, 590)]
    line = TextLine('a', [Token(f't{i}', word, box=(x0 / 1000, 205 / 1400, x1 / 1000, 235 / 1400))
                          for i, (word, (x0, x1)) in enumerate(zip('הנמל נפתח שוב לסירות'.split(), places))], box=(.1, .143, .9, .17))
    boxes = _benyehuda._page_boxes(scan)
    assert [block.text for block in _benyehuda._page([line], [], (), boxes)] == ['**הנמל נפתח** שוב לסירות']
    line.kind = 'heading'  # bold already
    assert [block.text for block in _benyehuda._page([line], [], (), boxes)] == ['הנמל נפתח שוב לסירות']
    line.kind = 'text'
    before = TextLine('b', [Token('u', '**ביום')], box=(.1, .1, .9, .12))  # bold that goes on into this row
    assert '**הנמל' not in _benyehuda._page([before, line], [], (), boxes)[0].text
    line.tokens[0].text = '**הנמל**'  # the proofreader has marked the bold words
    assert [block.text for block in _benyehuda._page([line], [], (), boxes)] == ['**הנמל** נפתח שוב לסירות']
    assert _benyehuda._page_boxes(tmp_path / 'missing.png') == []
