"""A poem in two halves whose rows fill the width of the page: the white between the halves tells it from prose. Black bars stand for the words."""

import random

from PIL import Image, ImageDraw

from heocr_proofreader.model import Line, Word
from heocr_proofreader.reading._halves import halved, mixed, paired, verse_in_halves, without_poems
from heocr_proofreader.reading import layout

WIDE, HIGH, ROW, TALL = 1000, 1400, 44, 26


def words(rng, left, right, count):
    """The places of ``count`` words that fill the row between two margins, from the right."""
    space = rng.uniform(10, 30)
    parts = [rng.uniform(.6, 1.4) for _ in range(count)]
    scale = (right - left - space * (count - 1)) / sum(parts)
    out, x = [], right
    for part in parts:
        out.append((x - part * scale, x))
        x -= part * scale + space
    return out


def page(rows):
    """``rows``: the words' places in every row. The words' boxes touch, as the readers give them."""
    image = Image.new('L', (WIDE, HIGH), 235)
    draw, lines = ImageDraw.Draw(image), []
    for i, row in enumerate(rows):
        top = 120 + ROW * i
        for a, b in row:
            draw.rectangle((a, top, b, top + TALL), fill=30)
        edges = [row[0][1], *((a + d) / 2 for (a, _), (_, d) in zip(row, row[1:])), row[-1][0]]
        found = [Word('מילה', (b / WIDE, top / HIGH, a / WIDE, (top + TALL) / HIGH)) for a, b in zip(edges, edges[1:])]
        lines.append(Line(words=found, box=(row[-1][0] / WIDE, top / HIGH, row[0][1] / WIDE, (top + TALL) / HIGH)))
    return image, lines


def found(rows):
    image, lines = page(rows)
    return [[lines.index(line) for line, _ in run] for run in halved(lines, image, TALL / HIGH, ROW / HIGH)]


def poem(rng, count, gap=60):
    return [words(rng, 500 + gap / 2, 900, rng.choice((3, 4, 5))) + words(rng, 100, 500 - gap / 2, rng.choice((3, 4, 5))) for _ in range(count)]


def prose(rng, count):
    return [words(rng, 100, 900, rng.choice((7, 8, 9))) for _ in range(count)]


def test_the_rows_of_a_poem_are_found_between_prose():
    for seed in range(20):
        rng = random.Random(seed)
        assert found(prose(rng, 6) + poem(rng, 8) + prose(rng, 6)) == [list(range(6, 14))]


def uneven(rng, count, white=60, at=None):
    """The left half begins after a white from the end of the right one, or at one place; both halves end anywhere."""
    def half(right):
        out = []
        for _ in range(rng.choice((3, 4, 5))):
            wide = rng.uniform(45, 80)
            out.append((right - wide, right))
            right -= wide + 9
        return out
    rows = []
    for _ in range(count):
        right = half(900)
        rows.append(right + half(at or right[-1][0] - white))
    return rows


def test_a_white_that_goes_to_and_fro_but_is_always_as_wide():
    for seed in range(20):
        rng = random.Random(seed)
        assert found(prose(rng, 6) + uneven(rng, 8) + prose(rng, 6)) == [list(range(6, 14))]
    rng = random.Random(2)
    assert not found([row for white in (30, 60, 90, 120) * 2 for row in uneven(rng, 1, white)])


def test_prose_a_table_and_a_list_of_contents_are_no_poem():
    for seed in range(40):
        assert not found(prose(random.Random(seed), 24))
    rng = random.Random(1)
    assert not found([[(at - rng.uniform(60, 90), at) for at in (880, 700, 520, 340, 200)] for _ in range(9)])  # five columns of a table
    assert not found([words(rng, 560, 900, 4) + [(100, 130)] for _ in range(9)])  # a title, and its page number
    assert not found(poem(rng, 3))  # three rows can be chance


def test_the_page_calls_them_verse():
    rng = random.Random(4)
    image, lines = page(prose(rng, 7) + poem(rng, 8) + prose(rng, 7))
    kinds = [line.kind for line in layout(lines, image)]
    assert kinds == ['text'] * 7 + ['verse'] * 8 + ['text'] * 7


def test_every_word_stands_on_its_side_of_the_white():
    for seed in range(20):
        rng = random.Random(seed)
        rows = poem(rng, 6)
        image, lines = page(rows)
        for line, row in zip(lines, rows):
            for word, (a, b) in zip(line.words, row):
                word.text = 'מ' * round((b - a) / 9)
        verse_in_halves(lines, image, TALL / HIGH, ROW / HIGH)
        for line, row in zip(lines, rows):
            sides = [word.box[0] > .5 for word in line.words]
            assert line.kind == 'verse' and all((word.box[0] > .5) == (word.box[2] > .5) for word in line.words)
            assert sum(sides) == sum(a > 500 for a, _ in row)


