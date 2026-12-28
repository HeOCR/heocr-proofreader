"""Notes at the end of an essay, with their numbers in the margin outside the text: each begins a paragraph."""
from PIL import Image

from heocr_proofreader import reading
from heocr_proofreader.model import Line, Word

NOTE = 'הסירה הקטנה עגנה ליד המזח הישן והדייגים ירדו ממנה אל החוף'


def row(text, left, right, top):
    return Line([Word(word) for word in text.split()], box=(left, top, right, top + .018))


def notes(first, alone=(), outside=.04):
    """Five notes of three rows each. The number of the ones in ``alone`` was read as a row of its own."""
    out, top = [], .10
    for number in range(first, first + 5):
        if number in alone:
            out += [row(str(number), .84 - .02, .84, top - .006), row(NOTE, .10, .80, top)]
        else:
            out.append(row(f'{number} {NOTE}', .10, .80 + outside, top))
        out += [row('ואחר כך כבה הפנס שמעל השער והנער חיכה לאורו של הירח', .10, .80, top + .024), row('איש לא דיבר', .60, .80, top + .048)]
        top += .072
    return out


def paragraphs(lines):
    out = reading.layout(lines, Image.new('L', (1000, 1400), 246))
    found = {}
    for line in out:
        found.setdefault(line.paragraph, []).append(line.text.split()[0])
    return list(found.values())


def test_each_note_is_a_paragraph():
    assert paragraphs(notes(14)) == [[str(number), 'ואחר', 'איש'] for number in range(14, 19)]


def test_a_number_read_as_a_row_of_its_own_begins_its_note():
    assert paragraphs(notes(14, alone=(16, 17))) == [
        ['14', 'ואחר', 'איש'], ['15', 'ואחר', 'איש'], ['16', 'הסירה', 'ואחר', 'איש'], ['17', 'הסירה', 'ואחר', 'איש'], ['18', 'ואחר', 'איש']]


def test_numbers_that_do_not_count_up_are_text():
    rows = notes(14)
    for line, year in zip(rows[::3], ('120', '37', '37', '512', '9')):
        line.words[0] = Word(year)
    assert reading._hanging_numbers(rows, {}) == set()


def test_numbers_at_the_edge_of_the_text_do_not_hang():
    assert reading._hanging_numbers(notes(14, outside=0), {}) == set()