def apart(rows):
    """The same rows, read as two columns: first all the right halves."""
    image, _ = page(rows)
    lines = []
    for side in (True, False):
        for i, row in enumerate(rows):
            own = [place for place in row if (place[0] > 500) == side]
            top, bottom = (120 + ROW * i) / HIGH, (120 + ROW * i + TALL) / HIGH
            lines.append(Line(words=[Word('גדהוזחטיכלמנ'[i] + 'אב'[not side] + 'קרשתסע'[j], (a / WIDE, top, b / WIDE, bottom)) for j, (a, b) in enumerate(own)],
                              box=(own[-1][0] / WIDE, top, own[0][1] / WIDE, bottom)))
    return image, lines


def test_halves_that_were_read_as_two_columns_are_rows_again():
    rng = random.Random(3)
    rows = [[(860, 900), (740, 790), (600, 660), (380, 440), (250, 300), (100, 160)] for _ in range(6)]
    image, lines = apart(rows)
    verse_in_halves(lines, image, TALL / HIGH, ROW / HIGH)
    assert [line.text for line in lines] == [' '.join(i + half + j for half in 'אב' for j in 'קרש') for i in 'גדהוזח']
    columns = [words(rng, 540, 900, 5) + words(rng, 100, 460, 5) for _ in range(12)]  # prose is set close
    image, lines = apart(columns)
    assert not paired(lines, image, TALL / HIGH, ROW / HIGH) and not mixed(lines, image, TALL / HIGH, ROW / HIGH)


def test_two_columns_of_prose_in_old_type_with_wide_spaces_are_no_poem():
    """Their words stand as far from each other as those of a poem do. The rows have more letters."""
    rows = [[(860, 900), (740, 790), (600, 660), (380, 440), (250, 300), (100, 160)] for _ in range(6)]
    for text, count in (('הסירות', 6), ('הסירותהקטנות', 0)):
        image, lines = apart(rows)
        for line in lines:
            line.words = [Word(text, word.box) for word in line.words]
        assert sum(map(len, paired(lines, image, TALL / HIGH, ROW / HIGH))) == count


def test_some_rows_read_whole_and_some_in_two_halves():
    rng = random.Random(8)
    rows = uneven(rng, 10, at=480)
    image, whole = page(rows)
    _, halves = apart(rows)
    lines = [halves[i] if i % 3 == 1 else line for i, line in enumerate(whole)] + [halves[10 + i] for i in range(10) if i % 3 == 1]
    assert verse_in_halves(lines, image, TALL / HIGH, ROW / HIGH)
    assert [len(line.words) for line in lines] == [len(row) for row in rows] and {line.kind for line in lines} == {'verse'}
    assert all(sum(word.box[0] > .48 for word in line.words) == sum(a > 480 for a, _ in row) for line, row in zip(lines, rows))


def test_halves_read_apart_whose_white_goes_to_and_fro():
    """Between two columns the white never does, so the words may stand close."""
    rows = uneven(random.Random(11), 7)
    image, lines = page(rows)
    split = []
    for line, row in zip(lines, rows):
        at = next(i for i in range(1, len(row)) if row[i - 1][0] - row[i][1] > 40)
        for words_of, own in ((line.words[:at], row[:at]), (line.words[at:], row[at:])):
            split.append(Line(words=words_of, box=(own[-1][0] / WIDE, line.box[1], own[0][1] / WIDE, line.box[3])))
    split = split[::2] + split[1::2]
    assert verse_in_halves(split, image, TALL / HIGH, ROW / HIGH) and [len(line.words) for line in split] == [len(row) for row in rows]


def test_prose_under_such_a_poem_stays_prose():
    rng = random.Random(12)
    image, lines = page(uneven(rng, 12) + prose(rng, 3) + [words(rng, 500, 900, 4)])
    assert [line.kind for line in layout(lines, image)] == ['verse'] * 12 + ['text'] * 4


def test_a_stanza_is_no_table():
    from heocr_proofreader.reading._tables import Rows

    rng = random.Random(5)
    image, lines = page(poem(rng, 6))
    around = []
    halves = [Rows(None, lines[:3], ruled=False), Rows(None, lines[3:], ruled=False)]
    assert without_poems(around, halves, image) == [] and around == lines
    ruled = Rows(None, list(lines))  # printed rules make a table
    assert without_poems([], [ruled], image) == [ruled]
    columns = [words(rng, 700 + 25 * (i % 5), 900, 3) + words(rng, 100 + 30 * (i % 4), 460 - 40 * (i % 3), 3) for i in range(8)]
    image, lines = page(columns)  # the columns of a table end at different places
    loose = Rows(None, lines, ruled=False)
    assert without_poems([], [loose], image) == [loose]


def test_rows_with_figures_are_no_verse():
    rng = random.Random(6)
    image, lines = page(poem(rng, 8))
    for line in lines:
        line.words[-1].text = '12.50'
    assert halved(lines, image, TALL / HIGH, ROW / HIGH) == []
